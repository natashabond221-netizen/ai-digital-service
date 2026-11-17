"""MCP-сервер `aids-panel` — инструменты ассистента Михаила (этап 2).

Спека: docs/superpowers/specs/2026-11-13-assistant-design.md §4. Тонкая обёртка над тем же,
что делают ручки панели: поиск по картам (Hunter), очередь разборов, воронка. Граф
ассистента вызывает инструменты в процессе через `call_tool` — каждый вызов можно
залогировать, подменить в тестах и отдать другому агенту.

Human-in-the-loop: `maps_search` тратит деньги (Apify) и запускается только по задаче,
которую Михаил утвердил (status=running), и только с параметрами из её плана. Проверка
здесь, а не только в графе: ошибка в графе не потратит деньги без кнопки.
"""
from __future__ import annotations

import json
from collections import Counter
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger
from mcp.server.mcpserver import MCPServer
from sqlalchemy import func, select

import backend.db.session as session_module
from backend.core.settings import settings
from backend.db.models import (AssistantJob, AssistantTask, ExchangeOrder, HunterJob, Prospect, ProspectEvent,
                                ProspectStatus)

server = MCPServer("aids-panel")


class ToolFailed(RuntimeError):
    """Инструмент вернул ошибку (is_error) — текст для журнала и ответа Михаилу."""


