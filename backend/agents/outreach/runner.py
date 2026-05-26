"""
Outreach-узел — Sprint 3.

Поток для одного лида:

    1. Прочитать лид → проверить, что stage НЕ в outreach_blocked_stages
       (152-ФЗ: UNSUBSCRIBED и LOST никогда не получают рассылку).
    2. Достать pitch (subject_edited > variants[0] > pitch_subject) — то, что
       реально готов отправить менеджер. Если пусто — отправлять нечего.
    3. Зарезолвить retry_after из последней записи outreach_log: если
       сейчас < retry_after — пропустить, оставить в PITCHED.
    4. Позвать channel.send(...) → SendResult.
    5. На SENT: append в outreach_log, обновить last_outreach_at,
       перевести stage=SENT.
       На RETRY: append в outreach_log с retry_after = now + backoff(attempt).
       Лид остаётся в PITCHED, чтобы попасть в следующий прогон.
       На PERMANENT_FAILURE: outreach_failed_permanently=True в enrichment,
       стадия не меняется.
    6. После 4 неуспешных попыток подряд — флаг outreach_failed_permanently
       и алерт через heartbeat (heartbeat сам подхватит из БД, тут только
       пишем флаг).

Принципы:
- Каналы общаются с узлом ТОЛЬКО через `OutreachChannel.send` (см. base.py).
- Бизнес-валидации (blocked-stage, пустой pitch) — тут, в узле. Канал не
  знает про воронку.
- JSONB-merge `||` для enrichment, чтобы не перезатереть pain_verdict
  и соседние ключи (см. project_sprint2_plan.md).
- Concurrency=1 по умолчанию: даже если канал параллелит, антибан-логика
  TenChat и других web-каналов хочет последовательной отправки.
"""
from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger
from sqlalchemy import func, select, update

from backend.channels import (
    ChannelRecipient,
    OutreachChannel,
    SendResult,
    SendStatus,
    get_channel,
)
from backend.core.settings import settings
from backend.db.models import EmailEvent, Lead, LeadStage
from backend.db.models import OutreachAttempt as OutreachAttemptRow
from backend.db.session import SessionLocal

# Бэкофф между попытками: 1h → 6h → 24h. После 4-й попытки — permanent_fail.
RETRY_BACKOFFS = (
    timedelta(hours=1),
    timedelta(hours=6),
    timedelta(hours=24),
)
MAX_ATTEMPTS = len(RETRY_BACKOFFS) + 1  # 4 = первая попытка + 3 ретрая
DEFAULT_CONCURRENCY = 1

# Health-check email-домена: пороги «грязной» статистики за 30 дней.
# Абсолютные числа, не доли — на наших объёмах (16 писем/6 дней) доля
# даёт ложные срабатывания: 1 случайный bounce = 6% > 2% порога.
DOMAIN_HEALTH_WINDOW_DAYS = 30
DOMAIN_HEALTH_MAX_BOUNCES = 3
DOMAIN_HEALTH_MAX_SPAM = 1

# Какие event_type'ы из email_events считаем bounce-сигналом.
# `unsubscribed` НЕ включаем — это не «грязно», а нормальное «не пишите».
EMAIL_BOUNCE_EVENT_TYPES = ("bounced", "hard_bounced", "soft_bounced")
EMAIL_SPAM_EVENT_TYPES = ("spam_complaint",)


@dataclass
class OutreachStats:
    processed: int = 0
    sent: int = 0
    retried: int = 0
    permanent_failed: int = 0
    blocked_by_stage: int = 0
    skipped_no_pitch: int = 0
    skipped_retry_pending: int = 0
    skipped_quota: int = 0  # суточная квота email-канала исчерпана
    errors: int = 0


@dataclass
class OutreachAttempt:
    """Одна запись в enrichment.outreach_log."""
    sent_at: str  # iso, всегда заполняется (даже при ошибке — это «момент попытки»)
    channel: str
    status: str  # SendStatus.value
    subject: str
    body: str
    provider_message_id: str | None = None
    error: str | None = None
    attempt_no: int = 1  # 1-based: 1 — первая попытка, 4 — четвёртая
    retry_after: str | None = None  # iso, set только при RETRY

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------- helpers


