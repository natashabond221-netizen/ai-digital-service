"""
Replies-агент — Sprint 3.

Поток для одного входящего ответа клиента:

    1. Найти лид по контакту (channel + handle/email/phone).
    2. Первый LLM-проход (`task_type="fast"`): классификация в один из
       классов (REPLIED_HOT / REPLIED_WARM / LOST / UNSUBSCRIBED) +
       reason_code + confidence + summary.
       Pydantic Structured Outputs — JSON всегда валиден.
    3. Если confidence < settings.replies_autoclassify_threshold (0.8) →
       стадия PENDING_REVIEW, человек подтверждает руками в Inbox.
    4. Если первый проход вернул UNSUBSCRIBED → ВТОРОЙ проход
       (`task_type="analyst"`, T=0.0) — агент-критик. Только при
       `confirm=true` коммитим UNSUBSCRIBED. Иначе — PENDING_REVIEW.
       Цена: +1 LLM-вызов на ~5% ответов (UNSUBSCRIBED — редкий класс).
       Страховка от ложного 152-ФЗ-блока тёплого клиента.
    5. Запись в `enrichment.replies[]` (полный текст + классификация),
       обновление stage. Идемпотентность по (channel, provider_message_id).

Замечания:
- На Sprint 3 источник ответов — внешний скрипт (TenChat-бот, IMAP-ловец и
  т.д.) дёргает функцию `process_reply(...)` напрямую. Реальный inbox-poller
  TenChat — после POC канала.
- Поиск лида по handle/email сейчас нестрогий (см. `_find_lead_by_contact`):
  если в БД нет матча по точному ключу, ищем по нормализованному телефону,
  потом по домену email. Намеренно не бросаем — отдаём `None` и Inbox
  показывает «Прилёг ответ от <handle>, привязки нет — выберите лид руками».
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from loguru import logger
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import or_, select, update

from backend.channels import ChannelRecipient
from backend.channels.email_unisender import get_email_channel
from backend.core.llm_router import router as llm_router
from backend.core.settings import settings
from backend.db.models import Lead, LeadStage
from backend.db.session import SessionLocal

# Возможные классы (всё, что Replies-агент имеет право назначать).
ReplyClass = Literal[
    "REPLIED_HOT",       # запросил ROI-калькулятор / расчёт / встречу
    "REPLIED_WARM",      # вежливое «не сейчас», но интересно — реаниматор через 3 мес
    "LOST",              # явный отказ, без перспективы
    "UNSUBSCRIBED",      # просьба перестать писать → 152-ФЗ-блок
    "PENDING_REVIEW",    # неоднозначный ответ — на ручное подтверждение
]

ReasonCode = Literal[
    "no_budget",                # «нет бюджета», «дорого»
    "already_have_solution",    # «у нас уже есть»
    "bad_timing",               # «не сейчас», «через квартал»
    "wrong_contact",            # «вы не туда обратились», «я не ЛПР»
    "not_interested_generic",   # общее «не интересно»
    "unsubscribe_request",      # «не пишите», «отпишите»
    "interested_followup",      # «расскажите подробнее», «давайте обсудим»
    "other",                    # ничего не подошло
]

# Маппинг класса → стадия LeadStage
CLASS_TO_STAGE: dict[str, LeadStage] = {
    "REPLIED_HOT": LeadStage.REPLIED_HOT,
    "REPLIED_WARM": LeadStage.REPLIED_WARM,
    "LOST": LeadStage.LOST,
    "UNSUBSCRIBED": LeadStage.UNSUBSCRIBED,
    "PENDING_REVIEW": LeadStage.PENDING_REVIEW,
}


# ---------------------------------------------------------------- Pydantic schemas


class ReplyClassification(BaseModel):
    """Что Replies-агент возвращает по одному ответу.

    Используется как Pydantic Structured Output: схема превращается в
    `response_format={"type":"json_schema", "json_schema": {...}}` для
    OpenRouter — провайдер гарантирует валидный JSON.
    """
    reply_class: ReplyClass
    reason_code: ReasonCode
    confidence: float = Field(ge=0.0, le=1.0)
    summary_ru: str = Field(max_length=300)


class UnsubscribeConfirmation(BaseModel):
    """Ответ агента-критика по UNSUBSCRIBED.

    `confirm=true` → коммитим UNSUBSCRIBED. `confirm=false` → переводим
    в PENDING_REVIEW (человек принимает решение).
    """
    confirm: bool
    reason_ru: str = Field(max_length=200)


# ---------------------------------------------------------------- helpers


CLASSIFIER_SYSTEM_PROMPT = """\
Ты помогаешь B2B-сейлзу классифицировать ответы клиентов на холодные письма.

