"""Узел агента поздравлений: запрос, разбор JSON, переспрос по браку.

Устройство такое же, как у конкурсов (`nodes.py`): роутер инжектится
keyword-only, разбор JSON ручной с очисткой markdown-обёртки, три попытки,
после которых отдаётся лучшее с пометками, а не пустой экран.
"""
from __future__ import annotations

import json

from loguru import logger
from pydantic import ValidationError

from backend.agents.contest.config import ContestConfig, load_contest_config
from backend.agents.contest.nodes import looks_truncated, strip_fence
from backend.agents.contest.schemas import ToastBlock
from backend.agents.contest.toast_prompts import (SYSTEM, build_toast_prompt)
from backend.agents.contest.prompts import build_retry_prompt
from backend.agents.contest.toast_validation import validate_toasts

MAX_RETRIES = 3

# Та же грабля, что у конкурсов (прод 28.09): жёсткий потолок токенов не
# вмещал большой заказ, ответ обрывался, три попытки списывали деньги
# впустую. Бюджет растёт вместе с числом поздравлений.
BASE_TOKENS = 600
TOKENS_PER_TOAST = 420     # подводка короче конкурса: нет правил и реквизита
MAX_TOKENS_CAP = 10000

BASE_TIMEOUT_S = 60.0
TIMEOUT_PER_TOAST_S = 8.0
MAX_TIMEOUT_S = 240.0


def budget_for(count: int) -> tuple[int, float]:
    """Считает потолок токенов и таймаут под заказанное число поздравлений.

    Args:
        count: сколько поздравлений просят.

    Returns:
        Кортеж (max_tokens, timeout_s).
    """
    tokens = min(BASE_TOKENS + TOKENS_PER_TOAST * max(count, 1), MAX_TOKENS_CAP)
    timeout = min(BASE_TIMEOUT_S + TIMEOUT_PER_TOAST_S * max(count, 1),
                  MAX_TIMEOUT_S)
    return tokens, timeout


def parse_block(raw: str) -> tuple[ToastBlock | None, list[str]]:
    """Разбирает ответ модели в ToastBlock.

    Args:
        raw: сырой ответ LLM.

    Returns:
        Кортеж (блок или None, список ошибок разбора).
    """
    text = strip_fence(raw)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        return None, [f"ответ не разобрался как JSON: {e}"]
    if not isinstance(data, dict):
        return None, ["ожидался JSON-объект, пришло другое"]
    try:
        return ToastBlock(**data), []
    except ValidationError as e:
        return None, [f"JSON не подошёл под схему: {e.error_count()} ошибок; "
                      f"первая: {e.errors()[0].get('msg', '')}"]


async def build_toasts_node(brief: dict, *, router,
                            cfg: ContestConfig | None = None,
                            count: int = 8) -> dict:
    """Собирает блок поздравлений: запрос, разбор, переспрос по браку.

    Args:
        brief: бриф вечера.
        router: LLM-роутер (инжектится, чтобы мокался в тестах).
        cfg: конфиг знания о ремесле (None → загрузить с диска).
        count: сколько поздравлений просить.

    Returns:
        {"block": dict | None, "errors": list[str], "attempts": int}.

    Raises:
        LLMChainExhaustedError: цепочка моделей недоступна.
    """
    cfg = cfg or load_contest_config()
    banned = cfg.toasts.banned
    prompt = build_toast_prompt(brief, cfg, count=count)
    max_tokens, timeout_s = budget_for(count)
    logger.info("поздравления: заказано {}, бюджет {} токенов / {:.0f} с",
                count, max_tokens, timeout_s)

    best: ToastBlock | None = None
    best_errors: list[str] = ["ни одной попытки не сделано"]

    for attempt in range(1, MAX_RETRIES + 1):
        logger.info("поздравления: попытка {} из {}, повод={}",
                    attempt, MAX_RETRIES, brief.get("event"))
        raw = await router.acomplete(
            prompt=prompt, system_prompt=SYSTEM, task_type="content",
            raise_on_exhausted=True, max_tokens=max_tokens,
            timeout_s=timeout_s)

        if looks_truncated(raw):
            logger.error(
                "поздравления: ответ оборван на попытке {} — не хватило "
                "потолка {} токенов на {}", attempt, max_tokens, count)
            return {"block": best.model_dump() if best else None,
                    "errors": [
                        f"Модель не уместила {count} поздравлений в ответ. "
                        "Попробуйте заказать меньше."],
                    "attempts": attempt}

        block, errors = parse_block(raw)
        if block is not None:
            errors = validate_toasts(block, banned=banned)
            if not errors:
                logger.info("поздравления: блок собран с попытки {}", attempt)
                return {"block": block.model_dump(), "errors": [],
                        "attempts": attempt}
            if best is None or len(errors) < len(best_errors):
                best, best_errors = block, errors
        elif best is None:
            best_errors = errors

        logger.warning("поздравления: брак на попытке {}: {}", attempt,
                       "; ".join(errors[:3]))
        prompt = build_retry_prompt(raw, errors)

    return {"block": best.model_dump() if best else None,
            "errors": best_errors, "attempts": MAX_RETRIES}
