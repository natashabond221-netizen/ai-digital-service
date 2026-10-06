"""Суточные потолки вызовов LLM и внешних API: счёт по БД.

Квоты (`backend/core/quotas.py`) делят платные песни и клипы. Здесь —
предохранитель для «дешёвых» ручек, которые зовут LLM на каждый запрос:
текст песни, портрет по фото, распознавание голоса, помощник конкурсов,
старые вебхуки. Без потолка вошедший (или узнавший общий код) жжёт токены
циклом, а упёршийся в лимит провайдер роняет и платные ручки.

Окно — скользящие 24 часа. Числа с запасом для честного человека; каждое
переопределяется переменной окружения.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core import quotas
from backend.db.models import Subscriber, UsageEvent

# Потолок на ОДНОГО подписчика в сутки, по ручкам.
DAILY_LIMITS: dict[str, int] = {
    # Текст песни: перебор вариантов — нормальная работа, 30 хватит с лихвой.
    "lyrics": int(os.environ.get("STUDIO_DAILY_LYRICS", "30")),
    # Портрет по фото: по одному на героя, перезагрузки — 40.
    "portrait": int(os.environ.get("STUDIO_DAILY_PORTRAIT", "40")),
    # Голос: пожелание каждого гостя, до 20 гостей, плюс переписывания.
    "stt": int(os.environ.get("STUDIO_DAILY_STT", "60")),
    # Помощник конкурсов: живая переписка ведущего.
    "contest_ask": int(os.environ.get("STUDIO_DAILY_CONTEST_ASK", "100")),
}
# Бесплатная песня (06.10.2026): выбрать текст и разобрать фото хватает,
# перебирать незачем — у бесплатного одна песня. Без этого каждый новый
# бесплатный аккаунт приносил бы 30 вызовов LLM в сутки.
FREE_DAILY_LIMITS: dict[str, int] = {
    "lyrics": int(os.environ.get("FREE_DAILY_LYRICS", "5")),
    "portrait": 5,
    "stt": 10,
    "contest_ask": 0,
}
# Вход по общему коду (свои и демо): один счёт на ВСЕ ручки — код мог утечь.
SHARED_DAILY_LIMIT = int(os.environ.get("STUDIO_SHARED_DAILY_LLM", "200"))


def try_spend(db: Session, kind: str, *, limit: int,
              subscriber: Subscriber | None = None,
              any_kind: bool = False) -> bool:
    """Записывает вызов, если суточный потолок не исчерпан.

    Подписчик блокируется (`quotas.lock_subscriber`) на время подсчёта и
    записи: два параллельных запроса не проходят оба на последнем месте.
    Без подписчика (общий код, вебхук) блокировать нечего — потолок может
    превыситься на число одновременных запросов, для предохранителя это
    допустимо.

    Коммитит сессию: запись должна пережить сбой LLM дальше по ручке —
    упавший вызов тоже стоил денег.

    Args:
        db: сессия БД.
        kind: что вызывается.
        limit: потолок за сутки.
        subscriber: чей счёт; None — общий счёт строк без подписчика.
        any_kind: считать вместе все ручки Studio (`DAILY_LIMITS`, общий
            код), а не только `kind`.

    Returns:
        True — вызов записан, можно звать; False — потолок исчерпан.
    """
    since = quotas._db_bound(db, datetime.now(timezone.utc) - timedelta(days=1))
    q = select(func.count()).select_from(UsageEvent).where(
        UsageEvent.created_at >= since)
    if subscriber is not None:
        quotas.lock_subscriber(db, subscriber)
        q = q.where(UsageEvent.subscriber_id == subscriber.id)
    else:
        q = q.where(UsageEvent.subscriber_id.is_(None))
    if any_kind:
        # Только ручки Studio: строки вебхуков тоже без подписчика, но
        # к общему коду отношения не имеют.
        q = q.where(UsageEvent.kind.in_(tuple(DAILY_LIMITS)))
    else:
        q = q.where(UsageEvent.kind == kind)
    used = db.execute(q).scalar_one()
    if used >= limit:
        db.rollback()  # отпускает блокировку
        logger.warning("потолок: {} для {} исчерпан ({}/{})", kind,
                       subscriber.name if subscriber else "общего входа",
                       used, limit)
        return False
    db.add(UsageEvent(id=uuid.uuid4(), kind=kind,
                      subscriber_id=subscriber.id if subscriber else None))
    db.commit()
    return True
