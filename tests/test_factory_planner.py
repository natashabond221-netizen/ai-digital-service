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
