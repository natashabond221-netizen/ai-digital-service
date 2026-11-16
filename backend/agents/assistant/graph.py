"""Граф ассистента: понять → (уточнить | план → утверждение → выполнить → ответ).

Спека 2026-11-13 §3. Утверждение — второй вход в тот же граф (`approve`): сразу execute
по плану, сохранённому в assistant_tasks, если задача ждёт утверждения не дольше 30 минут.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any

from langgraph.graph import END, START, StateGraph

import backend.db.session as session_module
from backend.agents.assistant import nodes
from backend.agents.assistant.state import AssistantState
from backend.db.models import AssistantTask

APPROVAL_TTL = timedelta(minutes=30)


def _router() -> Any:
    from backend.core.llm_router import LLMRouter
    return LLMRouter()


def _build(router: Any):
    g = StateGraph(AssistantState)
    g.add_node("understand", partial(nodes.understand, router=router))
    g.add_node("clarify", nodes.clarify)
    g.add_node("plan", nodes.plan)
    g.add_node("gate", nodes.gate)
    g.add_node("execute", nodes.execute)
    g.add_node("report_out", nodes.report_out)
    g.add_node("answer", partial(nodes.answer, router=router))
    g.add_conditional_edges(
        START, lambda s: "execute" if s.get("approved") else ("plan" if s.get("preset") else "understand"),
        ["execute", "plan", "understand"])
    g.add_conditional_edges("understand",
                            lambda s: END if s.get("failed") else ("clarify" if s.get("question") else "plan"),
                            [END, "clarify", "plan"])
    g.add_edge("clarify", END)
    g.add_edge("plan", "gate")
    g.add_conditional_edges("gate", lambda s: END if s["approval"] else "execute", [END, "execute"])
    g.add_conditional_edges(
        "execute",
        lambda s: END if s.get("failed") else ("answer" if s["intent"] == "question" else "report_out"),
        [END, "answer", "report_out"])
    g.add_edge("report_out", END)
    g.add_edge("answer", END)
    return g.compile()


async def handle_text(text: str, source: str = "text", router: Any = None) -> dict[str, Any]:
    """Команда Михаила (текст или распознанный голос) → ответ.

    Returns:
        {"task_id", "reply", "approval"} — approval=True: под ответом нужны кнопки утверждения.
    """
    router = router or _router()
    with session_module.SessionLocal() as db:
        task = AssistantTask(source=source, raw_text=text)
        db.add(task)
        db.commit()
        task_id = str(task.id)
    final = await _build(router).ainvoke({"task_id": task_id, "raw_text": text})
    return {"task_id": task_id, "reply": final["reply"], "approval": bool(final.get("approval"))}


async def handle_intent(intent: str, params: dict[str, Any], raw_text: str, source: str = "button") -> dict[str, Any]:
    """Готовое намерение без модели (кнопка «🔎 ниша») → план → утверждение, как у команды.

    Returns:
        {"task_id", "reply", "approval"}.
    """
    with session_module.SessionLocal() as db:
        task = AssistantTask(source=source, raw_text=raw_text, intent=intent, params=params)
        db.add(task)
        db.commit()
        task_id = str(task.id)
    final = await _build(router=None).ainvoke({"task_id": task_id, "raw_text": raw_text, "preset": True,
                                                "intent": intent, "params": params})
    return {"task_id": task_id, "reply": final["reply"], "approval": bool(final.get("approval"))}


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


async def approve(task_id: str) -> dict[str, str]:
    """«Утверждаю» под конкретным планом → выполнить его.

    Returns:
        {"reply"} — итог или почему не выполнено (уже сделано, отменено, устарело).
    """
    with session_module.SessionLocal() as db:
        t = db.get(AssistantTask, uuid.UUID(task_id))
        if t is None or t.status != "waiting_approval":
            return {"reply": "Этот план уже выполнен или отменён."}
        if datetime.now(timezone.utc) - _aware(t.created_at) > APPROVAL_TTL:
            t.status, t.reply = "cancelled", "план устарел"
            db.commit()
            return {"reply": "План устарел (больше 30 минут) — скажите команду заново."}
        t.status = "running"   # сразу: второе нажатие кнопки уже не пройдёт
        db.commit()
        state = {"task_id": task_id, "raw_text": t.raw_text, "approved": True, "intent": t.intent,
                 "params": t.params, "plan": t.plan}
    nodes.log_step(task_id, "approve", output={"approved_by": "mikhail"})
    final = await _build(router=_router()).ainvoke(state)
    return {"reply": final["reply"]}


def cancel(task_id: str) -> str:
    """«Отмена» под планом."""
    with session_module.SessionLocal() as db:
        t = db.get(AssistantTask, uuid.UUID(task_id))
        if t is None or t.status != "waiting_approval":
            return "Этот план уже выполнен или отменён."
        t.status = "cancelled"
        db.commit()
    nodes.log_step(task_id, "cancel")
    return "Отменил, ничего не запускал."