Контекст: мы продаём кастомную разработку мультиагентных систем (MAS) для SMB
в РФ. Письма уходят владельцам бизнеса. Ответы приходят в TenChat/email.

Твоя задача — выбрать ОДИН класс из:
- REPLIED_HOT: клиент готов к следующему шагу. «Расскажите подробнее»,
  «Давайте созвонимся», «Пришлите расчёт», «Интересно», прямой запрос ROI.
- REPLIED_WARM: вежливое «не сейчас, но интересно». «Сейчас не до этого,
  напишите через 2-3 месяца», «Сейчас в отпуске», «Запомним вас».
- LOST: явный отказ без перспективы. «Не интересно», «Не нужно»,
  «У нас уже есть решение», «Бюджета нет».
- UNSUBSCRIBED: явная просьба перестать писать. «Не пишите больше»,
  «Отпишите меня», «Уберите из рассылки», «Перестаньте присылать».
  ВАЖНО: «Не сейчас» — это REPLIED_WARM, а НЕ UNSUBSCRIBED.

Также выбери reason_code (для аналитики причин отказа):
- no_budget / already_have_solution / bad_timing / wrong_contact
- not_interested_generic / unsubscribe_request / interested_followup / other

confidence — твоя уверенность 0.0-1.0. Если ответ короткий и многозначный
(«ОК», «спасибо», «да») — confidence < 0.7.

summary_ru — 1-2 предложения, что именно сказал клиент, по-русски.
"""


CRITIC_SYSTEM_PROMPT = """\
Ты — агент-критик второго уровня. Твоя задача — перепроверить решение
первого классификатора, который пометил ответ клиента как UNSUBSCRIBED.

UNSUBSCRIBED — это жёсткий блок навсегда (152-ФЗ-комплаенс), поэтому цена
ошибки очень высокая: случайно заблокированный тёплый клиент = потерянная
сделка.

Подтверди UNSUBSCRIBED (confirm=true) ТОЛЬКО если в ответе есть однозначное
требование прекратить рассылку: «не пишите», «отпишите», «удалите из базы»,
«перестаньте», «unsubscribe», прямая ссылка на 152-ФЗ.

Если в ответе:
- «сейчас не до этого, напишите через месяц» → confirm=false (это WARM, не unsub)
- «я в отпуске, не беспокойте» → confirm=false (тайминг, не unsub)
- «не интересно» → confirm=false (это LOST, не unsub — клиент не запрещал писать)
- «вы не туда» → confirm=false (wrong_contact, не unsub)
- автоответ типа «я не на работе до X» → confirm=false (это автоматизм)

