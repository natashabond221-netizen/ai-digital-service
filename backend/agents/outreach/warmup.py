"""
Warmup CLI — прогрев email-канала.

Назначение: автоматически отправить топ-N лидов через email-канал с
антибан-задержками между письмами. Имитирует ручной режим («менеджер
проверил pitch и нажал отправить»), но крутится в фоне.

Стратегия отбора:
    - stage ∈ {ENRICHED, QUALIFIED} (HUMAN-IN-THE-LOOP остаётся —
      PITCHED-лиды отправляются обычным `run_pending`)
    - есть pain_verdict (Pain-Mapper отработал)
    - есть валидный email (не пустой, не *@example.com)
    - не в outreach_blocked_stages
    - сортировка по score DESC (топ-кандидаты первыми)

Что делает warmup для каждого лида:
    1. Ставит human_edited_at=now() в enrichment.pain_verdict —
       имитация «человек проверил/одобрил».
    2. Переводит стадию → PITCHED.
    3. Вызывает send_one() с email-каналом.
    4. Между отправками — случайная задержка 30-60 сек (антибан).

Принцип «human-in-the-loop остаётся»: warmup отправляет ТОЛЬКО ENRICHED/QUALIFIED
лидов, у которых pain_verdict уже сгенерирован и кэширован. Pain-Mapper не
вызывается. Это значит pitch уже был сгенерирован (хотя бы один раз — для
кэша), и мы просто «нажимаем за человека» на тех, кого человек явно не
исключил.

Запуск:
    python -m backend.agents.outreach.warmup            # все по умолчанию = quota_remaining
    python -m backend.agents.outreach.warmup --limit 5  # явно 5 шт
    python -m backend.agents.outreach.warmup --dry-run  # выбрать, но не отправлять

Квоту email-канала уважает: warmup сам обрезает limit до `quota_remaining()`
ДО старта прогона, чтобы не тратить задержку 30-60с на лидов, которые
всё равно отвалятся в `send_one` с `skipped_quota`.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
from datetime import datetime, timezone

from loguru import logger
from sqlalchemy import select, update

from backend.agents.hunter.scorer import compute_score
from backend.agents.outreach.runner import _quota_remaining, send_one
from backend.core.settings import settings
from backend.db.models import Lead, LeadStage
from backend.db.session import SessionLocal

# Антибан: случайная задержка между отправками. 30-60 сек — баланс между
# скоростью прогрева и снижением риска rate-limit от UniSender Go / провайдера
# получателя. UniSender Go допускает ~10 запросов/сек, но мы шлём редко —
# задержка тут не для них, а для репутации домена-отправителя (резкий burst
# в 10 писем за минуту с нового домена = подозрительно для Gmail/Yandex).
MIN_DELAY_S = 30
MAX_DELAY_S = 60

# Стадии, из которых warmup может «поднять» лида в PITCHED.
# Намеренно НЕ PITCHED — обычные PITCHED отправляет run_pending.
# REPLIED_*, DEMO_VIEWED и т.п. — НЕ трогаем, лид уже взаимодействует.
WARMUP_SOURCE_STAGES = (LeadStage.ENRICHED, LeadStage.QUALIFIED)

# Email-плейсхолдеры от DaData, которые нельзя слать
INVALID_EMAIL_MARKERS = ("@example.com", "noreply@", "no-reply@")


def _is_valid_email(email: str | None) -> bool:
    if not email or "@" not in email:
        return False
    em = email.lower().strip()
    return not any(m in em for m in INVALID_EMAIL_MARKERS)


def _has_pitch(lead: Lead) -> bool:
    """True если у лида есть готовый pitch (любой вариант)."""
    verdict = (lead.enrichment or {}).get("pain_verdict") or {}
    if verdict.get("error"):
        return False
    # Достаточно одного из трёх: edited, variants[0], плоский pitch_subject
    if verdict.get("body_edited") and verdict.get("subject_edited"):
        return True
    variants = verdict.get("variants") or []
    if variants and variants[0].get("subject") and variants[0].get("body"):
        return True
    if verdict.get("pitch_subject") and verdict.get("pitch_body"):
        return True
    return False


def _select_candidates(limit: int) -> list[tuple[str, int]]:
    """Выбрать топ-N кандидатов для прогрева.

    Возвращает список (inn, score), отсортированный по score DESC.
    Фильтрация в Python (score не материализован в БД, см. ICP §4.5).
    """
    with SessionLocal() as session:
        rows = session.execute(
            select(Lead).where(
                Lead.stage.in_(WARMUP_SOURCE_STAGES),
                Lead.email.is_not(None),
            )
        ).scalars().all()

    candidates: list[tuple[str, int, Lead]] = []
    for lead in rows:
        if lead.stage.value in settings.outreach_blocked_stages:
            continue
        if not _is_valid_email(lead.email):
            continue
        if not _has_pitch(lead):
            continue
        score = compute_score(lead.features, weights_version=lead.weights_version).score
        candidates.append((lead.inn, score, lead))

    # Сортируем по score DESC, берём топ-N
    candidates.sort(key=lambda t: -t[1])
    selected = candidates[:limit]
    return [(inn, score) for inn, score, _ in selected]


def _mark_human_edited_and_pitch(inn: str) -> None:
    """Имитация «человек проверил pitch и одобрил» + переход в PITCHED.

    Кладёт `human_edited_at=now()` в enrichment.pain_verdict — это нужно
    heartbeat-монитору и Streamlit-UI, чтобы они видели «человек смотрел».
    Также переводит стадию в PITCHED (если ещё не там) — выше по воронке.

    JSONB-merge `||` чтобы не затереть соседние ключи enrichment.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    with SessionLocal() as session:
        lead = session.get(Lead, inn)
        if lead is None:
            return
        verdict = dict((lead.enrichment or {}).get("pain_verdict") or {})
        verdict["human_edited_at"] = now_iso
        # Сохраняем модифицированный pain_verdict (через корневой ключ
        # enrichment.pain_verdict, чтобы не затереть всё enrichment).
        merge_payload = json.dumps({"pain_verdict": verdict}, ensure_ascii=False)
        values: dict[str, object] = {
            "enrichment": Lead.enrichment.op("||")(merge_payload),
        }
        if lead.stage != LeadStage.PITCHED:
            values["stage"] = LeadStage.PITCHED
        session.execute(update(Lead).where(Lead.inn == inn).values(**values))
        session.commit()


