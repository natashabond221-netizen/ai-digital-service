"""Ручки вкладки «🤖 Ассистент» в панели (этап 4, блок А).

Под /leads/assistant: этот префикс закрыт тем же паролем nginx, что /leads, — новый
location на проде не нужен. Панель ходит сюда напрямую на 127.0.0.1:8001.
План: docs/superpowers/plans/2026-11-17-assistant-stage4.md.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, time, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agents.assistant import graph
from backend.api.leads import get_db
from backend.db.models import AssistantJob, AssistantStep, AssistantTask, HunterJob
from backend.services.prospect_tracking import MSK

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/leads/assistant", tags=["assistant"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _task_out(t: AssistantTask) -> dict[str, Any]:
    return {"id": str(t.id), "created_at": _aware(t.created_at).isoformat(), "source": t.source,
            "raw_text": t.raw_text, "intent": t.intent, "params": t.params, "plan": t.plan,
            "status": t.status, "reply": t.reply, "cost_usd": t.cost_usd}


@router.get("/tasks")
def list_tasks(limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Лента задач ассистента, новые сверху."""
    q = select(AssistantTask).order_by(AssistantTask.created_at.desc()).limit(limit)
    return {"items": [_task_out(t) for t in db.scalars(q)]}


@router.get("/tasks/{task_id}")
def get_task(task_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Задача и её шаги Input → Reasoning → Tool → Output по порядку."""
    t = db.get(AssistantTask, task_id)
    if t is None:
        raise HTTPException(404, "нет такой задачи")
    steps = db.scalars(select(AssistantStep).where(AssistantStep.task_id == task_id).order_by(AssistantStep.n))
    return {**_task_out(t), "steps": [
        {"n": s.n, "node": s.node, "input": s.input, "reasoning": s.reasoning, "tool_call": s.tool_call,
         "output": s.output, "error": s.error, "ms": s.ms, "cost_usd": s.cost_usd,
         "at": _aware(s.at).isoformat()} for s in steps]}


@router.post("/tasks/{task_id}/approve")
async def approve_task(task_id: uuid.UUID) -> dict[str, str]:
    """«Утверждаю» из панели — то же, что кнопка под планом в боте."""
    logger.info("assistant panel: approve %s", task_id)
    return await graph.approve(str(task_id))


@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: uuid.UUID) -> dict[str, str]:
    """«Отмена» из панели."""
    logger.info("assistant panel: cancel %s", task_id)
    return {"reply": graph.cancel(str(task_id))}


def _costs_since(db: Session, since: datetime) -> dict[str, float | int]:
    """Расходы с момента `since`: голос, исполнитель, Apify (в долларах).

    Haiku не считаем: роутер моделей расход не отдаёт, а `assistant_tasks.cost_usd` — оценка
    плана (Apify), она уже есть в `hunter_jobs`. Haiku — копейки на команду.
    """
    voice, chars = 0.0, 0
    for cost, out, at in db.execute(select(AssistantStep.cost_usd, AssistantStep.output, AssistantStep.at)
                                    .where(AssistantStep.node == "voice")):
        if _aware(at) >= since:
            voice += cost or 0
            chars += int((out or {}).get("chars", 0))
    runner = sum(c or 0 for c, at in db.execute(select(AssistantJob.cost_usd, AssistantJob.started_at))
                 if _aware(at) >= since)
    apify = sum(float((st or {}).get("apify_charged_usd", 0) or 0)
                for st, at in db.execute(select(HunterJob.stats, HunterJob.started_at)) if _aware(at) >= since)
    return {"voice": round(voice, 4), "runner": round(runner, 4),
            "apify": round(apify, 4), "voice_chars": chars}


@router.get("/costs")
def costs(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Расходы ассистента за сегодня и за месяц (границы — полночь и 1-е число по МСК)."""
    today = _now().astimezone(MSK).date()
    day_start = datetime.combine(today, time(0), tzinfo=MSK)
    month_start = datetime.combine(today.replace(day=1), time(0), tzinfo=MSK)
    return {"day": _costs_since(db, day_start), "month": _costs_since(db, month_start)}
