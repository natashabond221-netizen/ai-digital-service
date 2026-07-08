"""Узлы графа Сценариста: write_scripts (валидация-retry ×3) → persist.

Режиссёр-паттерн: фатал после MAX_RETRIES (сценарий — ядро). _strip_json —
локальная копия (агенты не импортируют друг у друга утилиты).
"""
from __future__ import annotations

import json

from loguru import logger

from backend.agents.content.factory.screenwriter_prompts import (
    SCREENWRITER_SYSTEM_PROMPT, build_screenwriter_prompt, build_script_retry_feedback,
)
from backend.agents.content.factory.screenwriter_state import ScreenwriterState
from backend.agents.content.factory.script_schemas import Script
from backend.agents.content.factory.script_validation import validate_script

MAX_SCRIPT_RETRIES = 3


def _strip_json(raw: str) -> str:
    """Убирает markdown-обёртку ```json ... ``` из ответа LLM.

    Args:
        raw: сырой ответ LLM.

    Returns:
        Строка, готовая к json.loads.
    """
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("```", 2)[1] if "```" in raw[3:] else raw[3:]
        if raw.startswith("json"):
            raw = raw[4:]
    return raw.strip("` \n")


def _parse_three(raw: str) -> list[Script]:
    """Парсит JSON-массив из 3 Script.

    Args:
        raw: сырой JSON-ответ.

    Returns:
        Список из 3 Script.

    Raises:
        Exception: невалидный JSON/схема — повод для retry.
    """
    data = json.loads(_strip_json(raw))
    return [Script(**item) for item in data]


async def write_scripts_node(state: ScreenwriterState, *, router) -> dict:
    """Генерит 3 варианта Script с валидацией-retry (до 3 попыток).

    Args:
        state: стейт графа (mode, topic, aspect_ratio, icp_pain).
        router: LLM-роутер с acomplete.

    Returns:
        dict с ключом ``scripts`` (список из 3 Script).

    Raises:
        ValueError: если за MAX_SCRIPT_RETRIES не получено 3 валидных Script.
    """
    base = build_screenwriter_prompt(
        state["mode"], state["topic"], state["aspect_ratio"], state["icp_pain"],
    )
    last_errors: list[str] = []
    for attempt in range(1, MAX_SCRIPT_RETRIES + 1):
        prompt = base if not last_errors else base + "\n\n" + build_script_retry_feedback(last_errors)
        raw = await router.acomplete(
            prompt=prompt, system_prompt=SCREENWRITER_SYSTEM_PROMPT,
            task_type="content", raise_on_exhausted=True, max_tokens=4000,
        )
        try:
            scripts = _parse_three(raw)
        except Exception as e:  # noqa: BLE001 — невалидный JSON = ещё попытка
            last_errors = [f"невалидный JSON-массив Script: {e}"]
            logger.warning("screenwriter attempt {} parse failed: {}", attempt, e)
            continue
        if len(scripts) != 3:
            last_errors = [f"ожидалось 3 варианта, получено {len(scripts)}"]
            continue
        all_errors: list[str] = []
        for i, s in enumerate(scripts):
            all_errors += [f"вариант {i}: {e}" for e in validate_script(s)]
        if not all_errors:
            logger.info("screenwriter ok on attempt {}", attempt)
            return {"scripts": scripts}
        last_errors = all_errors
        logger.warning("screenwriter attempt {} invalid: {}", attempt, all_errors)
    raise ValueError(
        f"Сценарист не выдал 3 валидных Script за {MAX_SCRIPT_RETRIES} попыток: {last_errors}"
    )
