"""Состояние графа ассистента (спека 2026-11-13 §3)."""
from __future__ import annotations

from typing import Any, TypedDict


class AssistantState(TypedDict, total=False):
    """Одна команда Михаила от фразы до ответа.

    Attributes:
        task_id: assistant_tasks.id — к нему пишутся шаги журнала.
        raw_text: распознанный голос или текст.
        approved: True — вход после «утверждаю»: сразу execute по сохранённому плану.
        preset: True — намерение уже известно (кнопка «🔎 ниша»): сразу plan, без модели.
        intent: find_companies | research | report | queue | question | niche_research | calls | call_result | voice |
            unknown.
        params: поля намерения от модели (проверяет и дополняет код).
        question: что переспросить у Михаила (один вопрос).
        plan: шаги {tool, args, needs_approval, est_usd}.
        results: ответы инструментов по шагам плана.
        reply: текст ответа в Telegram.
        approval: ответ ждёт кнопки «Утверждаю».
        failed: команда не выполнена (reply объясняет почему).
    """

    task_id: str
    raw_text: str
    approved: bool
    preset: bool
    intent: str
    params: dict[str, Any]
    question: str | None
    plan: list[dict[str, Any]]
    results: list[dict[str, Any]]
    reply: str
    approval: bool
    failed: bool
