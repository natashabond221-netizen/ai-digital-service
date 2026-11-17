"""Вкладка «✉️ Письма» (18.11): все письма заказчикам за период — куда ушло, статус, счётчики.

Постмастер Mail.ru показал: доставлено 100%, прочитано 0 из 38 — Михаил хочет видеть по каждому
письму адрес (общий ящик или личный) и открытие, а за период — сколько отправлено.
"""
from __future__ import annotations

import ast
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from streamlit.testing.v1 import AppTest

from backend.db.models import Base, Prospect, ProspectEvent, ProspectStatus
from backend.services import prospect_tracking as pt
from tests.conftest import register_sqlite_json_merge

MSK = timezone(timedelta(hours=3))
NOW = datetime(2026, 11, 18, 12, 0, tzinfo=MSK)


@pytest.fixture()
def f():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False)


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def _p(db, name, letters, events=()):
    p = Prospect(source="2gis", source_id=uuid.uuid4().hex, name=name, status=ProspectStatus.SENT, razbor={},
                 letters=letters, email=(letters.get("sent") or {}).get("to"))
    db.add(p)
    db.flush()
    for kind, at in events:
        db.add(ProspectEvent(prospect_id=p.id, kind=kind, at=at))
    return p


def _fill(db):
    d1 = NOW - timedelta(days=2)
    _p(db, "Рондо", {"sent": {"at": _iso(d1), "to": "info@rondo.ru", "subject": "Рондо: заявки ночью"},
                     "followup": {"sent": {"at": _iso(NOW - timedelta(hours=2)), "subject": "Re: Рондо"}}},
       [("opened", d1 + timedelta(hours=1)), ("opened", NOW - timedelta(hours=1))])
    _p(db, "Люкс", {"sent": {"at": _iso(NOW - timedelta(hours=3)), "to": "ivan@lux.ru", "subject": "Люкс"}},
       [("opened", NOW - timedelta(hours=2)), ("replied", NOW - timedelta(hours=1))])
    _p(db, "Битый", {"sent": {"at": _iso(NOW - timedelta(hours=4)), "to": "office2@bad.ru", "subject": "Х"}},
       [("bounced", NOW - timedelta(hours=4))])
    _p(db, "Старое", {"sent": {"at": _iso(NOW - timedelta(days=20)), "to": "a@old.ru", "subject": "Х"}})
    _p(db, "Мессенджер", {"sent": {"at": _iso(NOW - timedelta(hours=1)), "channel": "whatsapp"}})
    db.commit()


def test_письма_за_период_статусы_и_счётчики(f):
    with f() as db:
        _fill(db)
        out = pt.letters_report(db, NOW - timedelta(days=7), NOW + timedelta(hours=1))
    rows = {(r["company"], r["kind"]): r for r in out["rows"]}
    assert set(rows) == {("Рондо", "первое"), ("Рондо", "дожим"), ("Люкс", "первое"), ("Битый", "первое")}
    assert rows[("Рондо", "первое")]["status"] == "opened" and rows[("Рондо", "первое")]["shared"]
    assert rows[("Рондо", "дожим")]["to"] == "info@rondo.ru"          # дожим — на адрес первого письма
    assert rows[("Рондо", "дожим")]["status"] == "opened"              # открыт после дожима — дожиму
    assert rows[("Люкс", "первое")]["status"] == "replied" and not rows[("Люкс", "первое")]["shared"]
    assert rows[("Битый", "первое")]["status"] == "bounced" and rows[("Битый", "первое")]["shared"]   # office2@
    assert out["rows"][0]["company"] == "Рондо" and out["rows"][0]["kind"] == "дожим"     # новые сверху
    assert out["totals"] == {"sent": 4, "first": 3, "followup": 1, "bounced": 1, "shared": 3, "messenger": 1,
                             "opened": 3, "clicked": 0, "replied": 1}


def test_ручка_api_по_датам_мск(f):
    from fastapi.testclient import TestClient

    from backend.api.leads import get_db
    from backend.main import app

    def _get_db():
        with f() as s:
            yield s
    with f() as db:
        _fill(db)
    app.dependency_overrides[get_db] = _get_db
    try:
        c = TestClient(app)
        today = c.get("/leads/prospects/letters", params={"date_from": "2026-11-18", "date_to": "2026-11-18"}).json()
        week = c.get("/leads/prospects/letters", params={"date_from": "2026-11-12", "date_to": "2026-11-18"}).json()
    finally:
        app.dependency_overrides.clear()
    assert today["totals"]["sent"] == 3 and week["totals"]["sent"] == 4


SRC = Path(__file__).resolve().parents[1] / "frontend" / "streamlit_app.py"


def test_экран_вкладки_письма():
    text = SRC.read_text(encoding="utf-8")
    tree = ast.parse(text)
    funcs = {n.name: ast.get_source_segment(text, n) for n in tree.body
             if isinstance(n, ast.FunctionDef) and n.name in ("render_letters", "_msk")}
    status = next(ast.get_source_segment(text, n) for n in tree.body
                  if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "LETTER_STATUS")
    data = {"totals": {"sent": 2, "first": 1, "followup": 1, "bounced": 0, "shared": 1, "messenger": 0,
                       "opened": 1, "clicked": 0, "replied": 0},
            "rows": [{"at": "2026-11-18T07:00:00+00:00", "company": "Рондо", "to": "info@rondo.ru", "shared": True,
                      "kind": "дожим", "subject": "Re", "status": "opened", "opened_at": "2026-11-18T08:00:00+00:00"},
                     {"at": "2026-11-17T07:00:00+00:00", "company": "Люкс", "to": "ivan@lux.ru", "shared": False,
                      "kind": "первое", "subject": "Люкс", "status": "sent", "opened_at": None}]}
    script = f'''
import httpx, pandas as pd, streamlit as st
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
CALLS = st.session_state.setdefault("calls", [])
def _api_get(path, params=None):
    CALLS.append((path, params))
    return {data!r}
{status}
{funcs["_msk"]}
{funcs["render_letters"]}
render_letters()
'''
    at = AppTest.from_string(script).run()
    assert not at.exception
    assert [m.value for m in at.metric] == ["2", "0 · 0%", "1 · 50%", "0 · 0%", "0 · 0%", "1 · 50%"]
    assert "Первых писем 1, дожимов 1" in " ".join(c.value for c in at.caption)
    table = at.dataframe[0].value
    assert list(table["Куда"]) == ["info@rondo.ru · общий ящик", "ivan@lux.ru"]
    assert list(table["Статус"]) == ["👁 Открыто ≈", "📤 Отправлено"]
    path, params = at.session_state["calls"][-1]
    assert path == "/leads/prospects/letters" and params["date_from"] < params["date_to"]   # «7 дней» по умолчанию
    at.multiselect[0].select("👁 Открыто ≈").run()
    assert list(at.dataframe[0].value["Компания"]) == ["Рондо"]