@dataclass
class DomainHealth:
    """Результат проверки «грязная ли статистика домена-отправителя».

    `ok=False` означает, что batch-отправку запускать нельзя — есть риск
    бана домена / попадания в спам-листы.
    """
    ok: bool
    reason: str | None
    sent: int
    bounces: int
    spam_complaints: int
    window_days: int


def check_domain_health() -> DomainHealth:
    """Страховка от бана: считает «грязную» статистику за 30 дней.

    Два источника, оба учитываются:

    1. `outreach_attempts` — наш собственный лог попыток отправки.
       status='sent' → успех; status='permanent_failure' → UniSender API
       сразу отказал (плохой адрес, отключённый домен и т.п.).

    2. `email_events` (Sprint 12) — события UniSender Go webhook'а,
       приходят постфактум.
         - 'bounced' / 'hard_bounced' / 'soft_bounced' → bounces
         - 'spam_complaint' → spam_complaints
         - 'unsubscribed' НЕ считаем (это не «грязно»).
       Пока webhook не подключён в проде, таблица будет пустой —
       источник просто вернёт нули. После подключения health-check
       начнёт видеть настоящий bounce/spam-сигнал без правки кода.

    Возможен двойной счёт (UniSender API отдал permanent_failure, а
    позже webhook прислал bounced для того же письма). На наших
    объёмах это пренебрежимо; абсолютные пороги (3/1) защищают от
    случайного срабатывания.

    Returns:
        DomainHealth — ok=True если можно слать, иначе reason поясняет почему.
    """
    window_start = datetime.now(timezone.utc) - timedelta(days=DOMAIN_HEALTH_WINDOW_DAYS)

    with SessionLocal() as session:
        # outreach_attempts: считаем sent и permanent_failure отдельно.
        attempt_rows = session.execute(
            select(
                OutreachAttemptRow.status,
                func.count(OutreachAttemptRow.id),
            ).where(
                OutreachAttemptRow.created_at >= window_start,
                OutreachAttemptRow.channel == "email_unisender",
            ).group_by(OutreachAttemptRow.status)
        ).all()

        # email_events: bounce/spam по event_type.
        event_rows = session.execute(
            select(
                EmailEvent.event_type,
                func.count(EmailEvent.event_id),
            ).where(
                EmailEvent.event_at >= window_start,
            ).group_by(EmailEvent.event_type)
        ).all()

    sent = 0
    bounces = 0
    for status, cnt in attempt_rows:
        if status == "sent":
            sent += int(cnt)
        elif status == "permanent_failure":
            bounces += int(cnt)

    spam_complaints = 0
    for event_type, cnt in event_rows:
        if event_type in EMAIL_BOUNCE_EVENT_TYPES:
            bounces += int(cnt)
        elif event_type in EMAIL_SPAM_EVENT_TYPES:
            spam_complaints += int(cnt)

    if bounces >= DOMAIN_HEALTH_MAX_BOUNCES:
        reason = (
            f"bounces={bounces} >= {DOMAIN_HEALTH_MAX_BOUNCES} "
            f"за {DOMAIN_HEALTH_WINDOW_DAYS}д"
        )
        logger.error("HEALTH CHECK FAILED: {}", reason)
        return DomainHealth(
            ok=False, reason=reason,
            sent=sent, bounces=bounces, spam_complaints=spam_complaints,
            window_days=DOMAIN_HEALTH_WINDOW_DAYS,
        )

    if spam_complaints >= DOMAIN_HEALTH_MAX_SPAM:
        reason = (
            f"spam_complaints={spam_complaints} >= {DOMAIN_HEALTH_MAX_SPAM} "
            f"за {DOMAIN_HEALTH_WINDOW_DAYS}д"
        )
        logger.error("HEALTH CHECK FAILED: {}", reason)
        return DomainHealth(
            ok=False, reason=reason,
            sent=sent, bounces=bounces, spam_complaints=spam_complaints,
            window_days=DOMAIN_HEALTH_WINDOW_DAYS,
        )

    return DomainHealth(
        ok=True, reason=None,
        sent=sent, bounces=bounces, spam_complaints=spam_complaints,
        window_days=DOMAIN_HEALTH_WINDOW_DAYS,
    )


