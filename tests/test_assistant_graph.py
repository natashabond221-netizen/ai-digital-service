"""Граф ассистента, этап 2: понять → план → утверждение → выполнить → ответ.

Спека 2026-11-13 §3. Модель только раскладывает фразу в JSON; план, цену и нужно ли
подтверждение считает код. Платный поиск — только после «утверждаю».
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.agents.assistant import graph
from backend.core.settings import settings
from backend.db.models import AssistantStep, AssistantTask, Base, Prospect, ProspectStatus
from backend.mcp import aids_panel
from tests.conftest import register_sqlite_json_merge


class FakeRouter:
    def __init__(self, answer):
        self.answer, self.prompts = answer, []

    async def acomplete(self, prompt, **kw):
        self.prompts.append(prompt)
        answer = self.answer.pop(0) if isinstance(self.answer, list) else self.answer
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)


@pytest.fixture()
def factory(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, autoflush=False)
    import backend.db.session as session_module
    monkeypatch.setattr(session_module, "SessionLocal", f)
    monkeypatch.setattr(settings, "apify_token", "t")
    return f


@pytest.fixture()
def started(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(aids_panel, "_start_maps", lambda **k: calls.append(k))
    return calls


FIND = {"intent": "find_companies", "reasoning": "поиск на картах",
        "params": {"niche": "мебель на заказ", "cities": ["Казань"], "count": 10, "only_site": True}}


def run(text, answer):
    return asyncio.run(graph.handle_text(text, router=FakeRouter(answer)))


def _task(f, tid):
    with f() as s:
        t = s.get(AssistantTask, uuid.UUID(tid))
        steps = [x.node for x in s.scalars(select(AssistantStep).where(AssistantStep.task_id == t.id)
                                           .order_by(AssistantStep.n))]
        return t, steps


def test_поиск_ждёт_утверждения_и_ничего_не_тратит(factory, started):
    out = run("найди 10 мебельных в Казани с сайтом", FIND)
    t, steps = _task(factory, out["task_id"])
    assert out["approval"] and t.status == "waiting_approval" and started == []
    assert out["reply"].startswith("Понял: найти «мебель на заказ»") and "Казань" in out["reply"] and "$" in out["reply"]
    assert steps == ["understand", "plan", "gate"]
    assert t.plan[0]["tool"] == "maps_search" and t.plan[0]["args"]["per_city"] == 10


def test_утверждаю_запускает_поиск_один_раз(factory, started):
    tid = run("найди", FIND)["task_id"]
    out = asyncio.run(graph.approve(tid))
    assert "Запустил поиск" in out["reply"] and len(started) == 1
    t, steps = _task(factory, tid)
    assert t.status == "done" and steps[-2:] == ["execute", "report_out"]
    again = asyncio.run(graph.approve(tid))
    assert "уже" in again["reply"] and len(started) == 1


def test_устаревший_план_не_утверждается(factory, started):
    tid = run("найди", FIND)["task_id"]
    with factory() as s:
        s.get(AssistantTask, uuid.UUID(tid)).created_at = datetime.now(timezone.utc) - timedelta(minutes=31)
        s.commit()
    assert "устарел" in asyncio.run(graph.approve(tid))["reply"] and started == []


def test_отмена(factory, started):
    tid = run("найди", FIND)["task_id"]
    assert "Отменил" in graph.cancel(tid)
    assert "уже" in asyncio.run(graph.approve(tid))["reply"] and started == []


def test_отчёт_без_утверждения(factory):
    out = run("что за неделю", {"intent": "report", "params": {"days": 7}})
    t, steps = _task(factory, out["task_id"])
    assert not out["approval"] and t.status == "done" and "7 дн" in out["reply"]
    assert steps == ["understand", "plan", "gate", "execute", "report_out"]


def test_разбери_отмечает_очередь(factory):
    with factory() as s:
        s.add(Prospect(source="2gis", source_id="1", name="Рондо", city="Казань",
                       status=ProspectStatus.QUEUED, website="https://r.ru", razbor={}))
        s.commit()
    out = run("разбери 3 из Казани", {"intent": "research", "params": {"count": 3, "city": "Казань"}})
    assert "Рондо" in out["reply"] and not out["approval"]


def test_непонятное_один_вопрос(factory):
    out = run("ну это", {"intent": "unknown", "question": "Что сделать: найти компании или отчёт?"})
    t, _ = _task(factory, out["task_id"])
    assert t.status == "clarifying" and out["reply"].endswith("найти компании или отчёт?")


def test_поиск_без_города_код_переспрашивает(factory, started):
    out = run("найди мебельных", {"intent": "find_companies", "params": {"niche": "мебель"}})
    assert "город" in out["reply"].lower() and not out["approval"] and started == []


@pytest.mark.parametrize("answer", ["не json", RuntimeError("модели недоступны")])
def test_сбой_модели_не_роняет(factory, answer):
    out = run("найди", answer)
    t, steps = _task(factory, out["task_id"])
    assert t.status == "failed" and "не понял" in out["reply"].lower() and steps == ["understand"]


def test_вопрос_модели_к_понятной_команде_не_переспрашивает(factory, started):
    out = run("найди", {**FIND, "question": "Точно Казань?"})
    assert out["approval"] and started == []


def test_понимание_через_haiku_proxyapi(factory, started, monkeypatch):
    """16.11: OpenRouter-маршрут ProxyAPI отдаёт 403 моделям Google/Anthropic — Haiku через нативный."""
    from backend.core import llm_router
    monkeypatch.setattr(settings, "anthropic_native_base_url", "https://api.proxyapi.ru/anthropic/v1")
    chain = llm_router._build_chains()["assistant"]
    assert chain[0] == "anthropic-native/claude-haiku-5-5" and chain[-1].endswith("deepseek-chat")
    router = FakeRouter(FIND)
    kinds = []
    real = router.acomplete

    async def spy(prompt, **kw):
        kinds.append(kw["task_type"])
        return await real(prompt, **kw)
    router.acomplete = spy
    asyncio.run(graph.handle_text("найди", router=router))
    assert kinds == ["assistant"]


def test_ответ_об_очереди_с_нишами(factory):
    with factory() as s:
        s.add(Prospect(source="2gis", source_id="1", name="Рондо", city="Пермь", status=ProspectStatus.QUEUED,
                       website="https://r.ru", razbor={"card": {"niche": "мебель на заказ"}}))
        s.commit()
    out = run("что за ниши в очереди", {"intent": "queue", "params": {}})
    assert "мебель на заказ — 1" in out["reply"] and "Пермь — 1" in out["reply"]



def test_вопрос_ответ_своими_словами_по_данным(factory):
    """16.11: «в очереди 79, что это за ниши?» — свободный ответ по срезу базы, без шаблона."""
    with factory() as s:
        s.add(Prospect(source="2gis", source_id="1", name="Рондо", city="Пермь", status=ProspectStatus.QUEUED,
                       website="https://r.ru", razbor={"card": {"niche": "мебель на заказ"}}))
        s.commit()
    router = FakeRouter([{"intent": "question", "params": {}}, "В очереди в основном мебель на заказ из Перми."])
    out = asyncio.run(graph.handle_text("что за ниши в очереди?", router=router))
    t, steps = _task(factory, out["task_id"])
    assert out["reply"] == "В очереди в основном мебель на заказ из Перми." and not out["approval"]
    assert steps == ["understand", "plan", "gate", "execute", "answer"] and t.status == "done"
    assert "мебель на заказ" in router.prompts[1] and "что за ниши в очереди?" in router.prompts[1]


def test_вопрос_помнит_прошлые_команды(factory):
    with factory() as s:
        s.add(AssistantTask(source="text", raw_text="что в очереди", status="done", reply="В очереди 79."))
        s.commit()
    router = FakeRouter([{"intent": "question", "params": {}}, "Да, те самые 79."])
    asyncio.run(graph.handle_text("а это много?", router=router))
    assert "что в очереди" in router.prompts[1] and "В очереди 79." in router.prompts[1]


def test_вопрос_сбой_модели_при_ответе(factory):
    router = FakeRouter([{"intent": "question", "params": {}}, RuntimeError("нет сети")])
    out = asyncio.run(graph.handle_text("что нового?", router=router))
    t, _ = _task(factory, out["task_id"])
    assert t.status == "failed" and "не смог" in out["reply"].lower()


def test_анализ_ниш_ставит_задачу_без_утверждения(factory):
    out = run("проанализируй ниши в Москве, Казани и Нижнем Новгороде",
              {"intent": "niche_research", "params": {"cities": ["Москва", "Казань", "Нижний Новгород"],
                                                      "focus": "кому можем помочь"}})
    assert not out["approval"] and "Москва, Казань, Нижний Новгород" in out["reply"] and "10–20 минут" in out["reply"]
    with factory() as s:
        from backend.db.models import AssistantJob
        assert s.scalars(select(AssistantJob)).one().kind == "niches"


def test_анализ_ниш_без_городов_переспрашивает(factory):
    out = run("проанализируй ниши", {"intent": "niche_research", "params": {}})
    assert "город" in out["reply"].lower()


def test_кнопка_ниши_сразу_план_с_ценой(factory, started):
    out = asyncio.run(graph.handle_intent("find_companies", {"niche": "кухни на заказ", "cities": ["Казань"],
                                                             "count": 30, "only_site": True},
                                          raw_text="кнопка ниши: кухни на заказ"))
    t, steps = _task(factory, out["task_id"])
    assert out["approval"] and steps == ["plan", "gate"] and started == []
    assert t.source == "button" and t.plan[0]["args"]["niche"] == "кухни на заказ"


def _last_niches(factory):
    from backend.db.models import AssistantJob
    with factory() as s:
        s.add(AssistantJob(kind="niches", status="done", started_at=datetime.now(timezone.utc),
                           args={"cities": ["Москва"]},
                           result={"niches": [{"niche": "кухни", "query_2gis": "кухни на заказ"},
                                              {"niche": "шиномонтаж", "query_2gis": "шиномонтаж"}]}))
        s.commit()


def test_разбор_по_нише_1_поиск_и_разбор_после(factory, started):
    """16.11 Михаил: «сделай разбор по нише 1» — ниша и города из последнего анализа."""
    _last_niches(factory)
    router = FakeRouter({"intent": "find_companies", "params": {"niche_n": 1, "research_after": 3}})
    out = asyncio.run(graph.handle_text("сделай разбор по нише 1", router=router))
    t, _ = _task(factory, out["task_id"])
    assert t.plan[0]["args"] == {"niche": "кухни на заказ", "cities": ["Москва"], "per_city": 30,
                                 "only_site": True, "research_after": 3}
    assert out["approval"] and "отдам на разбор 3" in out["reply"] and started == []
    assert "1. кухни" in router.prompts[0]


def test_две_три_ниши(factory):
    out = run("дай 2-3 перспективные ниши по Москве",
              {"intent": "niche_research", "params": {"cities": ["Москва"], "count": 3}})
    from backend.db.models import AssistantJob
    with factory() as s:
        assert s.scalars(select(AssistantJob)).one().args["count"] == 3
    assert "3 ниш" in out["reply"]


def test_итог_звонка_голосом_в_карточку_без_утверждения(factory):
    with factory() as s:
        s.add(Prospect(source="2gis", source_id="m1", name="Мебель-Люкс", phone="+7 342 1",
                       status=ProspectStatus.RESEARCHED, razbor={}))
        s.commit()
    router = FakeRouter({"intent": "call_result", "reasoning": "итог звонка",
                         "params": {"company": "мебель люкс", "outcome": "интересно, прислать КП",
                                    "remind_at": "2099-01-05T11:00"}})
    out = asyncio.run(graph.handle_text("итог звонка мебель люкс: интересно, напомни 5 января в 11", router=router))
    t, steps = _task(factory, out["task_id"])
    assert not out["approval"] and t.status == "done" and steps == ["understand", "plan", "gate", "execute", "report_out"]
    assert "Записал в карточку «Мебель-Люкс»" in out["reply"] and "05.01 11:00" in out["reply"]
    assert "Сегодня: " in router.prompts[0]                     # модель считает «в четверг» от сегодня


def test_итог_звонка_без_компании_переспрашивает(factory):
    out = run("итог звонка: не взяли", {"intent": "call_result", "params": {"outcome": "не взяли"}})
    assert "Какой компании звонили" in out["reply"]


def test_итог_звонка_компания_не_найдена_честно(factory):
    out = run("итог звонка Рондо: не взяли", {"intent": "call_result",
                                              "params": {"company": "Рондо", "outcome": "не взяли"}})
    t, _ = _task(factory, out["task_id"])
    assert t.status == "failed" and "не нашёл карточку «Рондо»" in out["reply"]


def test_кому_позвонить(factory):
    with factory() as s:
        s.add(Prospect(source="2gis", source_id="m2", name="Рондо", city="Пермь", phone="+7 342 2",
                       status=ProspectStatus.RESEARCHED, razbor={}))
        s.commit()
    out = run("кому позвонить?", {"intent": "calls", "params": {}})
    assert out["reply"].startswith("Понял: кому позвонить.") and "Рондо (Пермь) +7 342 2 — нет почты" in out["reply"]
