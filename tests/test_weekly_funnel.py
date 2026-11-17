"""Недельная воронка ассистента: понедельник 09:00 МСК, неделя к неделе (этап 4, блок В)."""
from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.settings import settings
from backend.db.models import AssistantJob, Base, Prospect, ProspectEvent, ProspectStatus
from backend.services import weekly_funnel as wf
from tests.conftest import register_sqlite_json_merge

MSK = timezone(timedelta(hours=3))
WEEK = date(2026, 11, 9)          # понедельник отчётной недели
PREV = WEEK - timedelta(days=7)


def _at(d: date, h: int = 12) -> datetime:
    return datetime(d.year, d.month, d.day, h, tzinfo=MSK).astimezone(timezone.utc)


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as s:
        yield s


def _p(db, at):
    p = Prospect(source="2gis", source_id=uuid.uuid4().hex, name="Рондо", status=ProspectStatus.SENT,
                 created_at=at, razbor={})
    db.add(p)
    db.flush()
    return p


def test_подсчёт_недели_и_прошлой(db):
    a, b = _p(db, _at(WEEK)), _p(db, _at(WEEK + timedelta(days=6), 23))   # вс 23:00 МСК — ещё неделя
    _p(db, _at(WEEK + timedelta(days=7), 1))                               # следующий пн — нет
    old = _p(db, _at(PREV))
    db.add_all([
        AssistantJob(kind="research", status="done", prospect_id=a.id, started_at=_at(WEEK), finished_at=_at(WEEK)),
        AssistantJob(kind="research", status="failed", prospect_id=b.id, started_at=_at(WEEK), finished_at=_at(WEEK)),
        AssistantJob(kind="letters", status="done", prospect_id=a.id, started_at=_at(WEEK), finished_at=_at(WEEK)),
        AssistantJob(kind="letters", status="running", prospect_id=b.id, started_at=_at(WEEK)),
        AssistantJob(kind="research", status="done", prospect_id=old.id, started_at=_at(PREV), finished_at=_at(PREV)),
        ProspectEvent(prospect_id=a.id, kind="sent", at=_at(WEEK)),
        ProspectEvent(prospect_id=a.id, kind="opened", at=_at(WEEK)),
        ProspectEvent(prospect_id=a.id, kind="opened", at=_at(WEEK, 13)),      # тот же — один раз
        ProspectEvent(prospect_id=old.id, kind="opened", at=_at(WEEK)),        # открыл старое письмо
        ProspectEvent(prospect_id=a.id, kind="replied", at=_at(WEEK)),
        ProspectEvent(prospect_id=old.id, kind="sent", at=_at(PREV)),
    ])
    db.commit()
    assert wf.count_week(db, WEEK) == {"found": 2, "researched": 1, "chosen": 2, "letters": 1,
                                       "sent": 1, "opened": 2, "replied": 1}
    assert wf.count_week(db, PREV) == {"found": 1, "researched": 1, "chosen": 0, "letters": 0,
                                       "sent": 1, "opened": 0, "replied": 0}
    text = wf.build_weekly_report(db, WEEK)
    assert "09.11–15.11" in text
    assert "Найдено: 2 (+1)" in text and "Отправлено: 1 (=)" in text and "Открыли ≈: 2 (+2)" in text


def test_до_понедельника_9_мск():
    # вторник 10:00 МСК → до пн 09:00 = 5 суток 23 часа
    tue = datetime(2026, 11, 17, 10, tzinfo=MSK)
    assert wf.seconds_until_monday(tue, hour=9) == (5 * 24 + 23) * 3600
    mon = datetime(2026, 11, 16, 9, tzinfo=MSK)              # ровно в 09:00 — следующая неделя
    assert wf.seconds_until_monday(mon, hour=9) == 7 * 24 * 3600
    assert wf.seconds_until_monday(datetime(2026, 11, 16, 8, tzinfo=MSK), hour=9) == 3600


def test_старт_бэкенда_с_включённым_отчётом_поднимает_и_недельный(monkeypatch):
    """Урок 16.11: стартовая функция за флагом — тест с флагом = true."""
    import backend.main as main
    import backend.services.morning_report as mr
    started = []

    async def fake_daily():
        started.append("day")

    async def fake_weekly():
        started.append("week")
    monkeypatch.setattr(settings, "assistant_report_enabled", True)
    monkeypatch.setattr(mr, "report_loop", fake_daily)
    monkeypatch.setattr(wf, "weekly_loop", fake_weekly)
    import backend.services.calls as calls

    async def fake_reminders():
        started.append("calls")
    monkeypatch.setattr(calls, "reminders_loop", fake_reminders)

    async def go():
        await main._start_morning_report()
        await main.app.state.report_task
        await main.app.state.weekly_task
        await main.app.state.call_reminders_task
    asyncio.run(go())
    assert started == ["day", "week", "calls"]
