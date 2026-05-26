"""Smoke-тест на run_once(dry_run=True).

Покрывает оркестрацию в run_once: SessionLocal → _select_candidates →
_classify_trigger → render_followup, без отправки и записи в БД.
Реальная отправка (safe_send_email) в dry-run режиме не вызывается.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.agents.re_engagement import runner
from backend.db.models import Base, Lead, LeadStage, OutreachAttempt


NOW = datetime(2026, 5, 25, 12, 0, tzinfo=timezone.utc)


def _hours_ago(n: int) -> datetime:
    return NOW - timedelta(hours=n)


@pytest.fixture()
def sqlite_session_factory(monkeypatch):
    """Подменяем runner.SessionLocal на in-memory SQLite factory."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, class_=Session)
    monkeypatch.setattr(runner, "SessionLocal", factory)
    return factory


def _seed_candidate(factory, inn: str) -> None:
    with factory() as s:
        s.add(Lead(
            inn=inn, name=f"Lead {inn}", stage=LeadStage.SENT,
            email=f"{inn}@example.ru", fio_director="Иванов Иван Иванович",
        ))
        s.add(OutreachAttempt(
            lead_inn=inn, tx_id=f"{inn}:v9.6:test",
            channel="email_unisender", template_version="v9.6",
            status="sent", is_reengagement=False,
            recipient_email=f"{inn}@example.ru", subject="Тема",
            sent_at=_hours_ago(60),
        ))
        s.commit()


def test_run_once_dry_run_with_no_candidates(sqlite_session_factory) -> None:
    """Пустая БД → dry_run отрабатывает корректно, ничего не отправляет."""
    result = runner.run_once(dry_run=True)
    assert result == {"enabled": True, "sent": 0, "skipped": 0}


def test_run_once_dry_run_with_one_candidate(sqlite_session_factory) -> None:
    """Лид в окне → dry_run считает его skipped (без реальной отправки)."""
    _seed_candidate(sqlite_session_factory, "1234567890")
    result = runner.run_once(dry_run=True)
    # В dry-run кандидат идёт в skipped (counter увеличивается, send не зовётся).
    assert result == {"enabled": True, "sent": 0, "skipped": 1}


def test_run_once_disabled_short_circuits(monkeypatch, sqlite_session_factory) -> None:
    """REENGAGEMENT_ENABLED=False + dry_run=False → ранний выход, не трогаем БД."""
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "reengagement_enabled", False)

    result = runner.run_once(dry_run=False)
    assert result == {"enabled": False, "sent": 0, "skipped": 0}


def test_run_once_dry_run_ignores_disabled_flag(monkeypatch, sqlite_session_factory) -> None:
    """dry_run=True должен работать даже при REENGAGEMENT_ENABLED=False."""
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "reengagement_enabled", False)
    _seed_candidate(sqlite_session_factory, "1234567891")

    result = runner.run_once(dry_run=True)
    assert result["enabled"] is True
    assert result["skipped"] == 1
