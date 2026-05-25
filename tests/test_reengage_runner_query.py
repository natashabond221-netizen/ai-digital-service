"""SQL-фильтр кандидатов на дожим. SQLite-фикстура (семантика совпадает)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.agents.re_engagement.runner import _select_candidates
from backend.db.models import (
    Base, EmailEvent, Lead, LeadStage, OutreachAttempt
)


NOW = datetime(2026, 5, 25, 12, 0, tzinfo=timezone.utc)


def _hours_ago(n: int) -> datetime:
    return NOW - timedelta(hours=n)


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _seed_lead(
    db: Session, inn: str, stage: LeadStage, sent_hours_ago: int | None = None,
    enrichment: dict | None = None,
) -> None:
    db.add(Lead(
        inn=inn, name=f"Lead {inn}", stage=stage,
        email=f"{inn}@example.ru",
        enrichment=enrichment or {},
    ))
    if sent_hours_ago is not None:
        db.add(OutreachAttempt(
            lead_inn=inn,
            tx_id=f"{inn}:v9.6:test",
            channel="email_unisender",
            template_version="v9.6",
            status="sent",
            is_reengagement=False,
            recipient_email=f"{inn}@example.ru",
            subject="Тема",
            sent_at=_hours_ago(sent_hours_ago),
        ))
    db.commit()


def test_sent_50h_ago_is_candidate(db: Session) -> None:
    _seed_lead(db, "1000000001", LeadStage.SENT, sent_hours_ago=50)
    candidates = _select_candidates(db, now=NOW, limit=50)
    assert [l.inn for l in candidates] == ["1000000001"]


def test_sent_30h_ago_too_early(db: Session) -> None:
    _seed_lead(db, "1000000002", LeadStage.SENT, sent_hours_ago=30)
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_sent_80h_ago_too_late(db: Session) -> None:
    """Окно ≤ 72ч — что выпало, забыли (иначе спам через месяц)."""
    _seed_lead(db, "1000000003", LeadStage.SENT, sent_hours_ago=80)
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_already_reengaged_skipped(db: Session) -> None:
    _seed_lead(
        db, "1000000004", LeadStage.SENT, sent_hours_ago=60,
        enrichment={"reengagement_log": {"sent_at": "...", "version": "v1"}},
    )
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_replied_hot_skipped(db: Session) -> None:
    _seed_lead(db, "1000000005", LeadStage.REPLIED_HOT, sent_hours_ago=60)
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_meeting_requested_60h_is_candidate(db: Session) -> None:
    """Sprint 9 backlog риск 1 — клиент попросил встречу, потом замолчал."""
    _seed_lead(db, "1000000006", LeadStage.MEETING_REQUESTED, sent_hours_ago=60)
    candidates = _select_candidates(db, now=NOW, limit=50)
    assert [l.inn for l in candidates] == ["1000000006"]


def test_hard_bounced_skipped(db: Session) -> None:
    _seed_lead(db, "1000000007", LeadStage.SENT, sent_hours_ago=60)
    db.add(EmailEvent(
        event_id="evt_bounce",
        inn="1000000007",
        event_type="hard_bounced",
        event_at=_hours_ago(55),
    ))
    db.commit()
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_spam_complaint_skipped(db: Session) -> None:
    _seed_lead(db, "1000000008", LeadStage.SENT, sent_hours_ago=60)
    db.add(EmailEvent(
        event_id="evt_spam",
        inn="1000000008",
        event_type="spam_complaint",
        event_at=_hours_ago(55),
    ))
    db.commit()
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_unsubscribed_skipped(db: Session) -> None:
    _seed_lead(db, "1000000009", LeadStage.SENT, sent_hours_ago=60)
    db.add(EmailEvent(
        event_id="evt_unsub",
        inn="1000000009",
        event_type="unsubscribed",
        event_at=_hours_ago(55),
    ))
    db.commit()
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_no_email_skipped(db: Session) -> None:
    db.add(Lead(
        inn="1000000010", name="No email", stage=LeadStage.SENT,
        email=None, enrichment={},
    ))
    db.add(OutreachAttempt(
        lead_inn="1000000010", tx_id="1000000010:v9.6:x",
        channel="email_unisender", template_version="v9.6", status="sent",
        is_reengagement=False, sent_at=_hours_ago(60),
    ))
    db.commit()
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_limit_caps_results(db: Session) -> None:
    for i in range(5):
        _seed_lead(db, f"100000020{i}", LeadStage.SENT, sent_hours_ago=50 + i)
    candidates = _select_candidates(db, now=NOW, limit=3)
    assert len(candidates) == 3


def test_order_by_oldest_first(db: Session) -> None:
    """ORDER BY sent_at ASC — старые в окне идут первыми (FIFO)."""
    _seed_lead(db, "1000000031", LeadStage.SENT, sent_hours_ago=50)
    _seed_lead(db, "1000000032", LeadStage.SENT, sent_hours_ago=70)
    _seed_lead(db, "1000000033", LeadStage.SENT, sent_hours_ago=60)
    candidates = _select_candidates(db, now=NOW, limit=10)
    assert [l.inn for l in candidates] == ["1000000032", "1000000033", "1000000031"]


def test_boundary_exactly_48h_is_candidate(db: Session) -> None:
    """sent_at == now-48h — попадает в окно (BETWEEN-inclusive верхний край)."""
    _seed_lead(db, "1000000048", LeadStage.SENT, sent_hours_ago=48)
    candidates = _select_candidates(db, now=NOW, limit=50)
    assert [l.inn for l in candidates] == ["1000000048"]


def test_boundary_exactly_72h_is_candidate(db: Session) -> None:
    """sent_at == now-72h — попадает в окно (BETWEEN-inclusive нижний край)."""
    _seed_lead(db, "1000000072", LeadStage.SENT, sent_hours_ago=72)
    candidates = _select_candidates(db, now=NOW, limit=50)
    assert [l.inn for l in candidates] == ["1000000072"]
