"""Биржи на сервере сайта (этап 3, перенос ~/fl-watch 16.11): фильтры — без изменений логики,
оценка Haiku ≤30 в сутки, отклик — по кнопке Михаила. На биржу ничего не отправляется.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.settings import settings
from backend.db.models import Base, ExchangeOrder
from backend.services import exchange_watch as ew


def item(t, d=""):
    return {"title": t, "description": d}


# --- фильтры (тесты ~/fl-watch/test_fl_watch.py) -------------------------------------

def test_only_for_all():
    assert not ew.is_match(item("AI агент"), None)
    assert ew.is_match(item("AI агент (для всех)"), None)


def test_keywords_short_word_whole_only():
    assert ew.has_keyword("Создание рекламного ИИ-видео", ("ии", "видео"))
    assert not ew.has_keyword("Расширить фон 1 фото, комиссии", ("ии",))


def test_keyword_prefix():
    assert ew.is_match(item("Монтаж (для всех)", "нужен ролик"), ("ролик",))
    assert not ew.is_match(item("SEO-анализ конкурентов (для всех)"), ("бот", "лендинг"))


def test_order_id():
    assert ew.order_id_of("https://www.fl.ru/projects/5355552/nujen-bot.html") == "5355552"


def test_vacancy_matches_by_keywords_without_for_all():
    assert ew.is_free_match(item("Разработчик чат-ботов на n8n"))
    assert not ew.is_free_match(item("Менеджер по продажам", "ведение CRM, сайт"))
    assert not ew.is_free_match(item("Партнёр по привлечению клиентов: боты, AI"))
    assert ew.is_free_match(item("Монтажёр рилсов для ресторанов"))


def test_kwork_page_parsed():
    page = ("<script>window.stateData=" + json.dumps({"wants": [{
        "id": 3273085, "name": "Чат-бот в MAX", "description": "Нужен бот &laquo;Юна&raquo;",
        "priceLimit": "15000.00", "possiblePriceLimit": 45000, "kwork_count": 20,
        "date_active": "2026-11-12 20:26:07"}]}) + ";</script>").encode()
    it = ew.parse_kwork(page)[0]
    assert it["link"] == "https://kwork.ru/projects/3273085" and it["description"] == "Нужен бот «Юна»"
    assert it["budget_max"] == 45000 and it["offers"] == 20
    assert ew.order_id_of(it["link"]) == "kw3273085"


# --- проход: новые заказы в базу, оценка, сообщение ---------------------------------

NOW = datetime.now(timezone.utc)


def _rss(*items):
    body = "".join(
        f"<item><guid>{g}</guid><title>{t}</title><link>https://www.fl.ru/projects/{g}/x.html</link>"
        f"<description>{d}</description><category>AI</category>"
        f"<pubDate>{(NOW - timedelta(hours=h)).strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate></item>"
        for g, t, d, h in items)
    return f"<rss><channel>{body}</channel></rss>".encode()


@pytest.fixture()
def f(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    import backend.db.session as session_module
    monkeypatch.setattr(session_module, "SessionLocal", factory)
    return factory


class Router:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    async def acomplete(self, prompt, **kw):
        self.calls.append((prompt, kw))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture()
def sent(monkeypatch):
    out = []

    async def _notify(text, buttons=None, topic=None):
        out.append((text, buttons))
    import backend.services.assistant_bot as bot
    monkeypatch.setattr(bot, "notify_mikhail", _notify)
    return out


def _fetch(feeds):
    async def fetch(url):
        for key, body in feeds.items():
            if key in url:
                return body
        return b"<rss><channel></channel></rss>" if "fl.ru" in url else b""
    return fetch


def test_новый_заказ_оценён_и_прислан_один_раз(f, sent):
    feed = _rss(("111", "AI агент (для всех)", "Нужен бот для заявок", 1),
                ("222", "Логотип", "нарисовать, без пометки «для всех»", 1),
                ("333", "Старый AI (для всех)", "давно", 60))
    router = Router('{"verdict": "take", "why": "наша услуга: приём заявок"}')
    n = asyncio.run(ew.run_once(fetch=_fetch({"category=31": feed}), router=router))
    assert n == 1
    text, buttons = sent[0]
    assert "🟢 Брать — наша услуга: приём заявок" in text and "AI агент" in text
    assert buttons[0][0]["callback_data"] == "ex:d:111" and buttons[0][1]["url"].endswith("/111/x.html")
    with f() as s:
        o = s.get(ExchangeOrder, "111")
        assert o.verdict == "take" and o.notified and o.platform == "FL.ru"
        assert s.scalars(select(ExchangeOrder)).all() == [o]
    assert asyncio.run(ew.run_once(fetch=_fetch({"category=31": feed}), router=router)) == 0
    assert len(sent) == 1 and len(router.calls) == 1


def test_оценка_не_больше_лимита_в_сутки(f, sent, monkeypatch):
    monkeypatch.setattr(settings, "exchange_score_daily_limit", 1)
    feed = _rss(("1", "AI раз (для всех)", "", 1), ("2", "AI два (для всех)", "", 1))
    router = Router('{"verdict": "skip", "why": "не наш профиль"}')
    asyncio.run(ew.run_once(fetch=_fetch({"category=31": feed}), router=router))
    assert len(router.calls) == 1 and len(sent) == 2
    assert sum("⚪ Пропустить" in t for t, _ in sent) == 1 and sum("без оценки" in t for t, _ in sent) == 1


def test_оценка_упала_заказ_всё_равно_приходит(f, sent):
    feed = _rss(("1", "AI (для всех)", "", 1))
    asyncio.run(ew.run_once(fetch=_fetch({"category=31": feed}), router=Router(RuntimeError("нет сети"))))
    assert len(sent) == 1 and "без оценки" in sent[0][0]


def test_биржа_недоступна_проход_не_падает(f, sent):
    async def broken(url):
        raise OSError("timeout")
    assert asyncio.run(ew.run_once(fetch=broken, router=Router("{}"))) == 0


# --- отклик по кнопке ------------------------------------------------------------------

def test_отклик_по_кнопке_текст_блоком_и_подсказки(f, monkeypatch):
    with f() as s:
        s.add(ExchangeOrder(id="111", platform="FL.ru", title="AI агент", link="https://www.fl.ru/projects/111/x.html",
                            description="Нужен бот", category="AI", notified=True))
        s.commit()
    msgs = []

    async def _send(chat, text, *, buttons=None, parse_mode=None, topic=None):
        msgs.append((text, buttons, parse_mode))
        return True
    monkeypatch.setattr(ew, "send_telegram_message", _send)

    async def page(url):
        return '<div id="projectp111" class="x">Полный текст <br/>заказа</div>'.encode()
    router = Router(f"Отклик <без> шаблонов.\n{ew.SPLIT}\nПриложить: Сайт студии\nСрок: 10")
    asyncio.run(ew.make_draft("111", chat="777", router=router, fetch=page))
    draft, buttons, mode = msgs[0]
    assert mode == "HTML" and draft.startswith("<pre>") and "Отклик &lt;без&gt; шаблонов." in draft
    assert buttons[0][0]["url"] == "https://www.fl.ru/projects/111/x.html"
    assert msgs[1][0].startswith("📎 Приложить")
    prompt, kw = router.calls[0]
    assert "Полный текст \nзаказа" in prompt and "Кто откликается" in kw["system_prompt"]
    with f() as s:
        o = s.get(ExchangeOrder, "111")
        assert o.draft.startswith("Отклик") and "Срок: 10" in o.hints and o.draft_at


def test_кнопка_отклика_только_из_чата_михаила(monkeypatch):
    import backend.services.assistant_bot as bot
    calls = []

    async def _draft(oid, *, chat, **kw):
        calls.append((oid, chat))
    monkeypatch.setattr(ew, "make_draft", _draft)

    async def _ans(cid, text):
        return None
    monkeypatch.setattr(bot, "_answer_callback", _ans)
    monkeypatch.setattr(settings, "alerts_telegram_chat_id", "777")
    from backend.api.telegram import handle_update
    asyncio.run(handle_update({"callback_query": {"id": "c", "data": "ex:d:111", "from": {"id": 555},
                                                  "message": {"chat": {"id": 555}}}}))
    assert calls == []
    asyncio.run(handle_update({"callback_query": {"id": "c", "data": "ex:d:111", "from": {"id": 777},
                                                  "message": {"chat": {"id": 777}}}}))
    assert calls == [("111", "777")]


def test_цикл_выключен_флагом(monkeypatch):
    monkeypatch.setattr(settings, "exchange_watch_enabled", False)
    asyncio.run(asyncio.wait_for(ew.watch_loop(), 1))   # сразу возвращается


def test_цикл_держит_замок_пока_работает(monkeypatch):
    """19.11: замок выбрасывался сразу — цикл шёл в нескольких процессах, заказы приходили повторно."""
    import gc
    import weakref

    import backend.core.single_process as sp

    class Lock:
        pass
    refs = []

    def lock_for(_name):
        lk = Lock()
        refs.append(weakref.ref(lk))
        return lk
    monkeypatch.setattr(sp, "lock_for", lock_for)
    monkeypatch.setattr(settings, "exchange_watch_enabled", True)
    alive = []

    async def once(*_a, **_kw):
        gc.collect()
        alive.append(refs[0]() is not None)
        raise asyncio.CancelledError
    monkeypatch.setattr(ew, "run_once", once)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(ew.watch_loop())
    assert alive == [True]


def test_старт_бэкенда_с_включённым_флагом_не_падает(monkeypatch):
    """16.11: NameError asyncio в _start_exchange_watch уронил прод при EXCHANGE_WATCH_ENABLED=true."""
    import backend.main as main
    started = []

    async def fake_loop():
        started.append(True)
    monkeypatch.setattr(settings, "exchange_watch_enabled", True)
    monkeypatch.setattr(ew, "watch_loop", fake_loop)

    async def go():
        await main._start_exchange_watch()
        await main.app.state.exchange_task
    asyncio.run(go())
    assert started == [True]


class SeqRouter(Router):
    """Ответы по очереди: первый — черновик, следующие — сокращения."""

    async def acomplete(self, prompt, **kw):
        self.calls.append((prompt, kw))
        return self.answer.pop(0)


def _order(f, platform="Kwork"):
    with f() as s:
        s.add(ExchangeOrder(id="222", platform=platform, title="Парсер WB", link="https://kwork.ru/projects/222",
                            description="Нужен парсер", category="Скрипты", notified=True))
        s.commit()


def _capture(monkeypatch):
    msgs = []

    async def _send(chat, text, *, buttons=None, parse_mode=None, topic=None):
        msgs.append((text, buttons, parse_mode))
        return True
    monkeypatch.setattr(ew, "send_telegram_message", _send)
    return msgs


def test_длинный_отклик_сокращается_под_лимит_kwork(f, monkeypatch):
    """18.11: отклик вышел 2055 знаков при лимите Kwork 2000 — поле не принимало текст."""
    _order(f)
    msgs = _capture(monkeypatch)
    long_draft = "Слово " * 400                                  # 2400 знаков
    router = SeqRouter([f"{long_draft}\n{ew.SPLIT}\nСрок: 5", "Короткий отклик по делу."])
    asyncio.run(ew.make_draft("222", chat="777", router=router))
    assert len(router.calls) == 2 and str(ew.draft_max("Kwork")) in router.calls[1][0]
    assert "Короткий отклик по делу." in msgs[0][0] and "знаков" in msgs[0][0]
    assert msgs[0][1][0][0]["text"] == "🌐 Открыть заказ"      # Telegram не вставляет текст в форму биржи
    with f() as s:
        assert s.get(ExchangeOrder, "222").draft == "Короткий отклик по делу."


def test_сокращение_не_удалось_честное_предупреждение(f, monkeypatch):
    _order(f)
    msgs = _capture(monkeypatch)
    long_draft = "Слово " * 400
    router = SeqRouter([f"{long_draft}\n{ew.SPLIT}\nСрок: 5", long_draft])
    asyncio.run(ew.make_draft("222", chat="777", router=router))
    assert "⚠️" in msgs[0][0] and "сократите" in msgs[0][0]


def test_fl_до_5000_не_сокращается_и_приходит_частями(f, monkeypatch):
    """18.11: на FL.ru поле отклика до 5000 знаков, на Kwork до 2000; сообщение Telegram — до 4096."""
    _order(f, platform="FL.ru")
    msgs = _capture(monkeypatch)
    draft = "\n".join(["Абзац отклика по делу заказчика. " * 6] * 20).strip()   # ~4000 знаков
    assert ew.draft_max("Kwork") < len(draft) < ew.draft_max("FL.ru")
    router = SeqRouter([f"{draft}\n{ew.SPLIT}\nСрок: 5"])
    asyncio.run(ew.make_draft("222", chat="777", router=router))
    assert len(router.calls) == 1                                       # не сокращали
    assert "не больше 5000 знаков" in router.calls[0][1]["system_prompt"]
    parts = [m for m in msgs if "<pre>" in m[0]]
    assert len(parts) == 2 and parts[0][0].startswith("Часть 1 из 2") and parts[0][1] is None
    assert parts[1][1][0][0]["text"] == "🌐 Открыть заказ" and all(len(m[0]) < 4096 for m in parts)
    assert "".join(m[0].split("<pre>")[1].split("</pre>")[0] for m in parts).count("Абзац") == 120


def test_kwork_предел_2000_в_промпте(f, monkeypatch):
    _order(f)
    _capture(monkeypatch)
    router = SeqRouter([f"Короткий отклик.\n{ew.SPLIT}\nСрок: 5"])
    asyncio.run(ew.make_draft("222", chat="777", router=router))
    system = router.calls[0][1]["system_prompt"]
    assert "не больше 2000 знаков" in system
    assert "Оценка по форме" in system and "Сверка с ТЗ" in system   # 18.11: отклик отказался от сметы по форме


def test_kwork_вложения_видны_и_отклик_не_вслепую(f, monkeypatch):
    """18.11: в ленте «Подробнее в ТЗ», ТЗ — файлом; бот писал отклик по 203 знакам и просил «приложите ТЗ»."""
    want = {"id": 3273995, "name": "Статьи в ВК", "description": "Нужно решение. Подробнее в ТЗ.",
            "date_active": "2026-11-18 10:00:00", "priceLimit": "30000.00", "possiblePriceLimit": 90000,
            "kwork_count": 3, "files": [{"fname": "ТЗ скрипт.docx"}, {"fname": "пример.png"}]}
    page = ("<script>window.stateData=" + json.dumps({"wants": [want]}) + ";</script>").encode()
    (it,) = ew.parse_kwork(page)
    assert it["description"].startswith("📎 Вложения: ТЗ скрипт.docx, пример.png\n")
    assert ew.attached_docs(it["description"]) == ["ТЗ скрипт.docx"]
    with f() as s:
        s.add(ExchangeOrder(id="kw3273995", platform="Kwork", title="Статьи в ВК", link=it["link"],
                            description=it["description"], category="Kwork", notified=True))
        s.commit()
    msgs = _capture(monkeypatch)
    router = SeqRouter([f"Отклик по ТЗ.\n{ew.SPLIT}\nСрок: 5"])
    asyncio.run(ew.make_draft("kw3273995", chat="777", router=router))
    assert router.calls == [] and "ТЗ скрипт.docx" in msgs[0][0] and "ответом" in msgs[0][0]
    assert msgs[0][1][0][0]["url"] == it["link"]                    # ответ на это сообщение найдёт заказ
    assert ew.order_from_reply({"reply_markup": {"inline_keyboard": msgs[0][1]}}) == "kw3273995"
    asyncio.run(ew.make_draft("kw3273995", chat="777", router=router, tz="Источники: 5 сайтов. Картинка к статье."))
    assert len(router.calls) == 1 and "Источники: 5 сайтов" in router.calls[0][0]
    assert "ТЗ из файла" in msgs[-1][0] and "знаков" in msgs[-1][0]


def test_вложение_картинка_не_мешает_отклику(f, monkeypatch):
    with f() as s:
        s.add(ExchangeOrder(id="333", platform="Kwork", title="Лого", link="https://kwork.ru/projects/333",
                            description="📎 Вложения: пример.png\nНужен логотип", category="Kwork", notified=True))
        s.commit()
    _capture(monkeypatch)
    router = SeqRouter([f"Отклик.\n{ew.SPLIT}\nСрок: 5"])
    asyncio.run(ew.make_draft("333", chat="777", router=router))
    assert len(router.calls) == 1