def _sent_today_count() -> int:
    """Сколько успешных отправок было за сегодня (UTC).

    Считаем по `last_outreach_at`: он выставляется только при SENT (не на
    retry/permanent_fail), и обновляется при каждой повторной отправке —
    то есть это «дата последнего успеха». Если за день один лид получил
    письмо дважды (что редко), он посчитается одним — это допустимо,
    суточная квота — мягкий ограничитель, не финансовый.
    """
    now = datetime.now(timezone.utc)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    with SessionLocal() as session:
        count = session.execute(
            select(func.count(Lead.inn)).where(Lead.last_outreach_at >= day_start)
        ).scalar()
    return int(count or 0)


def _quota_remaining() -> int:
    """Сколько ещё писем можно отправить сегодня. 0 = квота выбрана."""
    return max(0, settings.daily_send_quota - _sent_today_count())


def _resolve_pitch(lead: Lead) -> tuple[str, str] | None:
    """Что именно отправляем.

    Приоритет:
      1. edited (человек правил руками) — `subject_edited`/`body_edited`.
      2. variants[0] (как UI показывает по умолчанию).
      3. flat pitch_subject/pitch_body (старые лиды до v4).

    None — если нечего отправлять (pain_verdict отсутствует или пустой).
    """
    enrichment = lead.enrichment or {}
    verdict = enrichment.get("pain_verdict") or {}

    edited_subject = (verdict.get("subject_edited") or "").strip()
    edited_body = (verdict.get("body_edited") or "").strip()
    if edited_subject and edited_body:
        return edited_subject, edited_body

    variants = verdict.get("variants") or []
    if variants:
        v = variants[0]
        subj = (v.get("subject") or "").strip()
        body = (v.get("body") or "").strip()
        if subj and body:
            return subj, body

    flat_subject = (verdict.get("pitch_subject") or "").strip()
    flat_body = (verdict.get("pitch_body") or "").strip()
    if flat_subject and flat_body:
        return flat_subject, flat_body

    return None


