"""
Webhooks — точки входа от внешних систем (Tilda, провайдеры outreach).

POST /webhooks/roi-tilda — приходит от Tilda-формы ROI-калькулятора.
Поток:
  1. HMAC-подпись (sha256 от raw-body с TILDA_WEBHOOK_SECRET) — обязательна.
     Если секрет в settings не задан — endpoint отдаёт 503 (нельзя
     запускать вебхук в проде без подписи).
  2. Парсим payload: ИНН, ответы калькулятора, посчитанный ROI, флаг wants_meeting.
  3. Идемпотентность: дедуп по (inn, submitted_at). Если такая submission
     уже лежит в enrichment.roi_submissions[] — возвращаем 200 «duplicate»
     и не трогаем стадию.
  4. Поднимаем стадию:
       wants_meeting=true → MEETING_REQUESTED
       иначе              → DEMO_VIEWED
     Не понижаем стадию: если лид уже WON/LOST — submission записываем,
     но стадию не меняем (клиент мог зайти в калькулятор повторно).

Tilda-формат: документировано здесь — https://help.tilda.cc/forms/webhook
Поля приходят как `application/x-www-form-urlencoded` или JSON, мы поддерживаем
оба варианта (Tilda сама выбирает в зависимости от настройки).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time as _time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.agents.briefer.runner import VALID_NICHE_TYPES, process_audit_async
from backend.agents.pain_mapper.runner import map_pain
from backend.api.leads import get_db
from backend.core import usage
from backend.core.settings import settings
from backend.db.models import EmailEvent, InboundLead, InboundStatus, Lead, LeadStage
from backend.services.cold_roi import compute_cold_roi
from backend.services.email_mx import has_mx_record
from backend.services.okved_niche_bridge import resolve_niche_by_inn
from backend.services.traffic_source import normalize_source

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

# Стадии, которые мы не понижаем при заходе в калькулятор. Если клиент уже
# WON/LOST/UNSUBSCRIBED — submission фиксируем, но stage не трогаем.
TERMINAL_STAGES = (LeadStage.WON, LeadStage.LOST, LeadStage.UNSUBSCRIBED)


class RoiSubmissionOut(BaseModel):
    """Что отдаём Tilda обратно. Tilda не использует тело ответа,
    но 200 vs 4xx ей важно — нужна корректная семантика."""
    status: str = Field(..., description="accepted | duplicate | lead_not_found")
    inn: str | None = None
    new_stage: str | None = None


# ---------------------------------------------------------------- HMAC


def _verify_signature(raw_body: bytes, signature_header: str | None) -> bool:
    """HMAC-SHA256 от raw-body с секретом. Сравнение compare_digest — против тайминг-атак."""
    if not settings.tilda_webhook_secret:
        # Запуск без секрета не позволяем — это явная ошибка конфига.
        return False
    if not signature_header:
        return False
    expected = hmac.new(
        settings.tilda_webhook_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


# ---------------------------------------------------------------- payload parse


async def _parse_payload(request: Request) -> tuple[bytes, dict[str, Any]]:
    """Tilda отдаёт либо JSON, либо form-encoded. Поддерживаем оба."""
    raw = await request.body()
    ct = request.headers.get("content-type", "")
    if "application/json" in ct:
        try:
            data = json.loads(raw or b"{}")
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail=f"bad_json: {exc}") from exc
    else:
        # form-urlencoded — FastAPI распарсит сам
        form = await request.form()
        data = dict(form)
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="payload_not_object")
    return raw, data


def _extract_submission(data: dict[str, Any]) -> dict[str, Any]:
    """Нормализованный объект submission, который ляжет в enrichment.

    Tilda передаёт произвольный набор полей формы. Зашитых обязательных два:
      - inn (или utm_inn) — иначе нечего привязывать.
      - submitted_at — ставим сейчас, если не пришло.
    `type` (v9.2, 2026-05-19) — niche (manufacturing/legal/wholesale/services).
    Используется для подписи HMAC и для возможной аналитики «какая ниша
    лучше конвертит».
    Всё остальное (ответы калькулятора, контакты) кладём в `answers` как есть.
    """
    inn = (data.get("inn") or data.get("utm_inn") or "").strip()
    if not inn or not inn.isdigit() or len(inn) not in (10, 12):
        raise HTTPException(status_code=400, detail="invalid_or_missing_inn")

    submitted_at = data.get("submitted_at") or datetime.now(timezone.utc).isoformat()
    wants_meeting = str(data.get("wants_meeting", "")).lower() in ("1", "true", "yes", "on")

    niche_type = (data.get("type") or "").strip().lower() or None
    # whitelist из единого источника (briefer.VALID_NICHE_TYPES) — новые ниши
    # подхватываются автоматически, без правки хардкода в двух местах.
    if niche_type is not None and niche_type not in VALID_NICHE_TYPES:
        niche_type = None

    # computed_roi_rub приходит из Tilda-калькулятора, число в рублях.
    raw_roi = data.get("computed_roi_rub")
    try:
        computed_roi_rub = int(raw_roi) if raw_roi not in (None, "") else None
    except (TypeError, ValueError):
        computed_roi_rub = None

    # Ответы пользователя — всё, что не служебное.
    SERVICE_KEYS = {
        "inn", "utm_inn", "submitted_at", "wants_meeting",
        "computed_roi_rub", "tildaspec", "type",
        "exp", "sig",  # HMAC-подпись, проверяется webhook'ом
    }
    answers = {k: v for k, v in data.items() if k not in SERVICE_KEYS}

    return {
        "inn": inn,
        "submitted_at": submitted_at,
        "wants_meeting": wants_meeting,
        "computed_roi_rub": computed_roi_rub,
        "niche_type": niche_type,
        "answers": answers,
    }


# ---------------------------------------------------------------- endpoint


@router.post("/roi-tilda", response_model=RoiSubmissionOut)
async def roi_tilda_webhook(
    request: Request,
    db: Session = Depends(get_db),
) -> RoiSubmissionOut:
    """Webhook Tilda-формы ROI-калькулятора (лидмагнит #1).

    Защита (v9.2, 2026-05-19): HMAC-подпись URL (тот же механизм, что
    /webhooks/audit-tilda). Старая защита через X-Tilda-Signature header
    (HMAC от body) выключена — Tilda HTML-блоки header'ы передать не могут.
    Pain-Mapper при генерации pitch подписывает (inn, niche_type, exp)
    и кладёт &exp=&sig= в URL. Tilda-форма передаёт эти поля в submission,
    webhook проверяет.

    Probe `test=test` от Tilda пропускается без проверки подписи.
    """
    if not settings.audit_hmac_secret:
        logger.error("ROI webhook: AUDIT_HMAC_SECRET не задан, endpoint выключен")
        raise HTTPException(status_code=503, detail="roi_webhook_not_configured")

    raw_body, data = await _parse_payload(request)

    # Tilda probe-маркер при сохранении webhook'а
    if data.get("test") == "test" and len(data) <= 2:
        logger.info("ROI webhook: Tilda probe (test=test) — отвечаем 200")
        return RoiSubmissionOut(status="probe_ok", inn=None)

    submission = _extract_submission(data)
    inn = submission["inn"]
    niche_type = submission.get("niche_type")

    # niche_type обязателен для подписи (Pain-Mapper всегда его кладёт
    # вместе с exp/sig). Если отсутствует — это submission с подделанного
    # URL без подписи → 403.
    if not niche_type:
        logger.warning("ROI webhook: niche_type отсутствует, inn={}", inn)
        raise HTTPException(status_code=403, detail="signature_required")

    sig = (data.get("sig") or request.query_params.get("sig") or "").strip()
    exp_raw = (data.get("exp") or request.query_params.get("exp") or "").strip()
    try:
        exp = int(exp_raw) if exp_raw else 0
    except ValueError:
        exp = 0

    from backend.core.audit_signing import verify as verify_sig
    ok, reason = verify_sig(inn=inn, niche_type=niche_type, exp=exp, sig=sig)
    if not ok:
        logger.warning(
            "ROI webhook: подпись отклонена (inn={}, niche={}, reason={})",
            inn, niche_type, reason,
        )
        if reason == "expired":
            raise HTTPException(status_code=410, detail="link_expired")
        raise HTTPException(status_code=403, detail="signature_invalid")

    lead = db.get(Lead, inn)
    if lead is None:
        # Лида нет в БД — Tilda могла прийти с чужим ИНН (тестовая отправка
        # руками, бот). Пишем warning, отдаём 200 — иначе Tilda будет ретраить.
        logger.warning("Tilda webhook: лид {} не найден в БД, submission проигнорирован", inn)
        return RoiSubmissionOut(status="lead_not_found", inn=inn)

    # Идемпотентность: дедуп по (inn, submitted_at). Tilda при сетевых
    # ретраях может прислать одну и ту же submission дважды.
    existing = list((lead.enrichment or {}).get("roi_submissions") or [])
    if any(s.get("submitted_at") == submission["submitted_at"] for s in existing):
        logger.info("Tilda webhook: дубль submission для {} ({})", inn, submission["submitted_at"])
        return RoiSubmissionOut(status="duplicate", inn=inn, new_stage=lead.stage.value)

    new_log = existing + [submission]

    # Решение по стадии. Терминальные не трогаем.
    new_stage: LeadStage | None = None
    if lead.stage not in TERMINAL_STAGES:
        new_stage = (
            LeadStage.MEETING_REQUESTED
            if submission["wants_meeting"]
            else LeadStage.DEMO_VIEWED
        )

    payload_jsonb = json.dumps({"roi_submissions": new_log}, ensure_ascii=False)
    values: dict[str, Any] = {
        "enrichment": Lead.enrichment.op("||")(payload_jsonb),
    }
    if new_stage is not None:
        values["stage"] = new_stage

    db.execute(update(Lead).where(Lead.inn == inn).values(**values))
    db.commit()

    final_stage = (new_stage.value if new_stage else lead.stage.value)
    logger.info(
        "Tilda webhook: лид {} → stage={} (wants_meeting={}, roi={})",
        inn, final_stage, submission["wants_meeting"], submission["computed_roi_rub"],
    )

    source = normalize_source({k: v for k, v in data.items() if k.startswith("utm_")})
    try:
        await _notify_operator(
            "ROI-расчёт (рассылка/форма)",
            f"Источник: {source}\nИНН: {inn}\nROI: {submission['computed_roi_rub']}\n"
            f"Хочет встречу: {submission['wants_meeting']}",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("roi-tilda notify упал: {!r}", exc)

    return RoiSubmissionOut(status="accepted", inn=inn, new_stage=final_stage)


# ════════════════════════════════════════════════════════════════════════
# UniSender Go — bounce/delivery webhook (Sprint 4)
# ════════════════════════════════════════════════════════════════════════
#
# UniSender Go умеет звать наш endpoint при событиях:
#   - sent           — письмо принято MTA получателя
#   - delivered      — реально доставлено в почтовик
#   - opened         — клиент открыл письмо (pixel-tracking)
#   - clicked        — клиент кликнул по ссылке внутри письма (ROI-калькулятор!)
#   - hard_bounce    — навсегда не доставлено (несуществующий ящик)
#   - soft_bounce    — временно (переполнен, временно недоступен)
#   - spam           — клиент пометил как спам ← ⚠️ ВАЖНО
#   - unsubscribed   — клиент отписался по нашей ссылке
#
# В UniSender Go в настройках вебхуков: указать URL `/webhooks/unisender` и
# HMAC-секрет, который мы сравним с заголовком `X-Auth-Token` (или подобным —
# проверим в их UI). На старте принимаем без проверки, если секрет не задан
# в .env — но логируем warning, что это небезопасно.
#
# В payload UniSender кладёт метаданные, которые мы передавали в send(...) —
# наш `metadata.inn` и `metadata.lead_name`. Это и есть наш «обратный канал»
# для сопоставления событий с лидами.


class UnisenderEventOut(BaseModel):
    """Ответ UniSender на наш вебхук — они не используют тело,
    но 200 ↔ 4xx ↔ 5xx им важно для ретраев."""
    status: str  # accepted | unknown_event | lead_not_found | duplicate
    inn: str | None = None
    new_stage: str | None = None


# События, которые меняют поведение воронки.
# - hard_bounce: помечаем email как невалидный, лид → LOST (бессмысленно слать)
# - spam: жалоба — жёсткий блок (152-ФЗ-эквивалент, репутация домена)
# - unsubscribed: явная отписка → UNSUBSCRIBED
# - clicked: клиент перешёл по ROI-ссылке → стадия DEMO_VIEWED (если ниже)
# Остальные — просто пишем в outreach_log[i].events[] для аналитики.
BOUNCE_EVENTS = {"hard_bounce"}
SPAM_EVENTS = {"spam", "complained"}
UNSUB_EVENTS = {"unsubscribed"}
CLICK_EVENTS = {"clicked"}
# Стадии, выше которых не понижаем (см. ту же логику в Tilda-webhook).
NON_DEMOTABLE_STAGES = (LeadStage.WON, LeadStage.UNSUBSCRIBED, LeadStage.LOST)


@router.api_route("/unisender", methods=["GET", "HEAD"], include_in_schema=False)
async def unisender_webhook_probe() -> dict[str, str]:
    """Admin-probe от UniSender Go при сохранении webhook'а в кабинете.

    UniSender Go (и некоторые провайдеры — HEAD'ом) перед сохранением
    дёргает URL ради 200 OK. Без этой ветки сохранение в кабинете
    проваливается, потому что POST-only endpoint отдаёт 405.
    """
    return {"status": "ok"}


@router.post("/unisender", response_model=UnisenderEventOut)
async def unisender_webhook(
    request: Request,
    db: Session = Depends(get_db),
) -> UnisenderEventOut:
    """Webhook от UniSender Go.

    UniSender шлёт массив событий в одном запросе:
        {"auth": "...", "events_by_user": [{"user_id": ..., "events": [...]}]}
    или плоский список — формат меняется по версиям. Поддерживаем оба.
    """
    raw_body = await request.body()

    # HMAC-проверка (если секрет задан). Если не задан — логируем warning.
    if settings.unisender_webhook_secret:
        # UniSender Go в их UI добавления webhook'а не предлагает отдельного
        # поля для токена — кабинет принимает его как query-параметр в URL:
        # https://api.aidigitalservice.ru/webhooks/unisender?token=<secret>
        # На всякий случай также принимаем X-Auth-Token / Authorization
        # (header'ы) и поле `auth` в body (это было документировано в Sprint 4
        # и остаётся для обратной совместимости).
        token_query = (
            request.query_params.get("token")
            or request.query_params.get("auth")
            or ""
        )
        token_hdr = request.headers.get("x-auth-token") or request.headers.get("authorization")
        try:
            body_data = json.loads(raw_body or b"{}")
        except json.JSONDecodeError:
            body_data = {}
        token_body = body_data.get("auth") if isinstance(body_data, dict) else None
        provided = (token_query or token_hdr or token_body or "").strip()
        if provided != settings.unisender_webhook_secret:
            logger.warning("UniSender webhook: invalid auth token")
            raise HTTPException(status_code=401, detail="invalid_auth_token")
    else:
        logger.warning(
            "UniSender webhook: UNISENDER_WEBHOOK_SECRET не задан, принимаю без проверки"
        )

    try:
        payload = json.loads(raw_body or b"{}")
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=400, detail=f"bad_json: {e}") from e

    # Нормализуем оба формата в плоский список событий.
    events: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        if isinstance(payload.get("events_by_user"), list):
            for chunk in payload["events_by_user"]:
                events.extend(chunk.get("events") or [])
        elif isinstance(payload.get("events"), list):
            events = payload["events"]
        else:
            # Один event без обёртки
            events = [payload]
    elif isinstance(payload, list):
        events = payload

    if not events:
        return UnisenderEventOut(status="accepted")

    # Обрабатываем каждое событие. Возвращаем статус последнего —
    # этого достаточно для UniSender (они не интерпретируют тело).
    last_status = "accepted"
    last_inn: str | None = None
    last_stage: str | None = None

    for event in events:
        event_name = (event.get("event_name") or event.get("event") or "").lower()
        event_data = event.get("event_data") or event
        metadata = event_data.get("metadata") or event.get("metadata") or {}
        inn = (metadata.get("inn") or "").strip()

        # UniSender Go использует обобщённое event_name='transactional_email_status',
        # а конкретный подсобытие живёт в event_data['status']: 'accepted',
        # 'delivered', 'opened', 'clicked', 'hard_bounce', 'soft_bounce', 'spam',
        # 'unsubscribed', и т.д. Берём substatus, fallback на event_name для
        # обратной совместимости с legacy/test форматами, где статус был в имени.
        substatus = (event_data.get("status") if isinstance(event_data, dict) else None) or ""
        effective_status = (substatus or event_name).lower().strip()

        if not inn:
            # Без metadata.inn событие не привязать — пропускаем (например,
            # webhook от старых писем до Sprint 4 metadata-attach).
            logger.info("UniSender webhook: событие {} без inn — пропуск", effective_status)
            last_status = "unknown_event"
            continue

        # === Sprint 12, вариант C: запись в email_events ВНЕ ЗАВИСИМОСТИ от
        # того, есть ли лид в leads (Re-engagement Agent + check_domain_health
        # читают только email_events). Если ИНН тестовый и лида нет — FK
        # violation на insert, ловим IntegrityError, событие просто теряется
        # (это и есть желаемое поведение для шума от тест-писем). ===
        normalized = _map_unisender_to_event_type(effective_status)
        if normalized:
            ev_ts = event_data.get("event_time") or event_data.get(
                "delivery_info", {}
            ).get("delivery_subevent_timestamp")
            try:
                if isinstance(ev_ts, (int, float)):
                    event_at_dt = datetime.fromtimestamp(ev_ts, tz=timezone.utc)
                elif isinstance(ev_ts, str) and ev_ts:
                    # UniSender Go шлёт ISO-формат типа "2026-05-25 17:57:00"
                    # или с T-разделителем. fromisoformat() принимает оба.
                    event_at_dt = datetime.fromisoformat(ev_ts.replace("Z", "+00:00"))
                    if event_at_dt.tzinfo is None:
                        event_at_dt = event_at_dt.replace(tzinfo=timezone.utc)
                else:
                    event_at_dt = datetime.now(timezone.utc)
            except (ValueError, TypeError):
                event_at_dt = datetime.now(timezone.utc)

            email_event_id = _make_email_event_id(
                event.get("event_id"),
                inn,
                event_data.get("job_id") or event.get("job_id"),
                effective_status,
                event_at_dt,
            )
            new_email_event = EmailEvent(
                event_id=email_event_id,
                inn=inn,
                provider_message_id=event_data.get("job_id") or event.get("job_id"),
                event_type=normalized,
                event_at=event_at_dt,
                payload=event_data,
            )
            sp = db.begin_nested()  # SAVEPOINT — изолируем от lead-update ниже
            try:
                db.add(new_email_event)
                db.flush()
                sp.commit()
            except IntegrityError as ie:
                sp.rollback()
                # Может быть либо дубль event_id (PK), либо FK violation
                # (inn нет в leads — тестовое письмо). Различаем по message.
                err_text = str(ie.orig) if ie.orig else ""
                if "leads_inn" in err_text or "ForeignKey" in err_text.lower() or "foreign key" in err_text.lower():
                    logger.info(
                        "email_events: inn={} нет в leads — событие {} пропущено",
                        inn, effective_status,
                    )
                else:
                    logger.debug(
                        "email_events: дубль event_id={} — пропускаем", email_event_id
                    )
        else:
            logger.debug(
                "email_events: status={!r} не маппится → пропускаем", effective_status
            )

        # Sprint 4: lead-side обработка (enrichment.delivery_events + stage demote).
        # Эту часть пропускаем для лидов, которых нет в БД (тестовые письма).
        lead = db.get(Lead, inn)
        if lead is None:
            logger.info("UniSender webhook: лид {} не найден ({})", inn, effective_status)
            last_status, last_inn = "lead_not_found", inn
            continue

        # Записываем событие в enrichment.outreach_log[last_entry].events[]
        # (или в новый ключ enrichment.delivery_events[], если outreach_log пустой).
        delivery_events = list((lead.enrichment or {}).get("delivery_events") or [])
        evt_record = {
            "event_name": effective_status,
            "received_at": datetime.now(timezone.utc).isoformat(),
            "provider_job_id": (event_data.get("job_id") or event.get("job_id")),
            "email": event_data.get("email"),
            "url": event_data.get("url"),  # для clicked
            "reason": event_data.get("delivery_info", {}).get("delivery_status"),
        }
        # Дедуп по (event_name, provider_job_id, received_at-минута)
        dedup_key = (effective_status, evt_record["provider_job_id"], evt_record["received_at"][:16])
        if any(
            (e.get("event_name"), e.get("provider_job_id"), (e.get("received_at") or "")[:16]) == dedup_key
            for e in delivery_events
        ):
            logger.info("UniSender webhook: дубль {} для {}", effective_status, inn)
            last_status, last_inn = "duplicate", inn
            continue
        delivery_events.append(evt_record)

        # Решаем по стадии
        new_stage: LeadStage | None = None
        if effective_status in BOUNCE_EVENTS:
            # Письмо не доставится никогда → LOST, чтобы Outreach не пытался ретраить
            if lead.stage not in NON_DEMOTABLE_STAGES:
                new_stage = LeadStage.LOST
        elif effective_status in SPAM_EVENTS:
            # Жалоба — жёсткий блок навсегда
            new_stage = LeadStage.UNSUBSCRIBED
        elif effective_status in UNSUB_EVENTS:
            new_stage = LeadStage.UNSUBSCRIBED
        elif effective_status in CLICK_EVENTS:
            # Клиент кликнул по ROI-ссылке → если он ещё не в DEMO_VIEWED/выше — поднимаем.
            # Tilda webhook потом поднимет до MEETING_REQUESTED, если заполнит форму.
            if lead.stage in (LeadStage.SENT, LeadStage.PITCHED, LeadStage.QUALIFIED):
                new_stage = LeadStage.DEMO_VIEWED

        payload_jsonb = json.dumps({"delivery_events": delivery_events}, ensure_ascii=False)
        values: dict[str, Any] = {
            "enrichment": Lead.enrichment.op("||")(payload_jsonb),
        }
        if new_stage is not None:
            values["stage"] = new_stage

        db.execute(update(Lead).where(Lead.inn == inn).values(**values))
        db.commit()

        last_status, last_inn = "accepted", inn
        last_stage = new_stage.value if new_stage else lead.stage.value
        logger.info(
            "UniSender webhook: лид {} событие={} → stage={}",
            inn, effective_status, last_stage,
        )

    return UnisenderEventOut(status=last_status, inn=last_inn, new_stage=last_stage)


# ---- Sprint 12, вариант C: маппинг event_name → email_events.event_type ----

# UniSender Go исторически слал короткие имена (hard_bounce, spam),
# а наша CHECK-constraint требует нормализованных (hard_bounced, spam_complaint).
_UNISENDER_EVENT_NAME_MAP: dict[str, str] = {
    "hard_bounce": "hard_bounced",
    "hard_bounced": "hard_bounced",
    "soft_bounce": "soft_bounced",
    "soft_bounced": "soft_bounced",
    "spam": "spam_complaint",
    "complained": "spam_complaint",
    "spam_complaint": "spam_complaint",
    "unsubscribed": "unsubscribed",
    "opened": "opened",
    "clicked": "clicked",
    "delivered": "delivered",
    # Generic bounce (UniSender может прислать без hard/soft уточнения).
    # Сохраняем как "bounced" — отдельная категория в CHECK, не путаем
    # с hard_bounced в стадии demote.
    "bounce": "bounced",
    "bounced": "bounced",
    # "sent" / "accepted" — принято MTA, это не наш бизнес-«отправлен».
    # Не пишем в email_events, чтобы не плодить шум.
    # NB: "sent" возвращается UniSender'ом как статус доставки, а не как
    # имя нашей бизнес-стадии. Если в будущем UniSender добавит ещё имена —
    # допишем по факту наблюдения в DEBUG-логе.
}


def _map_unisender_to_event_type(event_name: str) -> str | None:
    """Нормализует UniSender event_name → email_events.event_type или None.

    Returns:
        Строку из CHECK constraint ("opened", "hard_bounced" и т.д.)
        или None если событие не нужно писать (например "sent" / "queued").
    """
    return _UNISENDER_EVENT_NAME_MAP.get((event_name or "").lower())


def _make_email_event_id(
    explicit: str | None,
    inn: str,
    provider_job_id: str | None,
    event_name: str,
    event_at: datetime,
) -> str:
    """Возвращает event_id для `email_events`.

    Если UniSender Go передал `event_id` — используем его напрямую.
    Иначе — конструируем суррогатный sha256-хеш (первые 32 hex-символа)
    из `(inn, job_id, event_name, timestamp)`. Стабильный для одинаковых
    событий, что гарантирует дедупликацию через PK при повторных доставках.

    Args:
        explicit: значение `event.get("event_id")` из UniSender payload.
        inn: ИНН лида (из metadata.inn).
        provider_job_id: job_id из event_data (UniSender рассылка).
        event_name: оригинальное event_name до нормализации.
        event_at: datetime события (aware UTC).

    Returns:
        Строка до 64 символов (ограничение колонки).
    """
    if explicit:
        return str(explicit)
    seed = f"{inn}:{provider_job_id or ''}:{event_name}:{int(event_at.timestamp())}".encode()
    return hashlib.sha256(seed).hexdigest()[:32]


# ════════════════════════════════════════════════════════════════════════
# Tilda Audit (Sprint 5 — Briefer)
# ════════════════════════════════════════════════════════════════════════
#
# Webhook расширенного аудита (5-7 вопросов). Приходит от Tilda-страницы
# `/audit`. Сразу зовём Briefer-агента, который:
#   1. Считает score боли (детерминированные правила, без LLM на старте).
#   2. Выбирает recommended_package из VALID_PACKAGES.
#   3. Поднимает стадию (BRIEFED если score ≥ threshold, иначе UNDER_QUALIFIED).
#   4. Отправляет авто-письмо (через тот же UniSender Go, mimo daily_send_quota —
#      это transactional, не outreach).
#
# Защита: Basic-Auth через header `X-Audit-Token`. Сверяем с
# settings.audit_webhook_secret. Если секрет НЕ задан — 503 (в отличие от
# roi-tilda, где принимаем без подписи в MVP-режиме; аудит-форма публичная,
# поэтому без защиты её слишком легко заспамить).


class AuditSubmissionOut(BaseModel):
    """Что отдаём Tilda обратно. Body не используется, но статус важен:
    202 при дубле/lead_not_found чтобы Tilda не ретраила."""
    status: str  # accepted | duplicate | lead_not_found
    inn: str | None = None
    new_stage: str | None = None
    score: int | None = None
    recommended_package: str | None = None


def _extract_audit_submission(
    data: dict[str, Any],
) -> tuple[str, str, dict[str, Any], str | None]:
    """Достать (inn, submitted_at, raw_answers, niche_type) из Tilda-payload.

    Tilda кладёт служебные поля (`tildaspec`, `formid`, `formname`) — отрезаем.
    `utm_inn` — обязательное hidden-поле в форме (см. docs/sprint5_briefer_setup.md).
    `type` (v9.1, 2026-05-19) — hidden-поле, заполняется JS-скриптом из
    URL-параметра `?type=`. Допустимые значения:
    manufacturing/legal/wholesale/services. None если поле отсутствует —
    тогда Briefer возьмёт wholesale-ветку (backwards-compat).
    """
    inn = (data.get("inn") or data.get("utm_inn") or "").strip()
    if not inn or not inn.isdigit() or len(inn) not in (10, 12):
        raise HTTPException(status_code=400, detail="invalid_or_missing_inn")

    submitted_at = data.get("submitted_at") or datetime.now(timezone.utc).isoformat()

    niche_type = (data.get("type") or "").strip().lower() or None
    # whitelist — чтобы случайный мусор не попал в скоринг; единый источник
    # briefer.VALID_NICHE_TYPES (новые ниши подхватываются автоматически).
    if niche_type is not None and niche_type not in VALID_NICHE_TYPES:
        niche_type = None

    SERVICE_KEYS = {
        "inn", "utm_inn", "submitted_at", "tildaspec", "formid", "formname",
        "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
        "type",  # niche-type hidden-поле, не часть ответов анкеты
        "exp", "sig",  # v9.2: HMAC-подпись, проверяется webhook'ом
        "test",  # tilda probe-маркер
    }
    raw_answers = {k: v for k, v in data.items() if k not in SERVICE_KEYS}

    return inn, submitted_at, raw_answers, niche_type


@router.post("/audit-tilda", response_model=AuditSubmissionOut)
async def audit_tilda_webhook(
    request: Request,
    db: Session = Depends(get_db),
) -> AuditSubmissionOut:
    """Webhook расширенного Tilda-аудита (5-7 вопросов).

    Защита (v9.2, 2026-05-19): HMAC-подпись URL.
    Pain-Mapper при генерации pitch подписывает (inn, type, exp) секретом
    `audit_hmac_secret` и кладёт `&exp=&sig=` в URL аудита. Tilda-форма
    передаёт эти поля в submission. Webhook проверяет подпись —
    публичный секрет в HTML-блоке Tilda больше не нужен.

    Старая защита через `audit_webhook_secret` отключена (см. settings.py).
    """
    if not settings.audit_hmac_secret:
        # Без HMAC-секрета подписи генерироваться не будут и проверяться нечем.
        logger.error("Audit webhook: AUDIT_HMAC_SECRET не задан, endpoint выключен")
        raise HTTPException(
            status_code=503,
            detail="audit_webhook_not_configured",
        )

    # Парс payload (JSON или form-urlencoded — поддерживаем оба)
    raw_body, data = await _parse_payload(request)

    # Tilda при сохранении Webhook'а шлёт probe `test=test` и ожидает 200 OK,
    # иначе отказывается сохранять подключение. См. help-ru.tilda.cc/forms/webhook.
    # Probe пропускаем БЕЗ проверки подписи: у Tilda своих параметров exp/sig нет.
    if data.get("test") == "test" and len(data) <= 2:
        logger.info("Audit webhook: Tilda probe (test=test) — отвечаем 200")
        return AuditSubmissionOut(status="probe_ok")

    inn, submitted_at, raw_answers, niche_type = _extract_audit_submission(data)

    # Проверка HMAC-подписи. exp/sig должны быть и в URL (query) при GET-загрузке
    # страницы, и в POST-payload (JS форвардит их через hidden-поля или fetch
    # FormData). Принимаем из обоих источников; payload приоритетнее.
    sig = (data.get("sig") or request.query_params.get("sig") or "").strip()
    exp_raw = (data.get("exp") or request.query_params.get("exp") or "").strip()
    try:
        exp = int(exp_raw) if exp_raw else 0
    except ValueError:
        exp = 0

    # niche_type обязателен для подписи: без него подписи нет (см. _personalize_url
    # в pain_mapper/runner.py). Если type=None — это submission с дефолтного блока
    # (Tilda не подставила hidden type), значит и подпись не приходит → 403.
    if not niche_type:
        logger.warning("Audit webhook: niche_type отсутствует, отклонено (inn={})", inn)
        raise HTTPException(status_code=403, detail="signature_required")

    from backend.core.audit_signing import verify as verify_audit_sig
    ok, reason = verify_audit_sig(inn=inn, niche_type=niche_type, exp=exp, sig=sig)
    if not ok:
        logger.warning(
            "Audit webhook: подпись отклонена (inn={}, niche={}, reason={})",
            inn, niche_type, reason,
        )
        if reason == "expired":
            raise HTTPException(status_code=410, detail="link_expired")
        # bad_signature / bad_format / secret_not_configured — всё в 403,
        # без деталей наружу.
        raise HTTPException(status_code=403, detail="signature_invalid")

    utm = {k: v for k, v in data.items() if k.startswith("utm_")}
    fallback = {"utm_source": data.get("utm_orig")} if data.get("utm_orig") else None
    source = normalize_source(utm, fallback_utm=fallback)

    result = await process_audit_async(
        db=db,
        inn=inn,
        raw_answers=raw_answers,
        submitted_at=submitted_at,
        niche_type=niche_type,
        utm_source=source,
    )

    try:
        await _notify_operator(
            "Аудит (рассылка/форма)",
            f"Источник: {source}\nИНН: {inn}\nНиша: {niche_type}\n"
            f"Статус: {result.get('status')} · стадия: {result.get('new_stage')}",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("audit-tilda notify упал: {!r}", exc)

    briefing = result.get("briefing") or {}
    return AuditSubmissionOut(
        status=result["status"],
        inn=result.get("inn"),
        new_stage=result.get("new_stage"),
        score=briefing.get("score") if briefing else None,
        recommended_package=briefing.get("recommended_package") if briefing else None,
    )


# ════════════════════════════════════════════════════════════════════════
# Cold-lead webhook (сайт-витрина, холодный трафик). Ветвление A/B по ИНН.
# ════════════════════════════════════════════════════════════════════════


class ColdLeadOut(BaseModel):
    """Ответ холодной формы. computed_roi_rub фронт показывает посетителю."""

    status: str  # accepted_branch_a | accepted_branch_b | duplicate | rejected_mx | rejected_rate_limit
    computed_roi_rub: int | None = None
    inbound_id: str | None = None
    lead_inn: str | None = None


# Общий суточный потолок ПЛАТНЫХ вызовов (DaData + LLM) из старых форм
# витрины: ветка с ИНН в cold-lead и audit-site. Лимит по IP ниже — в
# памяти каждого из 4 воркеров и до 02.10.2026 видел вместо клиента адрес
# nginx, то есть не держал ничего. Счёт в БД (`usage_events`). За потолком
# заявка не теряется — уходит в inbound, как без ИНН.
WEBHOOK_PAID_DAILY_LIMIT = int(os.environ.get("WEBHOOK_PAID_DAILY_LIMIT", "50"))


def _paid_ok(db: Session, where: str) -> bool:
    """Записывает платный вызов вебхука, если суточный потолок не исчерпан.

    Args:
        db: сессия БД.
        where: имя ручки для журнала.

    Returns:
        True — можно звать DaData/LLM; False — потолок, идём без них.
    """
    if usage.try_spend(db, "webhook_paid", limit=WEBHOOK_PAID_DAILY_LIMIT):
        return True
    logger.warning("{}: суточный потолок DaData/LLM ({}) — заявка в inbound",
                   where, WEBHOOK_PAID_DAILY_LIMIT)
    return False


# In-memory rate-limiter по IP. Перезапуск процесса сбрасывает — приемлемо
# для старта (защита от бот-флуда, не аудит). Состояние per-worker.
_RATE_BUCKET: dict[str, list[float]] = {}


def _rate_ok(ip: str, limit_per_min: int) -> bool:
    now = _time.time()
    window = [t for t in _RATE_BUCKET.get(ip, []) if now - t < 60]
    if len(window) >= limit_per_min:
        _RATE_BUCKET[ip] = window
        return False
    window.append(now)
    _RATE_BUCKET[ip] = window
    return True


async def _notify_operator(subject: str, body: str) -> None:
    """Делегирует в общий notify_operator (email + Telegram). См. notify.py."""
    from backend.services.notify import notify_operator as _n
    await _n(subject, body)


# Поля, которые форма главной шлёт для защиты от ботов (не в анкету).
_ANTISPAM_FIELDS = {"ft", "website", "agree", "submit"}


def _bot_reason(data: dict[str, Any]) -> str | None:
    """Почему заявка похожа на бота, или None для живого посетителя.

    Скрипт страницы шлёт `ft` — сколько мс форма была открыта. Бот, который
    постит прямо на адрес формы (29.10.2026), страницу не открывает и `ft`
    не шлёт. `website` — скрытое поле-ловушка: человек его не видит.

    Args:
        data: Поля заявки.

    Returns:
        Причина отказа для журнала или None.
    """
    if (data.get("website") or "").strip():
        return "honeypot"
    try:
        fill_ms = int(data.get("ft") or "")
    except ValueError:
        return "no_fill_time"
    if fill_ms < settings.cold_lead_min_fill_ms:
        return "too_fast"
    return None


async def _notify_cold_lead(row: InboundLead, first_seen: datetime | None = None) -> None:
    """Ветка B: заявка без ИНН — всё, что человек написал о себе.

    Args:
        row: Заявка.
        first_seen: Дата первой заявки с этой почты, если эта — повторная.
    """
    answers = row.roi_answers or {}
    lines = [
        ("Имя", row.name),
        ("Email", row.email),
        ("Телефон / Telegram", row.phone),
        ("Что нужно", answers.get("need")),
        ("Комментарий", answers.get("comment")),
        ("Ниша", row.niche_type),
        ("ROI, ₽/мес", row.computed_roi_rub),
        ("Источник", (row.utm or {}).get("utm_source")),
        ("Первая заявка", first_seen.strftime("%d.%m.%Y") if first_seen else None),
    ]
    await _notify_operator(
        "Повторная заявка с сайта" if first_seen else "Новая заявка с сайта",
        "\n".join(f"{k}: {v}" for k, v in lines if v not in (None, "")),
    )


async def _notify_branch_a(*, inn: str, email: str, niche: str, roi: int | None) -> None:
    """Ветка A: горячий лид с сайта уже в leads (BRIEFED), pitch на столе —
    оператор должен дать сигнал на ручную отправку (Замечание 3б)."""
    await _notify_operator(
        "Горячий лид с сайта (ИНН известен, pitch готов)",
        f"ИНН: {inn}\nEmail: {email}\nНиша: {niche}\nROI: {roi}\n"
        "Лид в leads (BRIEFED), pitch в карточке. Отправка — вручную.",
    )


@router.post("/cold-lead", response_model=ColdLeadOut)
async def cold_lead_webhook(
    request: Request, db: Session = Depends(get_db)
) -> ColdLeadOut:
    """Приём холодной заявки с сайта-витрины. Без HMAC; ИНН опционален.

    Ветка A (валидный ИНН): сразу в leads (BRIEFED), ниша по ОКВЭД, pitch
    автоматом, письмо — вручную. Ветка B (нет/невалидный ИНН): в inbound_leads.
    """
    raw, data = await _parse_payload(request)
    if data.get("test") == "test" and len(data) <= 2:
        return ColdLeadOut(status="accepted_branch_b")

    bot = _bot_reason(data)
    if bot:
        # Не выбрасываем: 30.10 так потерялась живая заявка со старой страницы
        # из кэша браузера (без ft). Лежит со статусом spam, без Telegram.
        # Боту отвечаем как человеку — не подсказываем, что его отсеяли.
        db.add(InboundLead(
            email=(data.get("email") or "").strip().lower()[:255],
            phone=data.get("phone"), name=data.get("name"), status=InboundStatus.SPAM,
            roi_answers={"spam_reason": bot, **{k: v for k, v in data.items()
                                                if k in ("need", "comment", "website", "ft")}},
            utm={k: v for k, v in data.items() if k.startswith("utm_")},
        ))
        db.commit()
        logger.info("cold-lead исход: spam reason={}", bot)
        return ColdLeadOut(status="accepted_branch_b")

    email = (data.get("email") or "").strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="email_required")

    ip = request.client.host if request.client else "unknown"
    if not _rate_ok(ip, settings.cold_lead_rate_limit_per_min):
        logger.info("cold-lead исход: rejected_rate_limit ip={}", ip)
        return ColdLeadOut(status="rejected_rate_limit")

    if not has_mx_record(email):
        logger.info("cold-lead исход: rejected_mx email={}", email)
        return ColdLeadOut(status="rejected_mx")

    inn_raw = (data.get("inn") or "").strip()
    inn_valid = inn_raw.isdigit() and len(inn_raw) in (10, 12)
    if inn_valid and not _paid_ok(db, "cold-lead"):
        inn_valid = False

    logger.info(
        "cold-lead приём: email_domain={} has_inn={}",
        (email.split("@")[-1] if "@" in email else "?"), bool(inn_raw),
    )

    SERVICE = {"email", "inn", "name", "phone", "type", "test", "submitted_at"} | _ANTISPAM_FIELDS
    utm = {k: v for k, v in data.items() if k.startswith("utm_")}
    roi_answers = {
        k: v for k, v in data.items() if k not in SERVICE and not k.startswith("utm_")
    }
    niche_form = (data.get("type") or "").strip().lower() or None

    if inn_valid:
        # Ветка A: ниша ПО ОКВЭД из DaData (Блокер 1), fail-soft на name.
        niche, _okved = await resolve_niche_by_inn(inn_raw, name=data.get("name"))
        roi = compute_cold_roi(niche, roi_answers)
        # process_audit_async создаёт/находит лид по inn и поднимает стадию.
        await process_audit_async(
            db=db, inn=inn_raw, raw_answers=roi_answers, niche_type=niche
        )
        # Pitch — падучий LLM-вызов: НЕ должен ломать показ ROI посетителю.
        try:
            await map_pain(inn_raw)  # pitch в enrichment; письмо НЕ шлём
        except Exception as exc:  # noqa: BLE001 — pitch догенерим позже, ROI важнее
            logger.warning("cold-lead ветка A: map_pain упал для {}: {!r}", inn_raw, exc)
        await _notify_branch_a(inn=inn_raw, email=email, niche=niche, roi=roi)
        logger.info("cold-lead исход: accepted_branch_a inn={}", inn_raw)
        return ColdLeadOut(
            status="accepted_branch_a", computed_roi_rub=roi, lead_inn=inn_raw
        )

    # Ветка B: нет/невалидный ИНН → inbound_leads.
    roi = compute_cold_roi(niche_form, roi_answers)
    existing = db.scalars(
        select(InboundLead).where(
            InboundLead.email == email,
            InboundLead.status.in_([InboundStatus.NEW, InboundStatus.QUALIFIED]),
        )
    ).first()
    if existing:
        # Повторный заход с рекламы = интерес, не дубль: освежаем существующую.
        existing.roi_answers = roi_answers
        existing.utm = utm
        existing.computed_roi_rub = roi
        existing.name = data.get("name") or existing.name
        existing.phone = data.get("phone") or existing.phone
        db.commit()
        db.refresh(existing)
        # 30.10: повтор уходил без Telegram — живая заявка терялась в списке.
        await _notify_cold_lead(existing, first_seen=existing.created_at)
        logger.info("cold-lead исход: duplicate email={}", email)
        return ColdLeadOut(
            status="duplicate", computed_roi_rub=roi, inbound_id=str(existing.id)
        )

    row = InboundLead(
        email=email,
        phone=data.get("phone"),
        name=data.get("name"),
        niche_type=niche_form,
        roi_answers=roi_answers,
        computed_roi_rub=roi,
        utm=utm,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    await _notify_cold_lead(row)  # вторичное уведомление
    logger.info("cold-lead исход: accepted_branch_b id={}", str(row.id))
    return ColdLeadOut(
        status="accepted_branch_b", computed_roi_rub=roi, inbound_id=str(row.id)
    )


# ════════════════════════════════════════════════════════════════════════
# Audit-site webhook (сайт-витрина, страница аудита). БЕЗ HMAC, ИНН опционален.
# ════════════════════════════════════════════════════════════════════════


class AuditSiteOut(BaseModel):
    """Ответ аудита с витрины (без HMAC)."""
    status: str  # probe_ok | accepted_inn | accepted_inbound | duplicate | rejected_mx | rejected_rate_limit | error
    computed_roi_rub: int | None = None
    inbound_id: str | None = None
    lead_inn: str | None = None


def _save_audit_inbound(
    db: Session, *, email: str, phone: str | None, name: str | None,
    niche_form: str | None, raw_answers: dict[str, Any], source: str = "site",
) -> AuditSiteOut | None:
    """Сохраняет ответы аудита в inbound_leads (дедуп по email).

    Общая логика для ветки «нет ИНН» и ветки «ИНН есть, но лида в leads
    нет» (Critical C1 финал-ревью) — не терять ответы посетителя ни в
    одном из случаев.

    Возвращает готовый `AuditSiteOut`, либо `None` при сбое БД (I1:
    коммит не должен падать молча — вызывающий код обязан вернуть
    `status="error"`).
    """
    roi = compute_cold_roi(niche_form, raw_answers)
    try:
        existing = db.scalars(
            select(InboundLead).where(
                InboundLead.email == email,
                InboundLead.status.in_([InboundStatus.NEW, InboundStatus.QUALIFIED]),
            )
        ).first()
        if existing:
            existing.roi_answers = raw_answers
            existing.computed_roi_rub = roi
            db.commit()
            return AuditSiteOut(status="duplicate", computed_roi_rub=roi,
                                inbound_id=str(existing.id))

        row = InboundLead(email=email, phone=phone, name=name,
                          niche_type=niche_form, roi_answers=raw_answers,
                          computed_roi_rub=roi, utm={"utm_source": source})
        db.add(row)
        db.commit()
        db.refresh(row)
        return AuditSiteOut(status="accepted_inbound", computed_roi_rub=roi,
                            inbound_id=str(row.id))
    except Exception as exc:  # noqa: BLE001 — не терять лид молча (I1)
        logger.error("audit-site: сохранение inbound упало email={}: {!r}", email, exc)
        db.rollback()
        return None


@router.post("/audit-site", response_model=AuditSiteOut)
async def audit_site_webhook(
    request: Request, db: Session = Depends(get_db)
) -> AuditSiteOut:
    """Аудит с сайта-витрины (холодный трафик, БЕЗ HMAC). ИНН опционален.

    Есть ИНН → leads через Briefer (BRIEFED/UNDER_QUALIFIED). Нет → inbound_leads.
    Защита: rate-limit по IP + MX-проверка email (как cold-lead)."""
    raw, data = await _parse_payload(request)
    if data.get("test") == "test" and len(data) <= 2:
        return AuditSiteOut(status="probe_ok")

    email = (data.get("email") or "").strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="email_required")

    ip = request.client.host if request.client else "unknown"
    inn_raw = (data.get("inn") or "").strip()
    logger.info("audit-site приём: email_domain={} has_inn={}",
                email.split("@")[-1] if "@" in email else "?", bool(inn_raw))

    if not _rate_ok(ip, settings.cold_lead_rate_limit_per_min):
        logger.info("audit-site исход: rejected_rate_limit ip={}", ip)
        return AuditSiteOut(status="rejected_rate_limit")
    if not has_mx_record(email):
        logger.info("audit-site исход: rejected_mx email={}", email)
        return AuditSiteOut(status="rejected_mx")

    niche_form = (data.get("type") or "").strip().lower() or None
    SERVICE = {"email", "inn", "name", "phone", "type", "test", "submitted_at"}
    raw_answers = {k: v for k, v in data.items()
                   if k not in SERVICE and not k.startswith("utm_")}
    inn_valid = inn_raw.isdigit() and len(inn_raw) in (10, 12)
    if inn_valid and not _paid_ok(db, "audit-site"):
        inn_valid = False

    utm = {k: v for k, v in data.items() if k.startswith("utm_")}
    fallback = {"utm_source": data.get("utm_orig")} if data.get("utm_orig") else None
    source = normalize_source(utm, fallback_utm=fallback)

    if inn_valid:
        niche, _okved = await resolve_niche_by_inn(inn_raw, name=data.get("name"))
        result = await process_audit_async(db=db, inn=inn_raw, raw_answers=raw_answers,
                                           niche_type=niche or niche_form,
                                           utm_source=source)
        if result.get("status") == "lead_not_found":
            # C1 (финал-ревью): ИНН есть, но лида в leads нет — process_audit_async
            # ответы не сохраняет. Не врём «лид в leads», а кладём в inbound —
            # тот же путь, что и для заявок без ИНН (кейс Салавата).
            out = _save_audit_inbound(
                db, email=email, phone=data.get("phone"), name=data.get("name"),
                niche_form=niche or niche_form, raw_answers=raw_answers, source=source,
            )
            if out is None:
                return AuditSiteOut(status="error")
            await _notify_operator(
                "Аудит с сайта (ИНН ещё не в базе)",
                f"Источник: {source}\nИНН: {inn_raw}\nEmail: {email}\nНиша: {niche or niche_form}\n"
                f"Аудит с сайта (ИНН {inn_raw} ещё не в базе — в inbound).",
            )
            logger.info("audit-site исход: accepted_inbound (inn не в leads) email={}", email)
            return out

        await _notify_operator(
            "Аудит с сайта (ИНН известен)",
            f"Источник: {source}\nИНН: {inn_raw}\nEmail: {email}\nНиша: {niche or niche_form}\n"
            "Лид в leads после аудита (BRIEFED/UNDER_QUALIFIED). ТЗ — по кнопке.",
        )
        logger.info("audit-site исход: accepted_inn inn={}", inn_raw)
        return AuditSiteOut(status="accepted_inn", lead_inn=inn_raw)

    # Без ИНН → inbound_leads, оператор квалифицирует вручную
    out = _save_audit_inbound(
        db, email=email, phone=data.get("phone"), name=data.get("name"),
        niche_form=niche_form, raw_answers=raw_answers, source=source,
    )
    if out is None:
        return AuditSiteOut(status="error")
    if out.status == "duplicate":
        await _notify_operator("Аудит с сайта (нужен ИНН)",
                               f"Источник: {source}\nEmail: {email}\nНиша: {niche_form}\n(обновлён existing inbound)")
        logger.info("audit-site исход: duplicate email={}", email)
    else:
        await _notify_operator("Аудит с сайта (нужен ИНН)",
                               f"Источник: {source}\nEmail: {email}\nНиша: {niche_form}\nROI: {out.computed_roi_rub}")
        logger.info("audit-site исход: accepted_inbound id={}", out.inbound_id)
    return out
