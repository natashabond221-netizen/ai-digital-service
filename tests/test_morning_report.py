"""Утренний отчёт ассистента в Telegram (08:00 МСК)."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.db.models import AssistantJob, Base, Prospect, ProspectEvent, ProspectStatus
from backend.services.morning_report import build_morning_report, seconds_until
from tests.conftest import register_sqlite_json_merge

MSK = timezone(timedelta(hours=3))
DAY = date(2026, 11, 13)


def _at(h: int, m: int = 0, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, h, m, tzinfo=MSK).astimezone(timezone.utc)


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as s:
        yield s


def _p(db, status, created, name="Рондо", website="https://r.ru"):
    p = Prospect(source="2gis", source_id=uuid.uuid4().hex, name=name, status=status,
                 website=website, created_at=created, razbor={})
    db.add(p)
    db.commit()
    return p


def test_отчёт_за_вчера_по_воронке(db):
    a = _p(db, ProspectStatus.SENT, _at(10), "Экошкаф")
    b = _p(db, ProspectStatus.RESEARCHED, _at(11), "Рондо")
    _p(db, ProspectStatus.QUEUED, _at(12), "Очередь")
    _p(db, ProspectStatus.DRAFTED, _at(9, day=DAY - timedelta(days=1)), "Зевс")   # позавчера
    _p(db, ProspectStatus.QUEUED, _at(23, 30, day=DAY), "Без сайта", website=None)
    db.add_all([
        ProspectEvent(prospect_id=a.id, kind="sent", at=_at(13)),
        ProspectEvent(prospect_id=a.id, kind="opened", at=_at(14)),
        ProspectEvent(prospect_id=a.id, kind="opened", at=_at(15)),     # дважды — один заказчик
        ProspectEvent(prospect_id=a.id, kind="clicked", at=_at(16)),
        ProspectEvent(prospect_id=a.id, kind="replied", at=_at(1, day=DAY + timedelta(days=1))),  # сегодня
        AssistantJob(kind="research", prospect_id=b.id, status="done", started_at=_at(11),
                     finished_at=_at(11, 20), cost_usd=0.5),
        AssistantJob(kind="letters", prospect_id=a.id, status="done", started_at=_at(12),
                     finished_at=_at(12, 10), cost_usd=0.25),
        AssistantJob(kind="research", prospect_id=b.id, status="failed", started_at=_at(17),
                     finished_at=_at(17, 5), error="timeout"),
    ])
    db.commit()

    text = build_morning_report(db, DAY)

    assert "13.11" in text
    assert "Найдено: 4" in text  # Зевс — позавчера
    assert "Разобрано исполнителем: 1" in text and "Писем написано: 1" in text
    assert "Отправлено: 1" in text and "Открыли ≈: 1" in text and "Перешли: 1" in text
    assert "Ответили: 0" in text
    assert "Не справился исполнитель: 1" in text
    assert "Выбрать зацепки: 1" in text and "Отправить письмо: 1" in text
    assert "В очереди с сайтом: 1" in text
    assert "$0.75" in text


def test_пустой_день_тоже_отчёт(db):
    text = build_morning_report(db, DAY)
    assert "Найдено: 0" in text and "Отправлено: 0" in text


@pytest.mark.parametrize("now_msk, expected_h", [
    (datetime(2026, 11, 14, 7, 0, tzinfo=MSK), 1),
    (datetime(2026, 11, 14, 8, 0, tzinfo=MSK), 24),
    (datetime(2026, 11, 14, 9, 0, tzinfo=MSK), 23),
])
def test_ждать_до_восьми_по_москве(now_msk, expected_h):
    assert seconds_until(now_msk.astimezone(timezone.utc), hour=8) == expected_h * 3600


def test_отчёт_шлёт_только_один_процесс_из_четырёх(tmp_path):
    """У бэкенда 4 процесса uvicorn — без замка отчёт пришёл бы вчетверо."""
    from backend.core.single_process import acquire_single_lock
    lock = tmp_path / "report.lock"
    first = acquire_single_lock(lock)
    assert first is not None
    assert acquire_single_lock(lock) is None      # остальные процессы — без цикла
    first.close()                                 # процесс умер — замок свободен
    assert acquire_single_lock(lock) is not None


def test_дожим_в_отчёте(db):
    text = build_morning_report(db, DAY, followups=["Рондо", "Геоника"])
    assert "Дожим: пишу второе письмо — Рондо, Геоника" in text
    assert "Дожим" not in build_morning_report(db, DAY)