async def call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Вызывает инструмент сервера в своём процессе.

    Returns:
        Ответ инструмента (dict из JSON).

    Raises:
        ToolFailed: инструмент упал или отказал.
    """
    try:
        result = await server.call_tool(name, args)
    except Exception as exc:  # noqa: BLE001 — mcp 2.x поднимает ошибку инструмента исключением
        raise ToolFailed(str(exc.__cause__ or exc)) from exc
    text = "".join(getattr(c, "text", "") for c in result.content)
    if result.is_error:
        raise ToolFailed(text)
    return json.loads(text) if text else {}


def maps_summary(stats: dict[str, Any], status: str) -> str:
    """Итог прогона Hunter одним сообщением Михаилу (Hunter сам об окончании не сообщает)."""
    if status != "done":
        return "Поиск по картам упал — подробности в панели, вкладка Hunter."
    errors = "\n".join(stats.get("errors") or [])
    return (f"Поиск по картам закончен: найдено {stats.get('found', 0)}, в очередь с сайтом "
            f"{stats.get('queued_site', 0)}, только телефон {stats.get('queued_phone', 0)}, "
            f"уже были {stats.get('duplicates', 0)}; потрачено ${stats.get('apify_charged_usd', 0):.2f}.\n"
            "Скажите «разбери 3» или отметьте карточки в панели." + (f"\n{errors}" if errors else ""))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _mark_found(niche: str, cities: list[str], since: datetime, count: int) -> list[str]:
    """Новые карточки этого поиска (ниша, города, созданы после старта) — на разбор исполнителю."""
    stamp = _now().isoformat()
    with session_module.SessionLocal() as db:
        rows = db.scalars(select(Prospect).where(Prospect.status == ProspectStatus.QUEUED,
                                                 Prospect.website.is_not(None))
                          .order_by(Prospect.email.is_(None), Prospect.created_at)).all()
        fresh = [p for p in rows if _aware(p.created_at) >= since and p.city in cities
                 and ((p.razbor or {}).get("card") or {}).get("niche") == niche
                 and not (p.razbor or {}).get("research_requested_at")]
        names = []
        for p in fresh[:count]:
            p.razbor = {**(p.razbor or {}), "research_requested_at": stamp}
            names.append(p.name)
        db.commit()
    return names


def _run_and_report(research_after: int = 0, **kwargs: Any) -> None:
    """Прогон Hunter, затем итог Михаилу; если просил разбор — новые карточки сразу на разбор."""
    import asyncio

    from backend.agents.hunter.maps_runner import run_maps_job
    from backend.services.assistant_bot import notify_mikhail
    since = _now()
    run_maps_job(**kwargs)
    with session_module.SessionLocal() as db:
        job = db.get(HunterJob, kwargs["job_id"])
        status = job.status if job else "failed"
        text = maps_summary(job.stats or {}, job.status) if job else "Поиск по картам: задача пропала."
    if research_after and status == "done":
        names = _mark_found(kwargs["niche"], kwargs["cities"], since, research_after)
        text += (f"\nОтдал на разбор: {', '.join(names)} — разборы придут сюда с кнопками."
                 if names else "\nНовых карточек с сайтом нет — разбирать нечего.")
    try:
        asyncio.run(notify_mikhail(text))
    except Exception as exc:  # noqa: BLE001 — Telegram недоступен: итог всё равно в панели
        logger.warning("aids-panel: итог поиска не отправлен: {}", exc)


def _start_maps(**kwargs: Any) -> None:
    """Запускает прогон Hunter в отдельном потоке (внутри у него свой asyncio.run)."""
    threading.Thread(target=_run_and_report, kwargs=kwargs, daemon=True, name="assistant-maps").start()


@server.tool()
def maps_estimate(cities: list[str], per_city: int = 30) -> dict[str, float]:
    """Верхняя оценка цены поиска по 2ГИС (Apify) до запуска — бесплатно."""
    from backend.sources.apify_2gis_search import estimate_usd
    return {"estimate_usd": round(estimate_usd(len(cities), per_city), 2),
            "daily_budget_usd": settings.apify_daily_budget_usd}


@server.tool()
def maps_search(task_id: str, niche: str, cities: list[str], per_city: int = 30,
                only_site: bool = True, research_after: int = 0) -> dict[str, Any]:
    """Поиск компаний на картах 2ГИС → очередь разборов. ПЛАТНО: только по утверждённой задаче.

    research_after > 0 — после поиска столько новых карточек с сайтом сразу на разбор.
    """
    asked = {"niche": niche, "cities": cities, "per_city": per_city, "only_site": only_site}
    if research_after:
        asked["research_after"] = research_after
    with session_module.SessionLocal() as db:
        task = db.get(AssistantTask, uuid.UUID(task_id))
        if task is None or task.status != "running":
            raise ValueError("поиск не утверждён Михаилом")
        if not any(s.get("tool") == "maps_search" and s.get("args") == asked for s in task.plan or []):
            raise ValueError("параметры поиска не совпадают с утверждённым планом")
        if not settings.apify_token:
            raise ValueError("нет ключа Apify на сервере")
        if db.scalars(select(HunterJob).where(HunterJob.status == "running")).first():
            raise ValueError("уже идёт другой поиск Hunter — повторите позже")
        job = HunterJob(id=uuid.uuid4(), status="running",
                        params={"mode": "maps", "niche": niche, "cities": cities, "per_city": per_city,
                                "sources": ["2gis"], "country": "ru", "only_site": only_site,
                                "assistant_task": task_id},
                        stats={"mode": "maps"})
        db.add(job)
        db.commit()
        job_id = job.id
    _start_maps(job_id=job_id, niche=niche, cities=cities, per_city=per_city, sources=("2gis",),
                country="ru", only_site=only_site, research_after=research_after)
    logger.info("aids-panel: поиск {} по задаче {}", job_id, task_id)
    return {"job_id": str(job_id)}


@server.tool()
def queue_research(count: int, city: str | None = None) -> dict[str, list[str]]:
    """Отмечает карточки очереди Hunter (с сайтом) для разбора исполнителем — как кнопка «Разобрать»."""
    now = datetime.now(timezone.utc).isoformat()
    with session_module.SessionLocal() as db:
        rows = db.scalars(select(Prospect).where(Prospect.status == ProspectStatus.QUEUED,
                                                 Prospect.website.is_not(None))
                          .order_by(Prospect.email.is_(None), Prospect.created_at)).all()
        free = [p for p in rows if not (p.razbor or {}).get("research_requested_at")
                and (not city or city.lower() in (p.city or "").lower())]
        marked = []
        for p in free[:max(count, 0)]:
            p.razbor = {**(p.razbor or {}), "research_requested_at": now}
            marked.append(p.name)
        db.commit()
    return {"marked": marked}


@server.tool()
def queue_status() -> dict[str, Any]:
    """Что в очереди (по нишам и городам), что отмечено к разбору, что ждёт выбора, чем занят исполнитель."""
    with session_module.SessionLocal() as db:
        queued = db.scalars(select(Prospect).where(Prospect.status == ProspectStatus.QUEUED)).all()
        waiting = db.scalar(select(func.count()).select_from(Prospect)
                            .where(Prospect.status == ProspectStatus.RESEARCHED))
        job = db.scalars(select(AssistantJob).where(AssistantJob.status == "running")).first()
        running = None
        if job is not None:
            p = db.get(Prospect, job.prospect_id)
            running = {"kind": job.kind, "name": p.name if p else "?"}
        niches = Counter(((p.razbor or {}).get("card") or {}).get("niche") or "без ниши" for p in queued)
        cities = Counter(p.city or "без города" for p in queued)
        return {"by_niche": [list(x) for x in niches.most_common(8)],
                "by_city": [list(x) for x in cities.most_common(8)],
                "queued": sum(1 for p in queued if not (p.razbor or {}).get("research_requested_at")),
                "requested": sum(1 for p in queued if (p.razbor or {}).get("research_requested_at")),
                "researched_wait_choice": waiting, "running": running}


@server.tool()
def funnel_report(days: int = 7) -> dict[str, Any]:
    """Воронка: события писем за последние `days` дней и все карточки по статусам."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    with session_module.SessionLocal() as db:
        events: dict[str, int] = {}
        for kind, at in db.execute(select(ProspectEvent.kind, ProspectEvent.at)):
            at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
            if at >= since:
                events[kind] = events.get(kind, 0) + 1
        status = {s.value: n for s, n in db.execute(
            select(Prospect.status, func.count()).group_by(Prospect.status))}
    return {"days": days, "events": events, "status": status}


