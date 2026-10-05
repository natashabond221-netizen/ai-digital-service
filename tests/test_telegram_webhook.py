"""Вебхук Telegram: deep link `/start <токен>` → чат заказчика и ссылка.

Прод 03.09.2026: клип собрался, 791 кр. списан, а ссылка ушла в служебный
чат админа — заказчик не получил ничего. Адресовать по @username Telegram
не позволяет: нужен chat_id, и отдать его может только сам человек, нажав
deep link. Тесты держат обе границы: секрет вебхука и запоминание чата.
"""
import asyncio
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


# Сырые токены deep link по id задачи: в БД лежит только хеш.
_токены: dict[str, str] = {}


def _job(status: str = "done", chat: str | None = None) -> str:
    from backend.core import clip_signing
    from backend.db import session as sm
    s = sm.SessionLocal()
    raw, digest = clip_signing.new_tg_token()
    j = ClipJob(status=status, stage="delivery", clip_path="/m/c.mp4",
                draft_id=uuid.uuid4(), tg_token_hash=digest, tg_chat_id=chat)
    s.add(j)
    s.commit()
    _токены[str(j.id)] = raw
    return str(j.id)


def _tok(jid: str) -> str:
    return _токены[jid]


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
        r = _hook(client, f"/start {_tok(jid)}")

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
        _hook(client, f"/start {_tok(jid)}")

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
        _hook(client, f"/start {_tok(jid)}")
    assert "sig=" not in sent["text"]


def test_wrong_secret_rejected(client):
    """Чужой запрос — 403: иначе по known job_id выманят чужую ссылку."""
    jid = _job()
    # Секрет latin-1: HTTP-заголовки не несут кириллицу.
    assert _hook(client, f"/start {_tok(jid)}", secret="forged").status_code == 403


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
        _hook(client, f"/start {_tok(jid)}")
    assert sent["buttons"][0][0]["url"] == "https://t.me/ai_ds"


def test_non_start_message_ignored(client):
    """Обычное сообщение боту не обрабатываем — команд у нас одна."""
    with patch("backend.api.telegram.send_telegram_message",
               new=AsyncMock(return_value=True)) as spy:
        r = _hook(client, "привет")
    assert r.status_code == 200
    spy.assert_not_awaited()


def test_studio_bot_used_for_customer_not_alert_bot(monkeypatch):
    """Клиенту пишем ботом СТУДИИ, а алерт админу — старым ботом.

    Клиентов и служебные алерты нельзя вести одним ботом: аудитории разные,
    и клиент не должен видеть внутреннюю кухню.
    """
    from backend.core.settings import settings
    from backend.services import notify

    monkeypatch.setattr(settings, "studio_telegram_bot_token", "STUDIO")
    monkeypatch.setattr(settings, "alerts_telegram_bot_token", "ALERTS")
    monkeypatch.setattr(settings, "alerts_telegram_chat_id", "1")
    monkeypatch.setattr(settings, "telegram_base_url", "https://tg.test")

    seen = []

    class _Resp:
        status_code = 200
        text = "{}"

    class _Client:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, json=None):
            seen.append(url)
            return _Resp()

    monkeypatch.setattr(notify.httpx, "AsyncClient", _Client)

    import asyncio
    asyncio.run(notify.send_telegram_message(555, "клиенту"))
    asyncio.run(notify.send_telegram_alert("админу"))

    assert "/botSTUDIO/" in seen[0], "клиенту написал не студийный бот"
    assert "/botALERTS/" in seen[1], "алерт ушёл не с бота алертов"


def test_studio_token_falls_back_to_alerts(monkeypatch):
    """Отдельного токена нет — доставка не отваливается, идёт старым ботом."""
    from backend.core.settings import settings
    from backend.services.notify import studio_bot_token

    monkeypatch.setattr(settings, "studio_telegram_bot_token", None)
    monkeypatch.setattr(settings, "alerts_telegram_bot_token", "ALERTS")
    assert studio_bot_token() == "ALERTS"


# --- Long polling (вебхук на прод-VPS недоступен) ---


def _poll_client(monkeypatch, responses):
    """Подменяет httpx для poll_updates, отдавая заготовленные ответы."""
    from backend.api import telegram as tg
    calls = []

    class _Resp:
        def __init__(self, payload, status=200):
            self.status_code = status
            self._p = payload
            self.text = str(payload)

        def json(self):
            return self._p

    class _Client:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

        async def get(self, url, params=None):
            calls.append(params)
            if not responses:
                raise asyncio.CancelledError
            item = responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return _Resp(item)

    monkeypatch.setattr(tg.httpx, "AsyncClient", _Client)
    return calls


def test_polling_handles_update_and_moves_offset(monkeypatch):
    """Апдейт обрабатывается, offset двигается — повторов не будет."""
    import asyncio as aio

    from backend.api import telegram as tg
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "studio_telegram_bot_token", "T")
    monkeypatch.setattr(settings, "telegram_base_url", "https://tg.test")

    seen = []
    calls = _poll_client(monkeypatch, [
        {"result": [{"update_id": 7,
                     "message": {"chat": {"id": 1}, "text": "/start"}}]},
    ])
    monkeypatch.setattr(tg, "handle_update",
                        lambda upd: seen.append(upd) or aio.sleep(0))

    with pytest.raises(aio.CancelledError):
        aio.run(tg.poll_updates())

    assert seen and seen[0]["update_id"] == 7
    assert calls[1]["offset"] == 8, "offset не сдвинулся — апдейт повторится"


