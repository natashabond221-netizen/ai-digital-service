"""Звонки (этап 4, блок Г): утренний список «кому позвонить», скрипт по разбору, итог → карточка,
напоминание ровно один раз. Звонит только Михаил: голосовой обзвонщик запрещён законом.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.db.models import Base, Prospect, ProspectEvent, ProspectStatus
from backend.services import calls
from tests.conftest import register_sqlite_json_merge

MSK = timezone(timedelta(hours=3))
NOW = datetime(2026, 11, 17, 8, 0, tzinfo=MSK)
RAZBOR = {"hooks": [{"n": 1, "title": "Заявки ночью теряются", "benefit": "+5 заказов в месяц"},
                    {"n": 2, "title": "Сайт без цен", "benefit": "меньше лишних звонков"}],
          "approaches": [{"code": "А", "first_line": "Посмотрел ваши отзывы на картах"}], "recommended": "А"}


@pytest.fixture()
def f():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)


def _p(db, name, *, status=ProspectStatus.RESEARCHED, phone="+7 342 000-00-00", email=None, razbor=None,
       choice=None, updated=NOW):
    p = Prospect(source="2gis", source_id=uuid.uuid4().hex, name=name, status=status, phone=phone, email=email,
                 razbor=razbor or {}, choice=choice, updated_at=updated)
    db.add(p)
    db.flush()
    return p


def _ev(db, p, kind, at, detail=None):
    db.add(ProspectEvent(prospect_id=p.id, kind=kind, at=at, detail=detail))


def test_список_кому_позвонить(f):
    with f() as db:
        nomail = _p(db, "Без почты", updated=NOW - timedelta(days=1))
        _p(db, "Есть почта", email="a@b.ru")                                 # пишем письмом, не звоним
        _p(db, "Без телефона", phone=None)
        _p(db, "Очередь", status=ProspectStatus.QUEUED)                      # не разобран — рано
        silent = _p(db, "Открыл и молчит", status=ProspectStatus.SENT, email="x@y.ru", razbor=RAZBOR,
                    choice={"hooks": [2], "approach": "А"})
        _ev(db, silent, "sent", NOW - timedelta(days=4))
        _ev(db, silent, "opened", NOW - timedelta(days=3))
        fresh = _p(db, "Открыл вчера", status=ProspectStatus.SENT, email="z@y.ru")
        _ev(db, fresh, "sent", NOW - timedelta(days=1))
        _ev(db, fresh, "opened", NOW - timedelta(hours=20))
        answered = _p(db, "Ответил", status=ProspectStatus.SENT, email="r@y.ru")
        _ev(db, answered, "sent", NOW - timedelta(days=5))
        _ev(db, answered, "opened", NOW - timedelta(days=4))
        _ev(db, answered, "replied", NOW - timedelta(days=4))
        called = _p(db, "Звонили вчера")
        _ev(db, called, "call", NOW - timedelta(days=1), {"outcome": "не взяли"})
        db.commit()
        items = calls.pick_calls(db, NOW)
    assert [i["name"] for i in items] == ["Открыл и молчит", "Без почты"]   # тёплые первыми
    assert items[0]["reason"].startswith("открыл письмо") and items[1]["reason"] == "нет почты"
    assert items[0]["phone"] == "+7 342 000-00-00" and items[0]["id"] == str(silent.id)
    assert str(nomail.id) == items[1]["id"]


def test_скрипт_по_выбранной_зацепке():
    p = Prospect(name="Рондо", razbor=RAZBOR, choice={"hooks": [2], "approach": "А"})
    s = calls.script(p, warm=True)
    assert "Сайт без цен" in s and "меньше лишних звонков" in s and "Посмотрел ваши отзывы" in s
    assert "письмо" in s                                   # тёплому — напомнить про письмо
    assert "Заявки ночью" not in s                         # выбрана зацепка 2, не 1
    bare = calls.script(Prospect(name="Х", razbor={}), warm=False)
    assert bare and "письмо" not in bare                   # без разбора — общий вопрос, не падает


def test_итог_звонка_в_карточку_и_поиск_по_имени(f):
    with f() as db:
        p = _p(db, "Мебель-Люкс")
        _p(db, "Люкс Двери")
        db.commit()
        out = calls.log_call(db, "мебель люкс", "интересно, прислать КП", "2026-11-20T11:00", NOW)
        ev = db.scalars(select(ProspectEvent).where(ProspectEvent.kind == "call")).one()
    assert out["name"] == "Мебель-Люкс" and ev.prospect_id == p.id
    assert ev.detail["outcome"] == "интересно, прислать КП"
    assert datetime.fromisoformat(ev.detail["remind_at"]) == datetime(2026, 11, 20, 11, tzinfo=MSK)
    assert out["remind_text"] == "пт 20.11 11:00"


def test_итог_звонка_не_нашёл_или_несколько(f):
    with f() as db:
        _p(db, "Люкс Двери")
        _p(db, "Люкс Окна")
        db.commit()
        with pytest.raises(calls.CallError, match="не нашёл"):
            calls.log_call(db, "Рондо", "не взяли", None, NOW)
        with pytest.raises(calls.CallError, match="Люкс Двери.*Люкс Окна|Люкс Окна.*Люкс Двери"):
            calls.log_call(db, "люкс", "не взяли", None, NOW)


def test_время_напоминания_без_часа_и_в_прошлом(f):
    with f() as db:
        _p(db, "Рондо")
        db.commit()
        assert calls.log_call(db, "Рондо", "перезвонить", "2026-11-19", NOW)["remind_text"] == "чт 19.11 10:00"
        assert calls.log_call(db, "Рондо", "перезвонить", "2026-11-01T10:00", NOW)["remind_text"] is None
        assert calls.log_call(db, "Рондо", "перезвонить", "в четверг", NOW)["remind_text"] is None


def test_напоминание_уходит_один_раз(f, monkeypatch):
    with f() as db:
        p = _p(db, "Рондо")
        _ev(db, p, "call", NOW - timedelta(days=1),
            {"outcome": "перезвонить", "remind_at": (NOW - timedelta(minutes=5)).isoformat()})
        _ev(db, p, "call", NOW - timedelta(days=1),
            {"outcome": "позже", "remind_at": (NOW + timedelta(hours=1)).isoformat()})
        db.commit()
    sent = []

    async def fake_notify(text):
        sent.append(text)
        return True
    asyncio.run(calls.send_due_reminders(f, NOW, fake_notify))
    asyncio.run(calls.send_due_reminders(f, NOW + timedelta(minutes=10), fake_notify))
    assert len(sent) == 1 and "Рондо" in sent[0] and "+7 342" in sent[0] and "перезвонить" in sent[0]


def test_звонки_видны_в_карточке_панели(f):
    from fastapi.testclient import TestClient

    from backend.api.leads import get_db
    from backend.main import app

    def _get_db():
        with f() as s:
            yield s
    with f() as db:
        _p(db, "Рондо")
        db.commit()
        calls.log_call(db, "Рондо", "не взяли", None, NOW - timedelta(days=2))
        calls.log_call(db, "Рондо", "прислать КП", "2026-11-20T11:00", NOW)
    app.dependency_overrides[get_db] = _get_db
    try:
        item = TestClient(app).get("/leads/prospects").json()["items"][0]
    finally:
        app.dependency_overrides.clear()
    assert [c["outcome"] for c in item["calls"]] == ["прислать КП", "не взяли"]
    assert item["calls"][0]["remind_at"].startswith("2026-11-20T11:00")
