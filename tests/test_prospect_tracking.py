"""Трекинг письма по разбору: пиксель «открыто ≈», редирект «перешёл», строка статуса.

Telegram — только клик и ответ; открытие не шлём (почтовики сами грузят картинки).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.api.tracking as tr
import backend.services.prospect_telegram as pt
from backend.api.leads import get_db
from backend.core.settings import settings
from backend.db.models import Base, Prospect, ProspectEvent, ProspectStatus
from backend.main import app
from backend.services import prospect_tracking as svc
from tests.conftest import register_sqlite_json_merge

LINKS = ["https://demo.aidigitalservice.ru/portfolio/", "https://aidigitalservice.ru"]
BROWSER = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130.0"


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def _get_db():
        with f() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    alerts = []

    async def _alert(text):
        alerts.append(text); return True
    monkeypatch.setattr(tr, "send_telegram_alert", _alert)
    monkeypatch.setattr(pt, "send_telegram_alert", _alert)
    monkeypatch.setattr(pt, "SessionLocal", f)
    with f() as s:
        p = Prospect(source="2gis", source_id="1", name="Золотой мебельщик", email="mr.mebel@mail.ru",
                     status=ProspectStatus.SENT, razbor={}, track_token="tok123",
                     letters={"sent": {"at": "2026-11-05T05:23:00+00:00", "links": LINKS}})
        s.add(p); s.commit(); pid = p.id
    yield {"client": TestClient(app), "f": f, "pid": pid, "alerts": alerts}
    app.dependency_overrides.clear()


def _kinds(env):
    with env["f"]() as s:
        return [e.kind for e in s.scalars(select(ProspectEvent).order_by(ProspectEvent.id))]


# --- ссылки и пиксель в письме ---

def test_ссылки_письма_идут_через_редирект_и_есть_пиксель(monkeypatch):
    monkeypatch.setattr(settings, "api_base_url", "https://api.x.ru")
    html, links = svc.tracked_html("Смотрите https://demo.x.ru/a/, и https://x.ru.", "tok")
    assert links == ["https://demo.x.ru/a/", "https://x.ru"]
    assert '<a href="https://api.x.ru/t/c/tok/0">https://demo.x.ru/a/</a>,' in html
    assert '<a href="https://api.x.ru/t/c/tok/1">https://x.ru</a>.' in html
    assert '<img src="https://api.x.ru/t/o/tok.gif"' in html


def test_одинаковая_ссылка_один_номер(monkeypatch):
    monkeypatch.setattr(settings, "api_base_url", "https://api.x.ru")
    _, links = svc.tracked_html("https://x.ru и ещё раз https://x.ru", "tok")
    assert links == ["https://x.ru"]


# --- открытие ---

def test_пиксель_отдаёт_картинку_и_пишет_открытие_без_telegram(env):
    r = env["client"].get("/t/o/tok123.gif", headers={"user-agent": BROWSER})
    assert r.status_code == 200 and r.headers["content-type"] == "image/gif"
    assert r.headers["cache-control"].startswith("no-store")
    assert _kinds(env) == ["opened"]
    assert env["alerts"] == []


def test_пиксель_с_чужим_токеном_тоже_картинка(env):
    r = env["client"].get("/t/o/nope.gif")
    assert r.status_code == 200 and _kinds(env) == []


# --- клик ---

def test_клик_ведёт_на_ссылку_и_шлёт_telegram_один_раз(env):
    c = env["client"]
    r = c.get("/t/c/tok123/0", headers={"user-agent": BROWSER}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == LINKS[0]
    c.get("/t/c/tok123/0", headers={"user-agent": BROWSER}, follow_redirects=False)
    assert _kinds(env) == ["clicked", "clicked"]
    assert len(env["alerts"]) == 1
    assert "Золотой мебельщик" in env["alerts"][0] and LINKS[0] in env["alerts"][0]


def test_клик_бота_превью_не_считается(env):
    r = env["client"].get("/t/c/tok123/1", headers={"user-agent": "TelegramBot (like TwitterBot)"},
                          follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == LINKS[1]
    assert _kinds(env) == [] and env["alerts"] == []


@pytest.mark.parametrize("path", ["/t/c/nope/0", "/t/c/tok123/7"])
def test_чужой_токен_или_номер_404(env, path):
    assert env["client"].get(path, follow_redirects=False).status_code == 404


# --- ответ ---

def test_ответ_заказчика_пишет_событие(env):
    assert asyncio.run(pt.notify_prospect_reply("mr.mebel@mail.ru", "Звоните")) is True
    assert _kinds(env) == ["replied"]


# --- отказ доставки ---

def test_отказ_доставки_по_адресу_из_отчёта(env):
    raw = "Final-Recipient: rfc822; MR.MEBEL@mail.ru\nStatus: 5.1.1 user unknown"
    with env["f"]() as s:
        assert svc.mark_bounced(s, raw) == ["Золотой мебельщик"]
        assert svc.mark_bounced(s, "Final-Recipient: rfc822; other@mail.ru") == []
    assert _kinds(env) == ["bounced"]


# --- строка статуса ---

def _ev(kind, hh_mm):
    h, m = map(int, hh_mm.split(":"))
    return (kind, datetime(2026, 11, 5, h, m, tzinfo=timezone.utc))


def test_строка_статуса_по_первым_событиям_в_мск():
    line = svc.status_line([_ev("sent", "05:23"), _ev("opened", "06:00"), _ev("opened", "07:00"),
                            _ev("clicked", "06:10"), _ev("replied", "08:00")])
    assert line == ("Отправлено 05.11 08:23 → 👁 Открыто ≈ 05.11 09:00 → "
                    "🔗 Перешёл 05.11 09:10 → 💬 Ответил 05.11 11:00")


def test_строка_статуса_отказ():
    assert svc.status_line([_ev("sent", "05:23"), _ev("bounced", "05:30")]) == \
        "Отправлено 05.11 08:23 → ❌ Не доставлено 05.11 08:30"


def test_строки_нет_без_отправки():
    assert svc.status_line([]) is None


def test_список_разборов_несёт_строку_статуса(env):
    env["client"].get("/t/o/tok123.gif")
    with env["f"]() as s:
        svc.record(s, env["pid"], "sent")
    item = env["client"].get("/leads/prospects").json()["items"][0]
    assert item["track"].startswith("Отправлено ") and "👁 Открыто ≈" in item["track"]


# --- превью мессенджеров (06.11: «клики» каждые 2 минуты в ритме отправок Михаила) ---

def _set_sent(env, at):
    with env["f"]() as s:
        p = s.get(Prospect, env["pid"])
        p.letters = {**p.letters, "sent": {**p.letters["sent"], "at": at}}
        s.commit()


def test_клик_в_первые_минуты_после_отправки_это_превью(env):
    _set_sent(env, datetime.now(timezone.utc).isoformat())
    r = env["client"].get("/t/c/tok123/0", headers={"user-agent": BROWSER}, follow_redirects=False)
    assert r.status_code == 302
    assert _kinds(env) == ["preview"] and env["alerts"] == []


def test_клик_до_отметки_отправил_это_превью(env):
    with env["f"]() as s:
        p = s.get(Prospect, env["pid"])
        p.letters = {"messenger": {"links": LINKS}}; p.status = ProspectStatus.DRAFTED
        s.commit()
    r = env["client"].get("/t/c/tok123/0", headers={"user-agent": BROWSER}, follow_redirects=False)
    assert r.status_code == 302 and _kinds(env) == ["preview"] and env["alerts"] == []


def test_превью_вк_не_считается(env):
    env["client"].get("/t/c/tok123/0", headers={"user-agent": "vkShare; +http://vk.com/dev/Share"},
                      follow_redirects=False)
    assert _kinds(env) == [] and env["alerts"] == []