Лучше False-negative (потом разберёмся вручную) чем False-positive
(заблокировали тёплого клиента).
"""


def _classifier_schema() -> dict[str, Any]:
    """OpenAI/OpenRouter Structured Outputs schema для ReplyClassification.

    Зачем не отдаём `model_json_schema()` напрямую: OpenRouter требует обёртку
    `{"type":"json_schema","json_schema":{"name","schema","strict"}}`.
    Strict=true вынуждает провайдера соблюдать схему точно.
    """
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "ReplyClassification",
            "strict": True,
            "schema": ReplyClassification.model_json_schema(),
        },
    }


def _critic_schema() -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "UnsubscribeConfirmation",
            "strict": True,
            "schema": UnsubscribeConfirmation.model_json_schema(),
        },
    }


def _parse_strict(raw: str, model_cls: type[BaseModel]) -> BaseModel | None:
    """Парсинг с fallback: если provider всё-таки прислал не-strict JSON
    (некоторые модели поверх Structured Outputs обёртывают в ```json…```),
    применяем тот же regex-fallback, что Pain-Mapper.
    """
    if not raw or raw.startswith("Error: цепочка"):
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE)
    candidates = [cleaned]
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        candidates.append(cleaned[start : end + 1])
    for c in candidates:
        try:
            return model_cls.model_validate_json(c)
        except ValidationError:
            continue
    return None


# ---------------------------------------------------------------- lead lookup


_PHONE_RE = re.compile(r"\D")


def _normalize_phone(phone: str | None) -> str | None:
    if not phone:
        return None
    digits = _PHONE_RE.sub("", phone)
    # +7XXX и 8XXX → 7XXX (last 11 digits)
    if len(digits) >= 11:
        return digits[-11:]
    return digits or None


def _find_lead_by_contact(
    db_lookup,
    channel: str,
    handle: str | None,
    email: str | None,
    phone: str | None,
) -> Lead | None:
    """Найти лид по контакту. Возвращает None — это не ошибка."""
    with SessionLocal() as s:
        # Точные матчи в первую очередь
        if email:
            lead = s.execute(
                select(Lead).where(Lead.email == email)
            ).scalar_one_or_none()
            if lead:
                return lead
        norm_phone = _normalize_phone(phone)
        if norm_phone:
            # У нас в БД телефон в исходном виде — ищем like-маской по последним 10 цифрам.
            # Старт +7 / 8 нивелируется через окончание.
            tail10 = norm_phone[-10:]
            lead = s.execute(
                select(Lead).where(Lead.phone.like(f"%{tail10}"))
            ).scalar_one_or_none()
            if lead:
                return lead
        # Если канал = tenchat и есть handle, можно искать в enrichment.tenchat.handle
        if channel == "tenchat" and handle:
            lead = s.execute(
                select(Lead).where(
                    Lead.enrichment["tenchat"]["handle"].astext == handle
                )
            ).scalar_one_or_none()
            if lead:
                return lead
    return None


# ---------------------------------------------------------------- core LLM calls


async def _classify(text: str) -> ReplyClassification | None:
    """Первый проход — общая классификация."""
    raw = await llm_router.acomplete(
        prompt=f"Ответ клиента (как есть, не редактируй):\n\n{text}\n\nКлассифицируй.",
        task_type="fast",
        system_prompt=CLASSIFIER_SYSTEM_PROMPT,
        temperature=0.0,
        max_tokens=300,
        response_format=_classifier_schema(),
    )
    parsed = _parse_strict(raw, ReplyClassification)
    return parsed  # type: ignore[return-value]


async def _confirm_unsubscribe(text: str) -> UnsubscribeConfirmation | None:
    """Второй проход — критик для UNSUBSCRIBED."""
    raw = await llm_router.acomplete(
        prompt=(
            f"Ответ клиента, который первый классификатор пометил как UNSUBSCRIBED:\n\n"
            f"{text}\n\nЭто действительно отписка или что-то другое?"
        ),
        task_type="analyst",
        system_prompt=CRITIC_SYSTEM_PROMPT,
        temperature=0.0,
        max_tokens=200,
        response_format=_critic_schema(),
    )
    parsed = _parse_strict(raw, UnsubscribeConfirmation)
    return parsed  # type: ignore[return-value]


# ---------------------------------------------------------------- public API


@dataclass
class ProcessReplyResult:
    """Что вернёт `process_reply` наружу — для отладки и UI-уведомлений."""
    inn: str | None
    final_class: str  # см. ReplyClass
    final_stage: str  # LeadStage.value
    confidence: float
    reason_code: str
    summary_ru: str
    critic_used: bool = False
    critic_confirmed: bool | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


async def process_reply(
    text: str,
    channel: str,
    provider_message_id: str,
    received_at: str | None = None,
    handle: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    inn: str | None = None,
) -> ProcessReplyResult:
    """Обработать один входящий ответ.

    Args:
        text: текст ответа клиента (как пришёл).
        channel: имя канала, из которого пришло (`tenchat`, `email`, ...).
        provider_message_id: id сообщения у провайдера — ключ дедупа.
        received_at: ISO-время получения (None → now).
        handle / email / phone / inn: способы найти лид. Если задан inn —
            используется напрямую без поиска. Иначе ищем по контактам.
    """
    received_at = received_at or datetime.now(timezone.utc).isoformat()

    # 1. Поиск лида
    lead: Lead | None = None
    if inn:
        with SessionLocal() as s:
            lead = s.get(Lead, inn)
    if lead is None:
        lead = _find_lead_by_contact(None, channel, handle, email, phone)

    if lead is None:
        # Ответ на письмо по разбору заказчика (prospects, скилл /b2b-kp)?
        from backend.services.prospect_telegram import notify_prospect_reply
        if await notify_prospect_reply(email, text):
            return ProcessReplyResult(
                inn=None, final_class="PROSPECT_REPLY", final_stage="replied",
                confidence=1.0, reason_code="prospect", summary_ru="Ответ заказчика по разбору",
            )
        # Пишем в «безадресный» лог через loguru — Inbox-агрегатор подберёт
        # позже, или менеджер в Streamlit увидит, что пришло что-то без привязки.
        logger.warning(
            "Replies: ответ без привязки channel={} handle={} email={} phone={}",
            channel, handle, email, phone,
        )
        return ProcessReplyResult(
            inn=None,
            final_class="PENDING_REVIEW",
            final_stage=LeadStage.PENDING_REVIEW.value,
            confidence=0.0,
            reason_code="other",
            summary_ru="Не удалось найти лида по контакту",
            error="lead_not_found",
        )

    inn = lead.inn

    # Идемпотентность: если этот provider_message_id уже есть в replies[] — выходим.
    existing_replies = list((lead.enrichment or {}).get("replies") or [])
    if any(
        r.get("channel") == channel and r.get("provider_message_id") == provider_message_id
        for r in existing_replies
    ):
        logger.info("Replies: дубль {} для лида {}", provider_message_id, inn)
        return ProcessReplyResult(
            inn=inn,
            final_class="PENDING_REVIEW",
            final_stage=lead.stage.value,
            confidence=0.0,
            reason_code="other",
            summary_ru="duplicate",
            error="duplicate",
        )

    # 2. Первый проход
    classification = await _classify(text)
    if classification is None:
        logger.warning("Replies: классификатор не вернул валидный JSON для {}", inn)
        return _persist_and_return(
            lead=lead, text=text, channel=channel,
            provider_message_id=provider_message_id, received_at=received_at,
            final_class="PENDING_REVIEW", reason_code="other",
            confidence=0.0, summary_ru="Классификатор не сработал",
            critic_used=False, critic_confirmed=None,
            error="classifier_failed",
        )

    final_class: str = classification.reply_class
    confidence = classification.confidence
    critic_used = False
    critic_confirmed: bool | None = None
    error: str | None = None

    # 3. Confidence-порог → PENDING_REVIEW (если не unsub, для unsub — критик)
    threshold = settings.replies_autoclassify_threshold
    if final_class != "UNSUBSCRIBED" and confidence < threshold:
        logger.info(
            "Replies: лид {} confidence={:.2f} < {} → PENDING_REVIEW (изначально {})",
            inn, confidence, threshold, final_class,
        )
        final_class = "PENDING_REVIEW"

    # 4. UNSUBSCRIBED → агент-критик
    if final_class == "UNSUBSCRIBED":
        critic_used = True
        confirmation = await _confirm_unsubscribe(text)
        if confirmation is None:
            # Критик упал — не рискуем, в PENDING_REVIEW
            critic_confirmed = None
            final_class = "PENDING_REVIEW"
            error = "critic_failed"
            logger.warning("Replies: критик не вернул JSON для {}, ставлю PENDING_REVIEW", inn)
        else:
            critic_confirmed = confirmation.confirm
            if not confirmation.confirm:
                final_class = "PENDING_REVIEW"
                logger.info(
                    "Replies: критик отклонил UNSUBSCRIBED для {} — {}",
                    inn, confirmation.reason_ru,
                )
            else:
                logger.info("Replies: критик подтвердил UNSUBSCRIBED для {}", inn)

    result = _persist_and_return(
        lead=lead, text=text, channel=channel,
        provider_message_id=provider_message_id, received_at=received_at,
        final_class=final_class, reason_code=classification.reason_code,
        confidence=confidence, summary_ru=classification.summary_ru,
        critic_used=critic_used, critic_confirmed=critic_confirmed,
        error=error,
    )

    # При первом попадании в REPLIED_HOT отправляем приглашение на Tilda-аудит.
    # Без этого AI-SDR не работает ночью — лид застрянет в replied_hot.
    if result.final_class == "REPLIED_HOT" and not (lead.enrichment or {}).get("audit_invite_log"):
        invite_log = await _send_audit_invite(lead)
        invite_jsonb = json.dumps({"audit_invite_log": invite_log}, ensure_ascii=False)
        with SessionLocal() as s:
            s.execute(
                update(Lead).where(Lead.inn == lead.inn).values(
                    enrichment=Lead.enrichment.op("||")(invite_jsonb),
                )
            )
            s.commit()
        logger.info(
            "Replies: лид {} → audit-invite status={}",
            lead.inn, invite_log.get("status"),
        )

    return result


def _build_audit_invite_email(lead: Lead) -> tuple[str, str]:
    """Тёплое письмо с приглашением на Tilda-аудит (лидмагнит #2).

    Используется при первой классификации REPLIED_HOT — лид сказал «интересно»,
    дальше нужно собрать 5-7 ответов через форму, чтобы Briefer выбрал пакет.

    v9.2 (2026-05-19): ссылка подписана HMAC (audit_signing) и содержит
    `&type=<niche>`. niche берётся из enrichment.pain_verdict.package
    (определён Pain-Mapper'ом). Если package неизвестен — ссылка идёт
    без подписи, webhook её отклонит (см. /webhooks/audit-tilda).
    Стиль текста v9: коллега-предприниматель, без «На связи…» и лозунгов.
    """
    from backend.agents.pain_mapper.prompts import PACKAGE_TO_TYPE
    from backend.core.audit_signing import sign as sign_audit_url

    # Приветствие «Имя Отчество, добрый день» (3+ слов в ФИО)
    parts = (lead.fio_director or "").strip().split()
    if len(parts) >= 3:
        greeting = f"{parts[1]} {parts[2]}, добрый день."
    elif len(parts) == 2:
        greeting = f"{parts[1]}, добрый день."
    else:
        greeting = "Здравствуйте."

    # Подписываем audit-URL: utm_inn + type + exp + sig
    package = (lead.enrichment or {}).get("pain_verdict", {}).get("package")
    niche_type = PACKAGE_TO_TYPE.get(package or "")
    base = f"{settings.audit_url}?utm_inn={lead.inn}&utm_source=ai_sdr"
    if niche_type:
        try:
            exp, sig = sign_audit_url(lead.inn, niche_type)
            audit_link = f"{base}&type={niche_type}&exp={exp}&sig={sig}"
        except RuntimeError as exc:
            logger.error("Replies: не подписал audit-invite для {}: {}", lead.inn, exc)
            audit_link = base  # без подписи, webhook откажет — но письмо доставим
    else:
        logger.warning("Replies: package неизвестен для {}, audit-link без подписи", lead.inn)
        audit_link = base

    body = (
        f"{greeting}\n\n"
        f"Спасибо за интерес. Чтобы подготовить расчёт под ваш бизнес, "
        f"а не общий шаблон, мне нужны короткие ответы по текущим процессам — "
        f"5 вопросов, 5 минут:\n\n"
        f"{audit_link}\n\n"
        f"После этого пришлю первичный план и ROI-расчёт.\n\n"
        f"Если будут вопросы — я на связи здесь, в почте.\n\n"
        f"С уважением,\n"
        f"{settings.sender_name}\n"
        f"{settings.sender_company}"
    )
    subject = "Готов подготовить расчёт — нужно 5 минут вашего времени"
    return subject, body


async def _send_audit_invite(lead: Lead) -> dict[str, Any]:
    """Отправить приглашение на Tilda-аудит. Transactional, не считается в quota.

    Идемпотентность — на стороне вызывающего: перед вызовом проверяем,
    есть ли уже audit_invite_log в enrichment.
    """
    if not lead.email:
        return {"status": "skipped", "reason": "no_email"}
    if not settings.has_email_channel:
        return {"status": "skipped", "reason": "email_channel_not_configured"}

    subject, body = _build_audit_invite_email(lead)
    channel = get_email_channel()
    recipient = ChannelRecipient(
        inn=lead.inn,
        name=lead.name,
        email=lead.email,
        fio_director=lead.fio_director,
    )
    result = await channel.send(recipient, subject, body)
    return {
        "status": result.status.value,
        "provider_message_id": result.provider_message_id,
        "error": result.error,
        "subject": subject,
        "sent_at": datetime.now(timezone.utc).isoformat(),
    }


def _persist_and_return(
    lead: Lead,
    text: str,
    channel: str,
    provider_message_id: str,
    received_at: str,
    final_class: str,
    reason_code: str,
    confidence: float,
    summary_ru: str,
    critic_used: bool,
    critic_confirmed: bool | None,
    error: str | None,
) -> ProcessReplyResult:
    """Записать reply в enrichment.replies[] и обновить stage."""
    new_reply = {
        "channel": channel,
        "provider_message_id": provider_message_id,
        "received_at": received_at,
        "text": text,
        "final_class": final_class,
        "reason_code": reason_code,
        "confidence": confidence,
        "summary_ru": summary_ru,
        "critic_used": critic_used,
        "critic_confirmed": critic_confirmed,
        "error": error,
        "classified_at": datetime.now(timezone.utc).isoformat(),
    }

    existing = list((lead.enrichment or {}).get("replies") or [])
    new_log = existing + [new_reply]

    # Терминальные стадии не понижаем (см. ту же логику в webhook).
    new_stage_enum = CLASS_TO_STAGE[final_class]
    payload_jsonb = json.dumps({"replies": new_log}, ensure_ascii=False)

    with SessionLocal() as s:
        s.execute(
            update(Lead).where(Lead.inn == lead.inn).values(
                enrichment=Lead.enrichment.op("||")(payload_jsonb),
                stage=new_stage_enum,
            )
        )
        s.commit()

    logger.info(
        "Replies: лид {} → stage={} class={} reason={} conf={:.2f}",
        lead.inn, new_stage_enum.value, final_class, reason_code, confidence,
    )

    return ProcessReplyResult(
        inn=lead.inn,
        final_class=final_class,
        final_stage=new_stage_enum.value,
        confidence=confidence,
        reason_code=reason_code,
        summary_ru=summary_ru,
        critic_used=critic_used,
        critic_confirmed=critic_confirmed,
        error=error,
    )


# ---------------------------------------------------------------- CLI


if __name__ == "__main__":
    """CLI для ручной обработки одного ответа:

    python -m backend.agents.replies.runner <ИНН> "<текст ответа>"
    """
    if len(sys.argv) < 3:
        print("Usage: python -m backend.agents.replies.runner <ИНН> '<текст>'")
        sys.exit(1)
    inn_arg = sys.argv[1]
    text_arg = sys.argv[2]
    res = asyncio.run(process_reply(
        text=text_arg,
        channel="manual",
        provider_message_id=f"cli-{datetime.now(timezone.utc).timestamp()}",
        inn=inn_arg,
    ))
    print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
