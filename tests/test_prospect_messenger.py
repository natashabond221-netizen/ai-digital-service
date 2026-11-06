"""Отправка разбора в мессенджер — руками Михаила, одним нажатием.

Автоматически не шлём: WhatsApp банит за сообщения незнакомым, бот Telegram не пишет первым,
а массовая отправка — рассылка по ст. 18 ФЗ «О рекламе». Панель готовит текст с трекинг-ссылкой
и ссылку «открыть чат», Михаил отправляет с телефона и отмечает «отправил».
"""
from __future__ import annotations

import uuid
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.core.settings import settings
from backend.db.models import Base, Prospect, ProspectEvent, ProspectStatus
from backend.main import app
from tests.conftest import register_sqlite_json_merge

TEXT = "Здравствуйте! Попробовать самому: https://aidigitalservice.ru\nЕсли неактуально — скажите."
MESSENGER = {"text": TEXT, "channels": {"whatsapp": "+7 912 488-16-06", "telegram": "https://t.me/spzeus",
                                        "vk": "https://vk.ru/zevs_59"}}
LETTERS = {"variants": [{"approach": "А", "subject": "Т", "body": "Б"}], "recommended": "А", "messenger": MESSENGER}


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setattr(settings, "api_base_url", "https://api.x.ru")
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def _get_db():
        with f() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    with f() as s:
        p = Prospect(source="yandex", source_id="z", name="Зевс", status=ProspectStatus.CHOSEN, razbor={})
        s.add(p); s.commit(); pid = str(p.id)
    c = TestClient(app)
    assert c.put(f"/leads/prospects/{pid}/letters", json=LETTERS).status_code == 200
    yield {"c": c, "f": f, "pid": pid}
    app.dependency_overrides.clear()


def _item(env):
    return next(i for i in env["c"].get("/leads/prospects").json()["items"] if i["id"] == env["pid"])


def test_текст_для_мессенджера_с_трекинг_ссылкой_и_ссылки_на_чаты(env):
    m = _item(env)["letters"]["messenger"]
    with env["f"]() as s:
        token = s.get(Prospect, uuid.UUID(env["pid"])).track_token
    assert token and f"https://api.x.ru/t/c/{token}/0" in m["text_tracked"]
    assert "https://aidigitalservice.ru" not in m["text_tracked"] and m["links"] == ["https://aidigitalservice.ru"]
    wa = urlparse(m["open"]["whatsapp"])
    assert wa.netloc == "wa.me" and wa.path == "/79124881606"
    assert parse_qs(wa.query)["text"] == [m["text_tracked"]]
    # Telegram тоже вставляет текст: t.me/<username>?text= (core.telegram.org/api/links). ВК — не умеет.
    tg = urlparse(m["open"]["telegram"])
    assert tg.netloc == "t.me" and tg.path == "/spzeus" and parse_qs(tg.query)["text"] == [m["text_tracked"]]
    # ВК текст не вставляет, но vk.me открывает сразу диалог с сообществом, а не страницу группы.
    assert m["open"]["vk"] == "https://vk.me/zevs_59"


def test_ссылка_работает_ещё_до_отметки_отправки(env):
    r = env["c"].get(_item(env)["letters"]["messenger"]["text_tracked"].split()[3].replace("https://api.x.ru", ""),
                     follow_redirects=False, headers={"user-agent": "Mozilla/5.0"})
    assert r.status_code == 302 and r.headers["location"] == "https://aidigitalservice.ru"


def test_отметка_отправил_в_whatsapp(env):
    r = env["c"].post(f"/leads/prospects/{env['pid']}/messenger-sent", json={"channel": "whatsapp"})
    assert r.status_code == 200 and r.json()["status"] == "sent"
    sent = r.json()["letters"]["sent"]
    assert sent["channel"] == "whatsapp" and sent["body"] == r.json()["letters"]["messenger"]["text_tracked"]
    with env["f"]() as s:
        assert [(e.kind, e.detail) for e in s.scalars(select(ProspectEvent))] == [("sent", {"channel": "whatsapp"})]
    assert _item(env)["track"].startswith("Отправлено в WhatsApp ")
    # второй раз — уже отправлено
    assert env["c"].post(f"/leads/prospects/{env['pid']}/messenger-sent",
                         json={"channel": "telegram"}).status_code == 409


def test_неизвестный_канал_и_нет_текста(env):
    assert env["c"].post(f"/leads/prospects/{env['pid']}/messenger-sent",
                         json={"channel": "email"}).status_code == 422
    env["c"].put(f"/leads/prospects/{env['pid']}/letters", json={**LETTERS, "messenger": None})
    assert env["c"].post(f"/leads/prospects/{env['pid']}/messenger-sent",
                         json={"channel": "vk"}).status_code == 409


def test_письма_после_отправки_не_перезаписываются(env):
    """Повторный PUT /letters стёр бы запись об отправке и трекинг."""
    env["c"].post(f"/leads/prospects/{env['pid']}/messenger-sent", json={"channel": "telegram"})
    r = env["c"].put(f"/leads/prospects/{env['pid']}/letters", json=LETTERS)
    assert r.status_code == 409 and r.json()["detail"] == "already_sent"
    assert _item(env)["letters"]["sent"]["channel"] == "telegram"
