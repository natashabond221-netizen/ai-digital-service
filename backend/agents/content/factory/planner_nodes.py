"""Узлы графа Планёра: load_feedback → plan_week → persist_plan.

plan_week фатален при падении LLM (план — ядро). load_feedback graceful
(нет истории → пустая сводка). persist_plan пишет темы в content_plan.
"""
from __future__ import annotations

import re
import uuid

from loguru import logger
from sqlalchemy import select

from backend.agents.content.factory.planner_prompts import (
    PLANNER_SYSTEM_PROMPT, build_planner_prompt,
)
from backend.agents.content.factory.planner_state import PlannerState
from backend.db.models import ContentFeedback, ContentPlan
from backend.db.session import get_session


def _parse_topics(raw: str) -> list[str]:
    """Парсит нумерованный список тем из ответа LLM.

    Args:
        raw: сырой текст ответа (нумерованные строки).

    Returns:
        Список тем без нумерации и пустых строк.
    """
    topics: list[str] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        line = re.sub(r"^\s*\d+[\.\)]\s*", "", line)  # "1. " / "2) "
        line = line.lstrip("-•* ").strip()
        if line:
            topics.append(line)
    return topics


def load_feedback_node(state: PlannerState, *, session_factory=get_session) -> dict:
    """Собирает сводку удачных тем ниши из content_feedback. Graceful."""
    try:
        with session_factory() as s:
            rows = s.execute(
                select(ContentFeedback.topic)
                .where(ContentFeedback.niche == state["niche"])
                .where(ContentFeedback.verdict == "зашло")
            ).scalars().all()
        summary = ", ".join(rows)
    except Exception as e:  # noqa: BLE001 — graceful по дизайну
        logger.warning("planner load_feedback failed: {}", e)
        errors = list(state["errors"])
        errors.append(f"load_feedback: {e}")
        return {"feedback_summary": "", "errors": errors}
    return {"feedback_summary": summary}


async def plan_week_node(state: PlannerState, *, router) -> dict:
    """Генерит темы-рутины ниши. ФАТАЛЬНО при падении LLM (план — ядро)."""
    prompt = build_planner_prompt(state["niche"], state["feedback_summary"])
    raw = await router.acomplete(
        prompt=prompt, system_prompt=PLANNER_SYSTEM_PROMPT,
        task_type="content", raise_on_exhausted=True,
    )
    topics = _parse_topics(raw)
    logger.info("planner plan_week: niche={} topics={}", state["niche"], len(topics))
    return {"topics": topics}


def persist_plan_node(state: PlannerState, *, session_factory=get_session) -> dict:
    """Пишет темы в content_plan (status=planned), возвращает plan_ids."""
    ids: list[str] = []
    with session_factory() as s:
        for topic in state["topics"]:
            row = ContentPlan(niche=state["niche"], topic=topic, status="planned")
            row.id = uuid.uuid4()
            s.add(row)
            ids.append(str(row.id))
        s.commit()
    logger.info("planner persist_plan: saved {} topics", len(ids))
    return {"plan_ids": ids}