def test_polling_survives_network_error(monkeypatch):
    """Сбой сети не убивает цикл: опрос обязан пережить обрыв."""
    import asyncio as aio

    from backend.api import telegram as tg
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "studio_telegram_bot_token", "T")
    monkeypatch.setattr(settings, "telegram_base_url", "https://tg.test")
    # Пауза после сбоя не нужна в тесте, но подменять её ЧЕРЕЗ aio.sleep
    # нельзя — это тот же объект, получается бесконечная рекурсия.
    async def _no_sleep(*_a, **_k):
        return None

    monkeypatch.setattr(tg.asyncio, "sleep", _no_sleep)

    calls = _poll_client(monkeypatch, [
        RuntimeError("сеть отвалилась"),
        {"result": []},
    ])
    with pytest.raises(aio.CancelledError):
        aio.run(tg.poll_updates())
    assert len(calls) >= 2, "после сбоя цикл не продолжился"


def test_polling_skips_without_token(monkeypatch):
    """Без токена молча не стартуем, а не падаем."""
    import asyncio as aio

    from backend.api import telegram as tg
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "studio_telegram_bot_token", None)
    monkeypatch.setattr(settings, "alerts_telegram_bot_token", None)
    aio.run(tg.poll_updates())      # не должно бросить


def test_bad_update_does_not_block_queue(monkeypatch):
    """Упавший апдейт не застревает: offset уже сдвинут, идём дальше."""
    import asyncio as aio

    from backend.api import telegram as tg
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "studio_telegram_bot_token", "T")
    monkeypatch.setattr(settings, "telegram_base_url", "https://tg.test")

    async def boom(upd):
        raise RuntimeError("кривой апдейт")

    calls = _poll_client(monkeypatch, [
        {"result": [{"update_id": 3, "message": {"chat": {"id": 1},
                                                 "text": "/start"}}]},
    ])
    monkeypatch.setattr(tg, "handle_update", boom)

    with pytest.raises(aio.CancelledError):
        aio.run(tg.poll_updates())
    assert calls[1]["offset"] == 4


def test_telegram_client_bound_to_ipv4():
    """Клиент Telegram ходит по IPv4, а не IPv6.

    Прод 03.09.2026: из контейнера `api.telegram.org` давал
    `[Errno 101] Network is unreachable`, хотя С ХОСТА тот же адрес отдавал
    302. Причина не в блокировке: у Telegram есть AAAA-запись, Python
    предпочитает IPv6, а docker наружу его не выпускает. Привязка к
    `0.0.0.0` принуждает к IPv4-сокету.
    """
    from backend.services.notify import telegram_client

    client = telegram_client(5.0)
    transport = client._transport_for_url(client.build_request("GET", "https://x/").url)
    # local_address лежит в конфиге пула соединений transport'а.
    assert transport._pool._local_address == "0.0.0.0", (
        "клиент не привязан к IPv4 — в docker получим Network is unreachable")


# ─── аудит 02.10.2026: токен вместо job_id, чат не перезаписывается ───

def test_job_id_в_deeplink_больше_не_работает(client):
    """Кто узнал id задачи — ни ссылки, ни перехвата доставки."""
    jid = _job()
    sent = {}

    async def fake_send(chat_id, text, **kw):
        sent["text"] = text
        return True

    with patch("backend.api.telegram.send_telegram_message", new=fake_send):
        _hook(client, f"/start {jid}", chat_id=666)
    assert "sig=" not in sent["text"]
    from backend.db import session as sm
    assert sm.SessionLocal().get(ClipJob, uuid.UUID(jid)).tg_chat_id is None


def test_привязанный_чат_не_перезаписывается(client):
    jid = _job(chat="555")
    sent = {}

    async def fake_send(chat_id, text, **kw):
        sent["text"] = text
        return True

    with patch("backend.api.telegram.send_telegram_message", new=fake_send):
        _hook(client, f"/start {_tok(jid)}", chat_id=666)
    assert "sig=" not in sent["text"], "чужому чату ссылка не выдаётся"
    from backend.db import session as sm
    assert sm.SessionLocal().get(ClipJob, uuid.UUID(jid)).tg_chat_id == "555"


def test_тот_же_чат_повторно_получает_ссылку(client):
    jid = _job(chat="555")
    sent = {}

    async def fake_send(chat_id, text, **kw):
        sent["text"] = text
        return True

    with patch("backend.api.telegram.send_telegram_message", new=fake_send):
        _hook(client, f"/start {_tok(jid)}", chat_id=555)
    assert "sig=" in sent["text"]


def test_в_базе_хеш_токена_а_не_сам_токен():
    from backend.core import clip_signing
    raw, digest = clip_signing.new_tg_token()
    assert raw not in digest and clip_signing.tg_token_hash(raw) == digest
    # Telegram пускает в start только [A-Za-z0-9_-] до 64 символов.
    import re as _re
    assert _re.fullmatch(r"[A-Za-z0-9_-]{16,64}", raw)


def test_ссылка_из_запуска_клипа_несёт_токен_а_не_id(client, monkeypatch):
    from backend.api import clip as clip_api
    from backend.core import clip_signing
    from backend.core.settings import settings
    from backend.db import session as sm
    monkeypatch.setattr(settings, "telegram_bot_username", "@studio_bot")
    s = sm.SessionLocal()
    j = ClipJob(status="running", stage="queued", draft_id=uuid.uuid4())
    s.add(j)
    s.commit()
    link = clip_api._tg_deeplink(s, str(j.id))
    s.commit()
    raw = link.split("start=", 1)[1]
    assert link.startswith("https://t.me/studio_bot?start=")
    assert str(j.id) not in link and j.id.hex not in link
    stored = sm.SessionLocal().get(ClipJob, j.id).tg_token_hash
    assert stored == clip_signing.tg_token_hash(raw)
