"""Tests for content factory planner state and prompts."""
from backend.agents.content.factory.planner_prompts import (
    build_planner_prompt, PLANNER_SYSTEM_PROMPT,
)


def test_planner_prompt_mentions_niche_and_routines():
    p = build_planner_prompt("sto", feedback_summary="зашло: агент-напоминалка")
    assert "sto" in p
    assert "рутин" in p.lower()  # план по рутинам ниши
    assert "зашло: агент-напоминалка" in p  # фидбэк вплетён


def test_planner_prompt_empty_feedback_ok():
    p = build_planner_prompt("legal", feedback_summary="")
    assert "legal" in p
    assert isinstance(PLANNER_SYSTEM_PROMPT, str) and PLANNER_SYSTEM_PROMPT


# --- узлы Планёра ---
import asyncio
from unittest.mock import AsyncMock, MagicMock
from backend.agents.content.factory import planner_nodes as pn


def _factory_rows(rows):
    """Фабрика сессии: execute().scalars().all() → rows; add/commit — заглушки."""
    def _f():
        s = MagicMock()
        s.execute.return_value.scalars.return_value.all.return_value = rows
        cm = MagicMock()
        cm.__enter__.return_value = s
        cm.__exit__.return_value = None
        return cm
    return _f


def _pstate(**over):
    base = dict(niche="sto", feedback_summary="", topics=[], plan_ids=[], errors=[])
    base.update(over)
    return base


def test_parse_topics_numbered_list():
    raw = "1. Напоминание о ТО\n2. Учёт остатков\n3. Генерация актов"
    assert pn._parse_topics(raw) == [
        "Напоминание о ТО", "Учёт остатков", "Генерация актов"]


def test_plan_week_fills_topics():
    router = AsyncMock()
    router.acomplete.return_value = "1. Напоминание о ТО\n2. Учёт остатков"
    out = asyncio.run(pn.plan_week_node(_pstate(), router=router))
    assert out["topics"] == ["Напоминание о ТО", "Учёт остатков"]


def test_plan_week_fatal_on_llm_failure():
    from backend.core.llm_router import LLMChainExhaustedError
    router = AsyncMock()
    router.acomplete.side_effect = LLMChainExhaustedError(
        task_type="content", last_error="down")
    import pytest
    with pytest.raises(LLMChainExhaustedError):
        asyncio.run(pn.plan_week_node(_pstate(), router=router))


def test_load_feedback_graceful_on_db_error():
    def _boom():
        raise RuntimeError("db down")
    out = pn.load_feedback_node(_pstate(), session_factory=_boom)
    assert out["feedback_summary"] == ""  # graceful
    assert out.get("errors") and any("load_feedback" in e for e in out["errors"])


def test_persist_plan_writes_rows_and_returns_ids():
    out = pn.persist_plan_node(
        _pstate(topics=["A", "B"]), session_factory=_factory_rows([]))
    assert len(out["plan_ids"]) == 2


# --- сборка графа Планёра ---
from backend.agents.content.factory import planner_graph


def test_planner_run_end_to_end():
    router = AsyncMock()
    router.acomplete.return_value = "1. Напоминание о ТО\n2. Учёт остатков"
    out = asyncio.run(planner_graph.run(
        niche="sto", router=router, session_factory=_factory_rows([])))
    assert out["niche"] == "sto"
    assert out["topics"] == ["Напоминание о ТО", "Учёт остатков"]
    assert len(out["plan_ids"]) == 2
