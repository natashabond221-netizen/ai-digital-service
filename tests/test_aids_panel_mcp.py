"""MCP-сервер aids-panel — инструменты ассистента (этап 2), спека 2026-11-13 §4.

Платный поиск по картам проходит только по утверждённой Михаилом задаче: проверка в
самом инструменте, а не только в графе.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.settings import settings
from backend.db.models import AssistantJob, AssistantTask, Base, HunterJob, Prospect, ProspectEvent, ProspectStatus
from backend.mcp import aids_panel
from tests.conftest import register_sqlite_json_merge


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


def call(name, args=None):
    return asyncio.run(aids_panel.call_tool(name, args or {}))


def _p(f, name, status=ProspectStatus.QUEUED, city="Казань", website="https://x.ru", email=None, **razbor):
    with f() as s:
        p = Prospect(source="2gis", source_id=uuid.uuid4().hex, name=name, city=city, status=status,
                     website=website, email=email, razbor=razbor)
        s.add(p)
        s.commit()
        return p.id


SEARCH = {"niche": "мебель на заказ", "cities": ["Казань"], "per_city": 10, "only_site": True}


def _task(f, status, plan_args=SEARCH) -> str:
    with f() as s:
        t = AssistantTask(source="voice", raw_text="найди", status=status,
                          plan=[{"tool": "maps_search", "args": plan_args, "needs_approval": True}])
        s.add(t)
        s.commit()
        return str(t.id)


def test_оценка_поиска(factory):
    r = call("maps_estimate", {"cities": ["Казань", "Пермь"], "per_city": 10})
    assert r["estimate_usd"] > 0 and r["daily_budget_usd"] == settings.apify_daily_budget_usd


def test_поиск_без_утверждения_не_запускается(factory, started):
    with pytest.raises(aids_panel.ToolFailed, match="утвержд"):
        call("maps_search", {**SEARCH, "task_id": _task(factory, "waiting_approval")})
    with pytest.raises(aids_panel.ToolFailed):
        call("maps_search", {**SEARCH, "task_id": str(uuid.uuid4())})
    assert started == []
    with factory() as s:
        assert s.scalars(select(HunterJob)).all() == []


def test_поиск_только_с_утверждёнными_параметрами(factory, started):
    tid = _task(factory, "running")
    with pytest.raises(aids_panel.ToolFailed):
        call("maps_search", {**SEARCH, "per_city": 200, "task_id": tid})
    assert started == []


def test_утверждённый_поиск_запускает_hunter(factory, started):
    r = call("maps_search", {**SEARCH, "task_id": _task(factory, "running")})
    with factory() as s:
        job = s.scalars(select(HunterJob)).one()
    assert r["job_id"] == str(job.id) and job.params["cities"] == ["Казань"]
    assert started[0]["niche"] == "мебель на заказ" and started[0]["per_city"] == 10


def test_разобрать_отмечает_карточки_города(factory):
    _p(factory, "Без сайта", website=None)
    _p(factory, "Пермь", city="Пермь")
    _p(factory, "Уже отмечен", research_requested_at="2026-11-16T00:00:00+00:00")
    _p(factory, "Б", email="b@b.ru")
    _p(factory, "А")
    _p(factory, "В")
    r = call("queue_research", {"city": "казань", "count": 2})
    assert r["marked"][0] == "Б" and len(r["marked"]) == 2 and r["marked"][1] in ("А", "В")
    with factory() as s:
        marked = {p.name for p in s.scalars(select(Prospect)) if p.razbor.get("research_requested_at")}
    assert marked == {"Б", r["marked"][1], "Уже отмечен"}


def test_очередь_и_исполнитель(factory):
    pid = _p(factory, "Рондо", research_requested_at="x")
    _p(factory, "Не отмечен")
    _p(factory, "Ждёт", status=ProspectStatus.RESEARCHED)
    with factory() as s:
        s.add(AssistantJob(kind="research", prospect_id=pid, status="running",
                           started_at=datetime.now(timezone.utc)))
        s.commit()
    r = call("queue_status")
    assert r["queued"] == 1 and r["requested"] == 1 and r["researched_wait_choice"] == 1
    assert r["running"] == {"kind": "research", "name": "Рондо"}


def test_воронка_за_период(factory):
    old = _p(factory, "Старый", status=ProspectStatus.SENT)
    new = _p(factory, "Новый", status=ProspectStatus.SENT)
    now = datetime.now(timezone.utc)
    with factory() as s:
        s.add_all([ProspectEvent(prospect_id=old, kind="sent", at=now - timedelta(days=30)),
                   ProspectEvent(prospect_id=new, kind="sent", at=now - timedelta(days=1)),
                   ProspectEvent(prospect_id=new, kind="open", at=now)])
        s.commit()
    r = call("funnel_report", {"days": 7})
    assert r["events"] == {"sent": 1, "open": 1} and r["status"]["sent"] == 2


def test_список_разборов(factory):
    _p(factory, "Рондо", status=ProspectStatus.DRAFTED)
    _p(factory, "Очередь")
    r = call("prospects_list", {"status": "drafted"})
    assert [x["name"] for x in r["items"]] == ["Рондо"]


def test_итог_поиска_михаилу():
    text = aids_panel.maps_summary({"found": 12, "queued_site": 8, "queued_phone": 3, "duplicates": 1,
                                    "apify_charged_usd": 0.31, "errors": ["Пермь (2gis): дневной бюджет Apify"]},
                                   "done")
    assert "найдено 12" in text and "с сайтом 8" in text and "$0.31" in text and "дневной бюджет" in text
    assert "упал" in aids_panel.maps_summary({}, "failed")


def test_очередь_по_нишам_и_городам(factory):
    """16.11 Михаил: «в очереди 79, что это за ниши?» — ответ разбивкой, а не одним числом."""
    for n in range(3):
        _p(factory, f"М{n}", city="Пермь", card={"niche": "мебель на заказ"})
    _p(factory, "К", city="Казань", card={"niche": "мебель на заказ"})
    _p(factory, "О", city="Пермь", card={"niche": "оклейка авто"})
    _p(factory, "Б", city=None)
    r = call("queue_status")
    assert r["by_niche"] == [["мебель на заказ", 4], ["оклейка авто", 1], ["без ниши", 1]]
    assert r["by_city"] == [["Пермь", 4], ["Казань", 1], ["без города", 1]]


def test_анализ_ниш_ставит_задачу_исполнителю(factory):
    """16.11: анализ ниш — задача исполнителю по подписке (0 ₽), не платный вызов."""
    r = call("niche_research", {"cities": ["Москва", "Казань"], "focus": "кому можем помочь"})
    with factory() as s:
        job = s.scalars(select(AssistantJob)).one()
    assert r["job_id"] == str(job.id) and job.kind == "niches" and job.status == "queued"
    assert job.prospect_id is None and job.args == {"cities": ["Москва", "Казань"], "focus": "кому можем помочь",
                                                 "count": 3}
    with pytest.raises(aids_panel.ToolFailed, match="уже"):
        call("niche_research", {"cities": ["Пермь"]})


def test_срез_данных_для_вопроса(factory):
    _p(factory, "Очередь", card={"niche": "мебель на заказ"})
    _p(factory, "Ждёт", status=ProspectStatus.RESEARCHED)
    _p(factory, "Готово", status=ProspectStatus.DRAFTED)
    with factory() as s:
        s.add(AssistantJob(kind="niches", status="done", started_at=datetime.now(timezone.utc),
                           args={"cities": ["Казань"]}, result={"niches": [{"niche": "кухни на заказ"}]}))
        s.commit()
    r = call("data_snapshot")
    assert r["queue"]["by_niche"] == [["мебель на заказ", 1]]
    assert [x["name"] for x in r["waiting_choice"]] == ["Ждёт"] and r["drafted"] == ["Готово"]
    assert r["last_niches"]["result"]["niches"][0]["niche"] == "кухни на заказ"
    assert "events" in r["funnel"]


SEARCH_R = {**SEARCH, "research_after": 3}


def test_утверждённый_поиск_с_разбором_передаёт_сколько_разобрать(factory, started):
    call("maps_search", {**SEARCH_R, "task_id": _task(factory, "running", plan_args=SEARCH_R)})
    assert started[0]["research_after"] == 3


def test_после_поиска_новые_карточки_ниши_уходят_на_разбор(factory, monkeypatch):
    """16.11 Михаил: «сделай разбор по нише 1» — найти и сразу отдать карточки на разбор."""
    _p(factory, "Старая", card={"niche": "мебель на заказ"})
    since = datetime.now(timezone.utc) + timedelta(seconds=1)

    def fake_run(**kw):
        with factory() as s:
            for name, niche, city in [("Н1", "мебель на заказ", "Казань"), ("Н2", "мебель на заказ", "Казань"),
                                      ("Чужая", "оклейка авто", "Казань")]:
                s.add(Prospect(source="2gis", source_id=name, name=name, city=city, status=ProspectStatus.QUEUED,
                               website="https://x.ru", razbor={"card": {"niche": niche}},
                               created_at=since + timedelta(seconds=5)))
            s.add(HunterJob(id=kw["job_id"], status="done", params={}, stats={"found": 3, "queued_site": 3}))
            s.commit()
    import backend.agents.hunter.maps_runner as mr
    import backend.services.assistant_bot as bot
    monkeypatch.setattr(mr, "run_maps_job", fake_run)
    sent = []

    async def _notify(text, buttons=None):
        sent.append(text)
    monkeypatch.setattr(bot, "notify_mikhail", _notify)
    monkeypatch.setattr(aids_panel, "_now", lambda: since)
    aids_panel._run_and_report(job_id=uuid.uuid4(), niche="мебель на заказ", cities=["Казань"], per_city=10,
                               sources=("2gis",), country="ru", only_site=True, research_after=3)
    with factory() as s:
        marked = {p.name for p in s.scalars(select(Prospect)) if p.razbor.get("research_requested_at")}
    assert marked == {"Н1", "Н2"}
    assert "Отдал на разбор: Н1, Н2" in sent[0] or "Отдал на разбор: Н2, Н1" in sent[0]


def test_последний_анализ_ниш_пронумерован(factory):
    with factory() as s:
        s.add(AssistantJob(kind="niches", status="done", started_at=datetime.now(timezone.utc),
                           args={"cities": ["Москва"]},
                           result={"niches": [{"niche": "кухни", "query_2gis": "кухни на заказ"},
                                              {"niche": "шиномонтаж", "query_2gis": "шиномонтаж"}]}))
        s.commit()
    r = call("last_niches")
    assert r == {"cities": ["Москва"], "niches": [{"n": 1, "niche": "кухни", "query_2gis": "кухни на заказ"},
                                                  {"n": 2, "niche": "шиномонтаж", "query_2gis": "шиномонтаж"}]}


def test_анализ_ниш_сколько_ниш(factory):
    call("niche_research", {"cities": ["Москва"], "count": 2})
    with factory() as s:
        assert s.scalars(select(AssistantJob)).one().args["count"] == 2


def test_срез_с_заказами_бирж(factory):
    from backend.db.models import ExchangeOrder
    with factory() as s:
        s.add(ExchangeOrder(id="1", platform="FL.ru", title="AI бот", link="https://fl.ru/projects/1",
                            description="", verdict="take", verdict_reason="наше"))
        s.commit()
    r = call("data_snapshot")
    assert r["exchange_orders"][0]["title"] == "AI бот" and r["exchange_orders"][0]["verdict"] == "take"


def test_звонки_список_и_итог_через_mcp(factory):
    with factory() as s:
        s.add(Prospect(source="2gis", source_id="c1", name="Мебель-Люкс", city="Пермь", phone="+7 342 1",
                       status=ProspectStatus.RESEARCHED, razbor={}))
        s.commit()
    items = call("calls_today")["items"]
    assert [i["name"] for i in items] == ["Мебель-Люкс"] and items[0]["reason"] == "нет почты"
    out = call("call_log", {"company": "мебель люкс", "outcome": "перезвонить", "remind_at": "2099-01-05T11:00"})
    assert out["name"] == "Мебель-Люкс" and out["remind_text"].endswith("05.01 11:00")
    with factory() as s:
        assert s.scalars(select(ProspectEvent.kind)).all() == ["call"]
    assert call("calls_today")["items"] == []        # звонили — неделю не предлагаем
    with pytest.raises(aids_panel.ToolFailed, match="не нашёл"):
        call("call_log", {"company": "Рондо", "outcome": "не взяли"})