def _last_attempt(outreach_log: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    if not outreach_log:
        return None
    return outreach_log[-1]


def _next_attempt_no(outreach_log: list[dict[str, Any]] | None) -> int:
    """Сколько попыток уже было + 1.

    Считаем только попытки, которые НЕ закончились SENT — после успеха счётчик
    обнуляется (его нет в логе позже, потому что после SENT мы не пытаемся снова).
    Если последняя — SENT, новая попытка считается attempt_no=1 (повторная отправка
    разрешена, например если человек хочет дослать follow-up через UI).
    """
    if not outreach_log:
        return 1
    last = outreach_log[-1]
    if last.get("status") == SendStatus.SENT.value:
        return 1
    return int(last.get("attempt_no", 1)) + 1


def _retry_pending(outreach_log: list[dict[str, Any]] | None, now: datetime) -> bool:
    """True, если последняя попытка — RETRY и retry_after ещё не наступил."""
    last = _last_attempt(outreach_log)
    if not last or last.get("status") != SendStatus.RETRY.value:
        return False
    ra = last.get("retry_after")
    if not ra:
        return False
    try:
        ra_dt = datetime.fromisoformat(ra)
    except ValueError:
        return False
    if ra_dt.tzinfo is None:
        ra_dt = ra_dt.replace(tzinfo=timezone.utc)
    return now < ra_dt


def _build_recipient(lead: Lead) -> ChannelRecipient:
    enrichment = lead.enrichment or {}
    tenchat_data = enrichment.get("tenchat") or {}
    return ChannelRecipient(
        inn=lead.inn,
        name=lead.name,
        email=lead.email,
        phone=lead.phone,
        # tenchat-mock пока не возвращает handle, но контракт уже здесь
        tenchat_handle=tenchat_data.get("handle"),
        fio_director=lead.fio_director,
    )


def _persist_attempt(
    inn: str,
    attempt: OutreachAttempt,
    outreach_log: list[dict[str, Any]],
    set_stage_sent: bool,
    failed_permanently: bool,
) -> None:
    """Append в outreach_log + опц. stage=SENT + опц. last_outreach_at + флаг failure.

    Используем JSONB-merge `||` чтобы не затереть pain_verdict.
    Список outreach_log пересобираем целиком (дешевле, чем jsonb_set по индексу).
    """
    new_log = outreach_log + [attempt.to_dict()]
    payload: dict[str, Any] = {"outreach_log": new_log}
    if failed_permanently:
        payload["outreach_failed_permanently"] = True

    payload_json = json.dumps(payload, ensure_ascii=False)

    values: dict[str, Any] = {
        "enrichment": Lead.enrichment.op("||")(payload_json),
    }
    if set_stage_sent:
        values["stage"] = LeadStage.SENT
        values["last_outreach_at"] = datetime.fromisoformat(attempt.sent_at)

    with SessionLocal() as session:
        session.execute(update(Lead).where(Lead.inn == inn).values(**values))
        session.commit()


# ---------------------------------------------------------------- core


async def send_one(
    inn: str,
    channel_name: str | None = None,
    stats: OutreachStats | None = None,
) -> SendResult | None:
    """Отправить одно сообщение. Никогда не кидает наружу — все ошибки в SendResult.

    Args:
        inn: ИНН лида.
        channel_name: имя канала из реестра (см. backend.channels.registry).
            Если None — берётся `settings.outreach_channel`.
        stats: для агрегированной статистики при batch-прогоне.

    Returns:
        SendResult или None если лид/pitch не найден.
    """
    stats = stats or OutreachStats()
    stats.processed += 1
    name = channel_name or settings.outreach_channel
    channel: OutreachChannel = get_channel(name)

    with SessionLocal() as session:
        lead = session.get(Lead, inn)
        if lead is None:
            logger.warning("Outreach: лид {} не найден", inn)
            stats.errors += 1
            return None

        # 152-ФЗ: жёсткий блок отправки.
        if lead.stage.value in settings.outreach_blocked_stages:
            logger.info(
                "Outreach: лид {} в стадии {} — отправка запрещена (152-ФЗ)",
                inn, lead.stage.value,
            )
            stats.blocked_by_stage += 1
            return SendResult(
                status=SendStatus.PERMANENT_FAILURE,
                error=f"blocked_by_stage:{lead.stage.value}",
            )

        pitch = _resolve_pitch(lead)
        if pitch is None:
            logger.warning(
                "Outreach: у лида {} нет готового pitch — пропускаю",
                inn,
            )
            stats.skipped_no_pitch += 1
            return None
        subject, body = pitch

        outreach_log = list((lead.enrichment or {}).get("outreach_log") or [])
        recipient = _build_recipient(lead)

    # Снаружи сессии — проверка retry_after (читаем уже из локальной копии).
    now = datetime.now(timezone.utc)
    if _retry_pending(outreach_log, now):
        last = outreach_log[-1]
        logger.info(
            "Outreach: лид {} ждёт retry до {} — пропускаю",
            inn, last.get("retry_after"),
        )
        stats.skipped_retry_pending += 1
        return None

    # Прогрев: для email-канала проверяем суточную квоту.
    # `manual` и прочие тестовые каналы под квоту не попадают — иначе нельзя
    # будет прогонять unit-тесты и smoke-тесты в день, когда боевая квота
    # уже выбрана.
    if channel.name == "email":
        remaining = _quota_remaining()
        if remaining <= 0:
            logger.warning(
                "Outreach: суточная квота email-канала исчерпана ({} отправлено), "
                "лид {} пропущен", settings.daily_send_quota, inn,
            )
            stats.skipped_quota += 1
            return None

    attempt_no = _next_attempt_no(outreach_log)
    logger.info(
        "Outreach: отправка лида {} ({}), канал={}, попытка {}/{}",
        inn, recipient.name, channel.name, attempt_no, MAX_ATTEMPTS,
    )

    try:
        result = await channel.send(recipient, subject, body)
    except Exception as exc:  # noqa: BLE001 — все ошибки канала превращаем в RETRY
        logger.exception("Outreach: канал {} упал на {}", channel.name, inn)
        result = SendResult(status=SendStatus.RETRY, error=f"channel_exception:{exc}")

    sent_at_iso = datetime.now(timezone.utc).isoformat()
    attempt = OutreachAttempt(
        sent_at=sent_at_iso,
        channel=channel.name,
        status=result.status.value,
        subject=subject,
        body=body,
        provider_message_id=result.provider_message_id,
        error=result.error,
        attempt_no=attempt_no,
    )

    set_stage_sent = False
    failed_permanently = False

    if result.status is SendStatus.SENT:
        stats.sent += 1
        set_stage_sent = True
    elif result.status is SendStatus.RETRY:
        if attempt_no >= MAX_ATTEMPTS:
            # Лимит ретраев исчерпан — помечаем permanent.
            stats.permanent_failed += 1
            failed_permanently = True
            attempt.error = (
                f"max_attempts_exhausted ({attempt_no}/{MAX_ATTEMPTS}); "
                f"last_error={result.error}"
            )
        else:
            stats.retried += 1
            backoff = RETRY_BACKOFFS[attempt_no - 1]
            attempt.retry_after = (
                datetime.now(timezone.utc) + backoff
            ).isoformat()
    else:  # PERMANENT_FAILURE
        stats.permanent_failed += 1
        failed_permanently = True

    _persist_attempt(
        inn=inn,
        attempt=attempt,
        outreach_log=outreach_log,
        set_stage_sent=set_stage_sent,
        failed_permanently=failed_permanently,
    )
    return result


# ---------------------------------------------------------------- batch


async def run_pending(
    limit: int = 50,
    channel_name: str | None = None,
    concurrency: int = DEFAULT_CONCURRENCY,
) -> OutreachStats:
    """Прогнать все лиды в стадии PITCHED, готовые к отправке.

    «Готовые» = stage=PITCHED И (нет outreach_log ИЛИ retry_after уже наступил)
    И не выставлен outreach_failed_permanently. Селект делается простой —
    весь фильтр живёт в send_one, чтобы логика отбора и отправки была в одном
    месте и не дублировалась.
    """
    stats = OutreachStats()

    # Страховка от бана: если домен «грязный» — батч не запускаем.
    # Точка применения — только run_pending (batch + warmup), ручную
    # отправку через send_one из UI не блокируем: там человек принимает
    # риск осознанно.
    health = check_domain_health()
    if not health.ok:
        logger.error(
            "HEALTH CHECK FAILED: {} (sent={} bounces={} spam={} за {}д) — "
            "batch-отправка ЗАБЛОКИРОВАНА",
            health.reason, health.sent, health.bounces,
            health.spam_complaints, health.window_days,
        )
        return stats

    with SessionLocal() as session:
        rows = session.execute(
            select(Lead.inn).where(Lead.stage == LeadStage.PITCHED).limit(limit)
        ).scalars().all()

    if not rows:
        logger.info("Outreach: нет PITCHED-лидов для отправки")
        return stats

    sem = asyncio.Semaphore(concurrency)

    async def _bounded(inn: str) -> None:
        async with sem:
            try:
                await send_one(inn, channel_name=channel_name, stats=stats)
            except Exception:  # noqa: BLE001
                stats.errors += 1
                logger.exception("Outreach: неожиданная ошибка на {}", inn)

    await asyncio.gather(*(_bounded(inn) for inn in rows))

    logger.info(
        "Outreach завершён: processed={} sent={} retried={} permanent={} "
        "blocked={} no_pitch={} retry_pending={} quota={} errors={}",
        stats.processed, stats.sent, stats.retried, stats.permanent_failed,
        stats.blocked_by_stage, stats.skipped_no_pitch,
        stats.skipped_retry_pending, stats.skipped_quota, stats.errors,
    )
    return stats


# ---------------------------------------------------------------- CLI


if __name__ == "__main__":
    """Запуск:

      python -m backend.agents.outreach.runner             # все PITCHED → manual-канал
      python -m backend.agents.outreach.runner <ИНН>       # один лид
      python -m backend.agents.outreach.runner <ИНН> tenchat   # явный канал
    """
    args = sys.argv[1:]
    if args:
        inn = args[0]
        chan = args[1] if len(args) > 1 else None
        res = asyncio.run(send_one(inn, channel_name=chan))
        if res is None:
            sys.exit(1)
        print(json.dumps({
            "status": res.status.value,
            "provider_message_id": res.provider_message_id,
            "error": res.error,
        }, ensure_ascii=False, indent=2))
    else:
        asyncio.run(run_pending())