@server.tool()
def prospects_list(status: str | None = None, limit: int = 20) -> dict[str, list[dict[str, Any]]]:
    """Карточки разборов (новые сверху), по статусу: queued, researched, chosen, drafted, sent…"""
    with session_module.SessionLocal() as db:
        q = select(Prospect).order_by(Prospect.updated_at.desc()).limit(limit)
        if status:
            q = q.where(Prospect.status == ProspectStatus(status))
        items = [{"id": str(p.id), "name": p.name, "city": p.city, "status": p.status.value,
                  "website": p.website} for p in db.scalars(q)]
    return {"items": items}


@server.tool()
def niche_research(cities: list[str], focus: str | None = None, count: int = 3) -> dict[str, str]:
    """Анализ ниш (спрос, кому можем помочь) — задача исполнителю по подписке, 10–20 минут.

    Исполнитель ищет в открытых источниках (веб-поиск только у этого вида задач), итог
    придёт Михаилу списком с кнопками «🔎 ниша». Одна такая задача за раз.
    """
    with session_module.SessionLocal() as db:
        busy = db.scalars(select(AssistantJob).where(AssistantJob.kind == "niches",
                                                     AssistantJob.status.in_(("queued", "running")))).first()
        if busy is not None:
            raise ValueError("анализ ниш уже идёт — пришлю, когда закончится")
        job = AssistantJob(kind="niches", status="queued",
                           args={"cities": [c.strip() for c in cities if c.strip()][:5],
                                 "focus": (focus or "").strip()[:300] or None,
                                 "count": max(1, min(7, int(count)))})
        db.add(job)
        db.commit()
        return {"job_id": str(job.id)}


@server.tool()
def data_snapshot() -> dict[str, Any]:
    """Свежий срез для ответа на вопрос: очередь, воронка за 7 дней, ждущие выбора, готовые
    письма, последний анализ ниш, последние заказы бирж. Только чтение."""
    with session_module.SessionLocal() as db:
        waiting = [{"name": p.name, "city": p.city, "summary": (p.summary or "")[:200]}
                   for p in db.scalars(select(Prospect).where(Prospect.status == ProspectStatus.RESEARCHED)
                                       .order_by(Prospect.updated_at.desc()).limit(10))]
        drafted = [p.name for p in db.scalars(select(Prospect).where(Prospect.status == ProspectStatus.DRAFTED)
                                              .order_by(Prospect.updated_at.desc()).limit(10))]
        last = db.scalars(select(AssistantJob).where(AssistantJob.kind == "niches", AssistantJob.status == "done")
                          .order_by(AssistantJob.started_at.desc())).first()
        last_niches = {"args": last.args, "result": last.result} if last else None
        exchange = [{"title": o.title, "platform": o.platform, "verdict": o.verdict, "why": o.verdict_reason,
                     "budget": o.budget, "link": o.link, "draft_written": bool(o.draft),
                     "seen": o.seen_at.isoformat() if o.seen_at else None}
                    for o in db.scalars(select(ExchangeOrder).order_by(ExchangeOrder.seen_at.desc()).limit(10))]
    return {"queue": queue_status(), "funnel": funnel_report(7), "waiting_choice": waiting,
            "drafted": drafted, "last_niches": last_niches, "exchange_orders": exchange}


@server.tool()
def last_niches() -> dict[str, Any]:
    """Последний готовый анализ ниш с номерами — чтобы «разбор по нише 1» понимался."""
    with session_module.SessionLocal() as db:
        job = db.scalars(select(AssistantJob).where(AssistantJob.kind == "niches", AssistantJob.status == "done")
                         .order_by(AssistantJob.started_at.desc())).first()
        if job is None:
            return {}
        niches = (job.result or {}).get("niches") or []
        return {"cities": list((job.args or {}).get("cities") or []),
                "niches": [{"n": i + 1, "niche": n.get("niche"), "query_2gis": n.get("query_2gis")}
                           for i, n in enumerate(niches)]}


@server.tool()
def calls_today(limit: int = 5) -> dict[str, Any]:
    """Кому позвонить сегодня: «открыл письмо и молчит», потом карточки без почты; со скриптом.

    Звонит только Михаил — сам инструмент никуда не звонит (этап 4, блок Г).
    """
    from backend.services.calls import pick_calls
    with session_module.SessionLocal() as db:
        return {"items": pick_calls(db, _now(), limit=max(1, min(int(limit), 10)))}


@server.tool()
def call_log(company: str, outcome: str, remind_at: str | None = None) -> dict[str, Any]:
    """Итог звонка Михаила → в карточку (событие call) и, если сказано когда, напоминание.

    remind_at — ISO по МСК: «2026-11-20T11:00» или «2026-11-20» (тогда в 10:00).
    """
    from backend.services.calls import CallError, log_call
    with session_module.SessionLocal() as db:
        try:
            return log_call(db, company, outcome, remind_at, _now())
        except CallError as exc:
            raise ValueError(str(exc)) from exc


@server.tool()
def voice_set(on: bool) -> dict[str, Any]:
    """Ответы ассистента голосом (on=true) или текстом (on=false) — команда Михаила (этап 4)."""
    from backend.services.assistant_voice import set_voice
    with session_module.SessionLocal() as db:
        set_voice(db, bool(on))
    return {"on": bool(on), "daily_chars": settings.assistant_voice_daily_chars}
