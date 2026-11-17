"""Экран вкладки «🤖 Ассистент»: живого прогона панели нет — функцию вырезаем из
streamlit_app.py через ast и гоняем в AppTest с подменой _api_get/_api_post.
"""
from __future__ import annotations

import ast
from pathlib import Path

from streamlit.testing.v1 import AppTest

SRC = Path(__file__).resolve().parents[1] / "frontend" / "streamlit_app.py"

TASKS = {"items": [
    {"id": "t1", "created_at": "2026-11-17T09:00:00+00:00", "raw_text": "найди 10 мебельных в Казани",
     "status": "waiting_approval", "reply": None, "cost_usd": 0.4,
     "plan": [{"tool": "maps_search", "args": {"niche": "мебель"}, "est_usd": 0.4}]},
    {"id": "t2", "created_at": "2026-11-17T08:00:00+00:00", "raw_text": "что за вчера",
     "status": "done", "reply": "Вчера 3 разбора", "cost_usd": None, "plan": []},
]}
STEPS = {"steps": [{"n": 1, "node": "understand", "input": {"text": "что за вчера"}, "reasoning": "отчёт",
                    "tool_call": None, "output": {"intent": "report"}, "error": None, "ms": 900, "cost_usd": None}]}
COSTS = {"day": {"voice": 0.004, "runner": 0.5, "apify": 0, "voice_chars": 120},
         "month": {"voice": 0.01, "runner": 2.0, "apify": 0.3, "voice_chars": 400}}


def _script() -> str:
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    funcs = {n.name: ast.get_source_segment(SRC.read_text(encoding="utf-8"), n)
             for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ("render_assistant", "_msk")}
    return f'''
import httpx, pandas as pd, streamlit as st
from datetime import datetime
from zoneinfo import ZoneInfo
TASKS, STEPS, COSTS = {TASKS!r}, {STEPS!r}, {COSTS!r}
POSTED = st.session_state.setdefault("posted", [])
def _api_get(path, params=None):
    if path.endswith("/costs"):
        return COSTS
    if path.endswith("/tasks"):
        return TASKS
    return STEPS
_api_get.clear = lambda: None
def _api_post(path, body, timeout=None):
    POSTED.append(path)
    return {{"reply": "запустил"}}
{funcs["_msk"]}
{funcs["render_assistant"]}
render_assistant()
'''


def test_экран_ждут_подтверждения_расходы_лента():
    at = AppTest.from_string(_script()).run()
    assert not at.exception
    md = " ".join(m.value for m in at.markdown)
    assert "Ждут подтверждения: 1" in md and "найди 10 мебельных" in md
    assert [b.label for b in at.button] == ["✅ Утверждаю", "✖️ Отмена"]
    assert len(at.expander) == 2 and "Вчера 3 разбора" in md
    assert at.dataframe[0].value.shape[0] == 4     # голос, исполнитель, Apify, знаки голоса


def test_кнопка_утверждаю_зовёт_ту_же_ручку():
    at = AppTest.from_string(_script()).run()
    at.button[0].click().run()
    assert at.session_state["posted"] == ["/leads/assistant/tasks/t1/approve"]
    assert at.success[0].value == "запустил"
