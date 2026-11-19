"""Директ Instagram, этап 2 (спека 2026-11-19): приветствие на «АССИСТЕНТ», ТЗ и черновик по кнопке."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.settings import settings
from backend.db.models import Base, IgDmCursor, IgDmDraft, IgDmThread
from backend.mcp import instagram as mcp_ig
from backend.services import ig_direct
from backend.services.instagram_graph import GraphError
from tests.conftest import register_sqlite_json_merge

OUR = "17841"
T0 = datetime(2026, 11, 20, 6, 0, tzinfo=timezone.utc)   # пт 09:00 МСК
TZ_OK = {"business": "мебельный салон", "pain": "«весь день отвечаю в директ»",
         "take": ["ответы на вопросы о наличии"], "need": ["прайс"], "questions": ["сколько заявок в день"],
         "package": "AI-приём заявок"}


@pytest.fixture()
def factory(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, autoflush=False)
    import backend.db.session as session_module
    monkeypatch.setattr(session_module, "SessionLocal", f)
    monkeypatch.setattr(settings, "instagram_access_token", "tok")
    monkeypatch.setattr(settings, "instagram_user_id", OUR)
    monkeypatch.setattr(settings, "alerts_telegram_chat_id", "777")
    return f


class Meta:
    """Поддельный директ: переписки, отправленные сообщения, сбой по флагу."""

    def __init__(self) -> None:
        self.threads: dict[str, dict] = {}
        self.sent: list[tuple[str, str]] = []
        self.fail: str | None = None
        self.n = 0

    def say(self, conv: str, who: str, text: str, at: datetime, username: str = "client") -> None:
        self.n += 1
        t = self.threads.setdefault(conv, {"id": conv, "messages": []})
        from_id = OUR if who == "us" else f"igsid-{conv}"
        t["messages"].append({"id": f"m{self.n}", "from_id": from_id,
                              "username": "gobunovmikhail" if who == "us" else username,
                              "text": text, "created_time": at})
        t["updated_time"] = at


@pytest.fixture()
def meta(monkeypatch):
    m = Meta()

    async def conversations(self, since):
        if m.fail:
            raise GraphError(m.fail)
        return [dict(t) for t in m.threads.values() if t["updated_time"] > since]

    async def send(self, igsid, text):
        if m.fail:
            raise GraphError(m.fail)
        m.sent.append((igsid, text))
        conv = igsid.removeprefix("igsid-")
        m.say(conv, "us", text, max(t["created_time"] for t in m.threads[conv]["messages"]) + timedelta(seconds=1))
        return f"out{len(m.sent)}"

    monkeypatch.setattr(mcp_ig.InstagramGraph, "dm_conversations", conversations)
    monkeypatch.setattr(mcp_ig.InstagramGraph, "dm_send", send)
    return m


@pytest.fixture()
def tg(monkeypatch):
    out: list[tuple[str, list | None]] = []

    async def notify(text, buttons=None):
        out.append((text, buttons))
        return True
    monkeypatch.setattr(ig_direct, "notify", notify)
    monkeypatch.setattr(ig_direct, "_warned", set())   # о чём уже предупредили — у каждого теста своё

    async def answer(_cb_id, _text=""):
        return None
    monkeypatch.setattr(ig_direct, "_answer_callback", answer)
    return out


class Router:
    """Ответы модели по очереди: черновик (JSON), проверка (JSON), исправление…"""

    def __init__(self, *answers: dict) -> None:
        self.answers = [json.dumps(a, ensure_ascii=False) for a in answers]
        self.calls: list[dict] = []

    async def acomplete(self, prompt, **kw):
        self.calls.append({"prompt": prompt, **kw})
        return self.answers.pop(0)


def draft(reply="Понял: вы весь день отвечаете в директ. Ассистент взял бы вопросы о наличии. "
                "Созвонимся на 15 минут — сегодня в 14:00 или завтра в 11:00 (МСК)?", tz=TZ_OK, call_at=None):
    return {"tz": tz, "reply": reply, "call_at": call_at}


OK = {"ok": True, "issues": []}


def run(router=None, now=T0):
    return asyncio.run(ig_direct.run_once(now=now, router=router or Router()))


def baseline(f, at=T0 - timedelta(hours=1)):
    with f() as s:
        s.add(IgDmCursor(id=1, since=at))
        s.commit()


# 1 --------------------------------------------------------------------------------------------

def test_первый_проход_только_ставит_отметку(factory, meta, tg):
    meta.say("c1", "client", "АССИСТЕНТ", T0 - timedelta(days=2))
    out = run()
    assert out == {"greeted": 0, "drafts": 0, "reminders": 0}
    assert meta.sent == [] and tg == []
    with factory() as s:
        assert s.get(IgDmCursor, 1).since.replace(tzinfo=timezone.utc) == T0


# 2, 3 -----------------------------------------------------------------------------------------

def test_ассистент_первым_сообщением_приветствие_один_раз(factory, meta, tg):
    baseline(factory)
    meta.say("c1", "client", "Ассистент!", T0 - timedelta(minutes=1), username="mebel_perm")
    assert run()["greeted"] == 1
    assert meta.sent == [("igsid-c1", ig_direct.GREETING)]
    assert "@mebel_perm" in tg[0][0] and "приветствие отправлено" in tg[0][0]
    assert run(now=T0 + timedelta(minutes=1))["greeted"] == 0          # повторный проход
    with factory() as s:
        assert s.get(IgDmThread, "c1").stage == "greeted"


def test_повторное_ассистент_не_повторяет_приветствие(factory, meta, tg):
    baseline(factory)
    meta.say("c1", "client", "ассистент", T0 - timedelta(minutes=2))
    run()
    meta.say("c1", "client", "АССИСТЕНТ", T0 + timedelta(minutes=1))
    run(Router(draft(), OK), now=T0 + timedelta(minutes=2))
    assert [t for _, t in meta.sent] == [ig_direct.GREETING]


def test_ассистент_с_историей_переписки_приветствие_есть(factory, meta, tg):
    """19.11, живой тест: у @ai_digital_service_1.0 была история (пересланный пост) — приветствия не было."""
    meta.say("c1", "us", "[вложение]", T0 - timedelta(hours=3))
    baseline(factory)
    meta.say("c1", "client", "Ассистент", T0 - timedelta(minutes=1))
    out = run()
    assert out["greeted"] == 1 and meta.sent == [("igsid-c1", ig_direct.GREETING)]


def test_слово_внутри_фразы_не_приветствие(factory, meta, tg):
    baseline(factory)
    meta.say("c1", "client", "А ассистент сможет считать сметы?", T0 - timedelta(minutes=1))
    out = run(Router(draft(), OK))
    assert out["greeted"] == 0 and out["drafts"] == 1 and meta.sent == []


def test_без_сведений_о_бизнесе_тз_не_сочиняется(factory, meta, tg):
    baseline(factory)
    meta.say("c1", "client", "Здравствуйте", T0 - timedelta(minutes=1))
    run(Router(draft(reply="Здравствуйте! Чем занимается ваш бизнес?", tz=None), OK))
    assert "будет, когда клиент расскажет о бизнесе" in tg[-1][0] and "⚠" not in tg[-1][0]
    with factory() as s:
        assert s.get(IgDmThread, "c1").tz is None


# 4 --------------------------------------------------------------------------------------------

def test_ответ_после_приветствия_тз_и_черновик_на_кнопку(factory, meta, tg):
    baseline(factory)
    meta.say("c1", "client", "АССИСТЕНТ", T0 - timedelta(minutes=5))
    run(now=T0 - timedelta(minutes=4))
    meta.say("c1", "client", "Мебельный салон, весь день отвечаю в директ", T0 - timedelta(minutes=1))
    router = Router(draft(), OK)
    assert run(router)["drafts"] == 1
    texts = [t for t, _ in tg]
    assert any(t.startswith("📩") and "готовлю ТЗ" in t for t in texts)
    msg, buttons = tg[-1]
    assert "мебельный салон" in msg and "Созвонимся" in msg
    assert [b["callback_data"].split(":")[1] for b in buttons[0]] == ["ok", "no"]
    assert router.calls[0]["task_type"] == "assistant"
    with factory() as s:
        d = s.scalars(select(IgDmDraft)).one()
        assert d.status == "draft" and d.draft.startswith("Понял")
        th = s.get(IgDmThread, "c1")
        assert th.stage == "answered" and th.tz["business"] == "мебельный салон"
    assert run(Router(), now=T0 + timedelta(minutes=1))["drafts"] == 0   # без дубля
    assert len(meta.sent) == 1                                           # клиенту ушло только приветствие


# 5 --------------------------------------------------------------------------------------------

def test_проверка_не_прошла_исполнитель_исправляет(factory, meta, tg):
    baseline(factory)
    meta.say("c1", "client", "Салон мебели, сколько стоит бот?", T0 - timedelta(minutes=1))
    priced = draft(reply="Бот стоит 60 000 ₽. Созвонимся?")
    router = Router(priced, draft(), OK)          # цена — ловит код, исправление, проверка ок
    run(router)
    assert "60 000" not in tg[-1][0] and "⚠" not in tg[-1][0]
    assert "цена" in router.calls[1]["prompt"].lower()


def test_не_исправился_за_два_раза_пометка(factory, meta, tg):
    baseline(factory)
    meta.say("c1", "client", "Салон мебели", T0 - timedelta(minutes=1))
    bad = {"ok": False, "issues": ["выдуманный кейс"]}
    run(Router(draft(), bad, draft(), bad, draft(), bad))
    assert "⚠ проверка" in tg[-1][0] and "выдуманный кейс" in tg[-1][0]


# 6 --------------------------------------------------------------------------------------------

def _pending(factory, meta, tg):
    baseline(factory)
    meta.say("c1", "client", "Салон мебели", T0 - timedelta(minutes=1))
    run(Router(draft(), OK))
    with factory() as s:
        return str(s.scalars(select(IgDmDraft)).one().id)


def cb(data):
    return {"id": "q", "data": data, "from": {"id": 777}, "message": {"chat": {"id": 777}}}


def test_отправка_только_после_кнопки(factory, meta, tg):
    did = _pending(factory, meta, tg)
    with pytest.raises(mcp_ig.ToolFailed):
        asyncio.run(mcp_ig.call_tool("ig_dm_send", {"draft_id": did}))      # без кнопки — нет
    assert meta.sent == []
    asyncio.run(ig_direct.handle_callback(cb(f"igdm:ok:{did}")))
    assert meta.sent == [("igsid-c1", draft()["reply"])]
    assert tg[-1][0].startswith("✅ Отправлено")
    with factory() as s:
        assert s.get(IgDmDraft, __import__("uuid").UUID(did)).status == "sent"
    asyncio.run(ig_direct.handle_callback(cb(f"igdm:ok:{did}")))            # двойное нажатие
    assert len(meta.sent) == 1


def test_кнопка_не_из_чата_михаила(factory, meta, tg):
    did = _pending(factory, meta, tg)
    asyncio.run(ig_direct.handle_callback({"id": "q", "data": f"igdm:ok:{did}", "from": {"id": 5},
                                           "message": {"chat": {"id": 5}}}))
    assert meta.sent == []


def test_пропустить(factory, meta, tg):
    did = _pending(factory, meta, tg)
    asyncio.run(ig_direct.handle_callback(cb(f"igdm:no:{did}")))
    with factory() as s:
        assert s.scalars(select(IgDmDraft)).one().status == "skipped"
    assert meta.sent == []


def test_кнопка_по_снятому_черновику_объясняет(factory, meta, tg):
    did = _pending(factory, meta, tg)
    asyncio.run(ig_direct.handle_callback(cb(f"igdm:no:{did}")))
    asyncio.run(ig_direct.handle_callback(cb(f"igdm:ok:{did}")))
    assert meta.sent == [] and "уже не ждёт решения" in tg[-1][0] and "Пропустить" in tg[-1][0]


def test_правка_ответом_новый_текст(factory, meta, tg):
    _pending(factory, meta, tg)
    preview = tg[-1][0]
    handled = asyncio.run(ig_direct.handle_reply({"chat": {"id": 777}, "from": {"id": 777}, "text": "Здравствуйте! Мой текст.",
                                                  "reply_to_message": {"text": preview}}))
    assert handled
    with factory() as s:
        d = s.scalars(select(IgDmDraft)).one()
        assert d.draft == "Здравствуйте! Мой текст." and d.edited is True and d.status == "draft"
    assert "Мой текст" in tg[-1][0] and tg[-1][1]


def test_чужой_ответ_не_наш(factory, meta, tg):
    assert not asyncio.run(ig_direct.handle_reply({"chat": {"id": 777}, "from": {"id": 777}, "text": "привет",
                                                   "reply_to_message": {"text": "другое"}}))


# 7 --------------------------------------------------------------------------------------------

def test_окно_24_часа_закрыто(factory, meta, tg, monkeypatch):
    did = _pending(factory, meta, tg)
    monkeypatch.setattr(ig_direct, "utcnow", lambda: T0 + timedelta(hours=25))
    monkeypatch.setattr(mcp_ig, "utcnow", lambda: T0 + timedelta(hours=25))
    asyncio.run(ig_direct.handle_callback(cb(f"igdm:ok:{did}")))
    assert meta.sent == []
    assert "24" in tg[-1][0]
    with factory() as s:
        assert s.scalars(select(IgDmDraft)).one().status == "expired"


# 8 --------------------------------------------------------------------------------------------

def test_михаил_ответил_сам_черновик_снят(factory, meta, tg):
    _pending(factory, meta, tg)
    meta.say("c1", "us", "Ответил с телефона", T0 + timedelta(minutes=1))
    run(now=T0 + timedelta(minutes=2))
    with factory() as s:
        assert s.scalars(select(IgDmDraft)).one().status == "skipped"


def test_клиент_дописал_старый_черновик_заменён(factory, meta, tg):
    _pending(factory, meta, tg)
    meta.say("c1", "client", "И ещё доставка", T0 + timedelta(minutes=1))
    run(Router(draft(), OK), now=T0 + timedelta(minutes=2))
    with factory() as s:
        assert sorted(d.status for d in s.scalars(select(IgDmDraft))) == ["draft", "superseded"]


# 9 --------------------------------------------------------------------------------------------

def test_клиент_назвал_время_лид_готов_и_напоминание(factory, meta, tg):
    baseline(factory)
    meta.say("c1", "client", "Давайте сегодня в 14:00", T0 - timedelta(minutes=1), username="mebel_perm")
    call = "2026-11-20T14:00:00+03:00"
    run(Router(draft(reply="Отлично, созвонимся сегодня в 14:00 МСК.", call_at=call), OK))
    assert any("Лид готов к созвону" in t and "@mebel_perm" in t and "14:00" in t for t, _ in tg)
    with factory() as s:
        th = s.get(IgDmThread, "c1")
        assert th.stage == "call_booked"
    before = len(tg)
    run(now=datetime(2026, 11, 20, 10, 50, tzinfo=timezone.utc))     # 13:50 МСК
    assert any("Через 10 минут созвон" in t or "созвон с @mebel_perm" in t for t, _ in tg[before:])
    n = len(tg)
    run(now=datetime(2026, 11, 20, 10, 55, tzinfo=timezone.utc))
    assert len(tg) == n                                                # напоминание один раз


# 10 -------------------------------------------------------------------------------------------

def test_цикл_выключен_флагом(monkeypatch):
    monkeypatch.setattr(settings, "ig_direct_enabled", False)
    asyncio.run(asyncio.wait_for(ig_direct.direct_loop(), 1))


def test_цикл_держит_замок_пока_работает(monkeypatch):
    """19.11: замок выбрасывался сразу — цикл шёл в 4 процессах, черновик снимал сам себя."""
    import gc
    import weakref

    class Lock:
        pass
    refs = []

    def lock_for(_name):
        lk = Lock()
        refs.append(weakref.ref(lk))
        return lk
    import backend.core.single_process as sp
    monkeypatch.setattr(sp, "lock_for", lock_for)
    monkeypatch.setattr(settings, "ig_direct_enabled", True)
    alive = []

    async def once(**_kw):
        gc.collect()
        alive.append(refs[0]() is not None)
        raise asyncio.CancelledError
    monkeypatch.setattr(ig_direct, "run_once", once)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(ig_direct.direct_loop())
    assert alive == [True]


def test_старт_бэкенда_с_включённым_флагом_не_падает(monkeypatch):
    """Урок 16.11: стартовая функция за флагом без теста уронила прод."""
    import backend.main as main
    started = []

    async def fake_loop():
        started.append(True)
    monkeypatch.setattr(settings, "ig_direct_enabled", True)
    monkeypatch.setattr(ig_direct, "direct_loop", fake_loop)

    async def go():
        await main._start_ig_direct()
        await main.app.state.ig_direct_task
    asyncio.run(go())
    assert started == [True]


# 11 -------------------------------------------------------------------------------------------

def test_сбой_meta_не_роняет_и_не_теряет(factory, meta, tg):
    baseline(factory)
    meta.say("c1", "client", "АССИСТЕНТ", T0 - timedelta(minutes=1))
    meta.fail = "Graph API 500"
    run()                                   # не падает
    meta.fail = None
    assert run(now=T0 + timedelta(minutes=1))["greeted"] == 1


def test_сбой_модели_сообщение_не_теряется(factory, meta, tg):
    baseline(factory)
    meta.say("c1", "client", "Салон мебели", T0 - timedelta(minutes=1))

    class Down(Router):
        async def acomplete(self, prompt, **kw):
            raise RuntimeError("модель недоступна")
    run(Down())
    assert run(Router(draft(), OK), now=T0 + timedelta(minutes=1))["drafts"] == 1


def test_через_telegram_апдейт_кнопка_доходит(factory, meta, tg):
    did = _pending(factory, meta, tg)
    from backend.api.telegram import handle_update
    asyncio.run(handle_update({"callback_query": cb(f"igdm:ok:{did}")}))
    assert len(meta.sent) == 1