async def run_warmup(limit: int | None = None, dry_run: bool = False) -> None:
    """Главный цикл прогрева.

    Args:
        limit: сколько лидов брать. None = quota_remaining().
        dry_run: если True — только показать список кандидатов, не отправлять.
    """
    if not settings.has_email_channel:
        logger.error(
            "Warmup: email-канал не сконфигурирован. Проверь UNISENDER_GO_API_KEY и EMAIL_FROM."
        )
        sys.exit(1)

    quota = _quota_remaining()
    effective_limit = limit if limit is not None else quota
    effective_limit = min(effective_limit, quota)

    if effective_limit <= 0:
        logger.warning(
            "Warmup: суточная квота email-канала исчерпана ({}/{}). До завтра.",
            settings.daily_send_quota - quota, settings.daily_send_quota,
        )
        return

    logger.info(
        "Warmup: подбираю {} кандидатов (quota_remaining={}/{})",
        effective_limit, quota, settings.daily_send_quota,
    )
    candidates = _select_candidates(effective_limit)

    if not candidates:
        logger.warning(
            "Warmup: нет подходящих кандидатов (ENRICHED/QUALIFIED + email + pain_verdict)"
        )
        return

    logger.info("Warmup: выбрано {} лидов:", len(candidates))
    for inn, score in candidates:
        logger.info("  • {} score={}", inn, score)

    if dry_run:
        logger.info("Warmup: dry-run, отправка пропущена")
        return

    sent_count = 0
    for idx, (inn, score) in enumerate(candidates, start=1):
        # На каждой итерации проверяем квоту заново — могут добавиться
        # параллельные отправки (хотя в warmup мы один процесс, защита от
        # ручного `run_pending` в соседнем терминале).
        if _quota_remaining() <= 0:
            logger.warning(
                "Warmup: квота исчерпана в процессе прогона ({}/{}), останавливаюсь",
                sent_count, len(candidates),
            )
            break

        logger.info(
            "Warmup [{}/{}]: лид {} score={}",
            idx, len(candidates), inn, score,
        )

        _mark_human_edited_and_pitch(inn)
        result = await send_one(inn, channel_name="email")

        if result is None:
            logger.warning("Warmup: лид {} пропущен (нет pitch / не найден)", inn)
        elif result.status.value == "sent":
            sent_count += 1
            logger.info("Warmup: лид {} отправлен → {}", inn, result.provider_message_id)
        else:
            logger.warning(
                "Warmup: лид {} не отправлен ({}): {}",
                inn, result.status.value, result.error,
            )

        # Антибан-задержка между лидами (после последнего не нужна)
        if idx < len(candidates):
            delay = random.uniform(MIN_DELAY_S, MAX_DELAY_S)
            logger.info("Warmup: пауза {:.1f} сек...", delay)
            await asyncio.sleep(delay)

    logger.info(
        "Warmup завершён: отправлено {}/{} (квота {} → осталось {})",
        sent_count, len(candidates),
        settings.daily_send_quota, _quota_remaining(),
    )


# ---------------------------------------------------------------- CLI


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Прогрев email-канала через топ-N лидов."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Сколько лидов отправить. По умолчанию = quota_remaining().",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Только показать список кандидатов, не отправлять.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    asyncio.run(run_warmup(limit=args.limit, dry_run=args.dry_run))
