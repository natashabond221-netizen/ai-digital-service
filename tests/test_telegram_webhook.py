"""Вебхук Telegram: deep link `/start <job_id>` → чат заказчика и ссылка.

Прод 03.09.2026: клип собрался, 791 кр. списан, а ссылка ушла в служебный
чат админа — заказчик не получил ничего. Адресовать по @username Telegram
не позволяет: нужен chat_id, и отдать его может только сам человек, нажав
deep link. Тесты держат обе границы: секрет вебхука и запоминание чата.
"""
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import Base, ClipJob
from backend.main import app

SECRET = "hook-secret"


@pytest.fixture()
def client(monkeypatch):
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "telegram_webhook_secret", SECRET)
    monkeypatch.setattr(settings, "api_base_url", "https://api.example.com")
    monkeypatch.setattr(settings, "telegram_channel_url", None)
    monkeypatch.setattr(settings, "audit_hmac_secret", "test-secret")
    from backend.db import session as sm
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_)
    # backend.api.telegram импортирует SessionLocal по имени модуля, но
    # clip_pipeline берёт его внутри функции — подменяем в обоих местах.
    from backend.api import telegram as tg_api
    monkeypatch.setattr(tg_api, "SessionLocal", Session_)
    return TestClient(app)


def _job(status: str = "done") -> str:
    from backend.db import session as sm
    s = sm.SessionLocal()
    j = ClipJob(status=status, stage="delivery", clip_path="/m/c.mp4",
                draft_id=uuid.uuid4())
    s.add(j)
    s.commit()
    return str(j.id)


def _hook(client, text: str, chat_id: int = 555, secret: str | None = SECRET):
    headers = {"X-Telegram-Bot-Api-Secret-Token": secret} if secret else {}
    return client.post("/telegram/webhook", headers=headers, json={
        "message": {"chat": {"id": chat_id}, "text": text}})


def test_deeplink_remembers_chat_and_sends_link(client):
    """`/start <job_id>` запоминает чат и отдаёт подписанную ссылку."""
    jid = _job()
    sent = {}

    async def fake_send(chat_id, text, **kw):
        sent.update(chat_id=chat_id, text=text)
        return True

    with patch("backend.api.telegram.send_telegram_message", new=fake_send):
        r = _hook(client, f"/start {jid}")

    assert r.status_code == 200
    assert sent["chat_id"] == 555
    assert "sig=" in sent["text"], "ссылка должна быть подписанной"

    from backend.db import session as sm
    job = sm.SessionLocal().get(ClipJob, uuid.UUID(jid))
    assert job.tg_chat_id == "555", "чат не запомнен — доставка не сработает"


def test_deeplink_on_unfinished_job_still_remembers_chat(client):
    """Клип ещё собирается — чат всё равно запоминаем.

    Иначе досборка закончится, а писать будет некуда: человек нажал кнопку
    один раз, повторно его никто не попросит.
    """
    jid = _job(status="running")
    with patch("backend.api.telegram.send_telegram_message",
               new=AsyncMock(return_value=True)):
        _hook(client, f"/start {jid}")

    from backend.db import session as sm
    assert sm.SessionLocal().get(ClipJob, uuid.UUID(jid)).tg_chat_id == "555"


def test_unfinished_job_does_not_leak_link(client):
    """Пока клип не готов — ссылку не выдаём, её ещё не по чему подписывать."""
    jid = _job(status="running")
    sent = {}

    async def fake_send(chat_id, text, **kw):
        sent["text"] = text
        return True

    with patch("backend.api.telegram.send_telegram_message", new=fake_send):
        _hook(client, f"/start {jid}")
    assert "sig=" not in sent["text"]


def test_wrong_secret_rejected(client):
    """Чужой запрос — 403: иначе по known job_id выманят чужую ссылку."""
    jid = _job()
    # Секрет latin-1: HTTP-заголовки не несут кириллицу.
    assert _hook(client, f"/start {jid}", secret="forged").status_code == 403


def test_missing_secret_rejected(client):
    """Заголовка нет — тоже 403, а не «ну ладно»."""
    assert _hook(client, "/start x", secret=None).status_code == 403


def test_unknown_job_answers_without_crash(client):
    """Неизвестный job_id — вежливый ответ, а не 500."""
    sent = {}

    async def fake_send(chat_id, text, **kw):
        sent["text"] = text
        return True

    with patch("backend.api.telegram.send_telegram_message", new=fake_send):
        r = _hook(client, f"/start {uuid.uuid4()}")
    assert r.status_code == 200
    assert "Мои клипы" in sent["text"]


def test_garbage_payload_does_not_crash(client):
    """Мусор вместо UUID не роняет вебхук."""
    with patch("backend.api.telegram.send_telegram_message",
               new=AsyncMock(return_value=True)):
        assert _hook(client, "/start не-uuid").status_code == 200


def test_plain_start_greets(client):
    """`/start` без параметра — приветствие, а не молчание."""
    sent = {}

    async def fake_send(chat_id, text, **kw):
        sent["text"] = text
        return True

    with patch("backend.api.telegram.send_telegram_message", new=fake_send):
        _hook(client, "/start")
    assert "клип" in sent["text"].lower()


def test_channel_button_added_when_configured(client, monkeypatch):
    """Кнопка канала появляется, если он задан — сбор подписчиков.

    Предлагаем ПОСЛЕ выдачи клипа, а не до: требовать подписку в момент,
    когда человек ждёт оплаченный подарок, — верный способ испортить
    впечатление.
    """
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "telegram_channel_url", "https://t.me/ai_ds")
    jid = _job()
    sent = {}

    async def fake_send(chat_id, text, **kw):
        sent["buttons"] = kw.get("buttons")
        return True

    with patch("backend.api.telegram.send_telegram_message", new=fake_send):
        _hook(client, f"/start {jid}")
    assert sent["buttons"][0][0]["url"] == "https://t.me/ai_ds"


def test_non_start_message_ignored(client):
    """Обычное сообщение боту не обрабатываем — команд у нас одна."""
    with patch("backend.api.telegram.send_telegram_message",
               new=AsyncMock(return_value=True)) as spy:
        r = _hook(client, "привет")
    assert r.status_code == 200
    spy.assert_not_awaited()
