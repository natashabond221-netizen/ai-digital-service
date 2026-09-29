"""Узлы агента-конкурсника: запрос к LLM, разбор JSON, переспрос по браку.

Роутер приходит keyword-only параметром — так узел мокается в тестах, как
song_lyrics_node (см. tests/test_studio_api.py).

Разбор JSON ручной, с очисткой markdown-обёртки: `response_format` на проде
недоступен (ProxyAPI, нативный Anthropic), и модель регулярно заворачивает
ответ в ```json. Падение разбора — не исключение наружу, а ошибка в списке
для переспроса: у нас три попытки, и первая часто спасается второй.
"""
from __future__ import annotations

import json
import re

from loguru import logger
from pydantic import ValidationError

from backend.agents.contest.config import ContestConfig, load_contest_config
from backend.agents.contest.prompts import (SYSTEM, build_program_prompt,
                                            build_retry_prompt)
from backend.agents.contest.schemas import ContestProgram
from backend.agents.contest.validation import validate_program

# Сколько раз переспрашивать по браку. Три попытки, как у размера песни
# (METER_RETRIES): первая ловит формат, вторая — шаблонность, третья
# страхует. Больше не имеет смысла — модель начинает ходить по кругу.
MAX_RETRIES = 3

# Длинный структурированный JSON через прокси идёт заметно дольше коротких
# реплик: дефолтные 30 с роутера рвут ответ на середине (та же причина, что
# у song_agent с его timeout_s=90).
#
# ⚠ Прод 28.09: на 8 конкурсах ответ обрывался на середине, JSON не
# разбирался, три попытки подряд давали брак — «не удалось собрать
# программу», при этом ДЕНЬГИ за все три списывались. Причина была не в
# таймауте, а в потолке токенов: жёсткие 4000 хватало на 5 конкурсов
# (~3400), но не на 8 (~5300). Потолок обязан расти вместе с заказом,
# иначе верхняя граница выбора (MAX_SLOTS=8) не работает в принципе.
BASE_TOKENS = 700          # шапка: event_summary, total_minutes, warnings
TOKENS_PER_CONTEST = 750   # замер по живым ответам, с запасом на длинные подводки
MAX_TOKENS_CAP = 12000     # предохранитель от опечатки в count

# Время тоже растёт: больше конкурсов — дольше ответ. 90 с хватало на 5,
# на 8 впритык. Считаем от объёма, с тем же потолком по здравому смыслу.
BASE_TIMEOUT_S = 60.0
TIMEOUT_PER_CONTEST_S = 12.0
MAX_TIMEOUT_S = 240.0


def budget_for(count: int) -> tuple[int, float]:
    """Считает потолок токенов и таймаут под заказанное число конкурсов.

    Args:
        count: сколько конкурсов просят.

    Returns:
        Кортеж (max_tokens, timeout_s).
    """
    tokens = min(BASE_TOKENS + TOKENS_PER_CONTEST * max(count, 1),
                 MAX_TOKENS_CAP)
    timeout = min(BASE_TIMEOUT_S + TIMEOUT_PER_CONTEST_S * max(count, 1),
                  MAX_TIMEOUT_S)
    return tokens, timeout

_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


def strip_fence(raw: str) -> str:
    """Снимает markdown-обёртку ```json вокруг ответа модели.

    Args:
        raw: сырой ответ LLM.

    Returns:
        Текст без обёртки.
    """
    text = (raw or "").strip()
    text = _FENCE.sub("", text)
    # Модель иногда добавляет фразу до JSON («Вот программа:»). Берём от
    # первой фигурной скобки до последней — внутри JSON скобки сбалансированы.
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if 0 <= start < end else text


def looks_truncated(raw: str) -> bool:
    """Похож ли ответ на оборванный по лимиту токенов.

    Признак — незакрытые скобки: модель писала JSON и упёрлась в потолок
    на середине. Отличать это от прочего брака важно, потому что
    переспрашивать бессмысленно — второй раз упрётся так же, а деньги
    спишутся (прод 28.09: три попытки подряд на 8 конкурсах).

    Args:
        raw: сырой ответ LLM.

    Returns:
        True, если ответ выглядит оборванным.
    """
    text = strip_fence(raw).strip()
    if not text:
        return False
    # Считаем скобки вне строковых литералов — грубо, но для диагностики
    # достаточно: внутри значений фигурные скобки почти не встречаются.
    if not text.endswith("}"):
        return True
    return text.count("{") != text.count("}")


def parse_program(raw: str) -> tuple[ContestProgram | None, list[str]]:
    """Разбирает ответ модели в ContestProgram.

    Args:
        raw: сырой ответ LLM.

    Returns:
        Кортеж (программа или None, список ошибок разбора).
    """
    text = strip_fence(raw)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        return None, [f"ответ не разобрался как JSON: {e}"]
    if not isinstance(data, dict):
        return None, ["ожидался JSON-объект, пришло другое"]
    try:
        return ContestProgram(**data), []
    except ValidationError as e:
        return None, [f"JSON не подошёл под схему: {e.error_count()} ошибок; "
                      f"первая: {e.errors()[0].get('msg', '')}"]


async def build_program_node(brief: dict, *, router,
                             cfg: ContestConfig | None = None,
                             count: int = 5) -> dict:
    """Собирает блок конкурсов: запрос, разбор, переспрос по браку.

    Цикл не «пока не получится», а ограниченный: после MAX_RETRIES отдаём
    лучшее, что есть, вместе с непрошедшими претензиями. Ведущему полезнее
    блок с пометкой «проверь конкурс 3», чем пустой экран.

    Args:
        brief: бриф вечера.
        router: LLM-роутер (инжектится, чтобы мокался в тестах).
        cfg: конфиг знания о ремесле (None → загрузить с диска).
        count: сколько конкурсов просить.

    Returns:
        {"program": dict | None, "errors": list[str], "attempts": int}.

    Raises:
        LLMChainExhaustedError: цепочка моделей недоступна (пробрасывается
            из роутера, чтобы API отдал 503, а не пустой блок).
    """
    cfg = cfg or load_contest_config()
    banned = cfg.craft.banned
    prompt = build_program_prompt(brief, cfg, count=count)
    max_tokens, timeout_s = budget_for(count)
    logger.info("конкурсы: заказано {}, бюджет {} токенов / {:.0f} с",
                count, max_tokens, timeout_s)

    best: ContestProgram | None = None
    best_errors: list[str] = ["ни одной попытки не сделано"]
    raw = ""

    for attempt in range(1, MAX_RETRIES + 1):
        logger.info("конкурсы: попытка {} из {}, повод={}",
                    attempt, MAX_RETRIES, brief.get("event"))
        raw = await router.acomplete(
            prompt=prompt, system_prompt=SYSTEM, task_type="content",
            raise_on_exhausted=True, max_tokens=max_tokens,
            timeout_s=timeout_s,
        )
        if looks_truncated(raw):
            # Потолок токенов, а не качество: следующая попытка упрётся в
            # тот же предел и спишет деньги впустую.
            logger.error(
                "конкурсы: ответ оборван на попытке {} — не хватило потолка "
                "{} токенов на {} конкурсов", attempt, max_tokens, count)
            return {"program": best.model_dump() if best else None,
                    "errors": [
                        f"Модель не уместила {count} конкурсов в ответ. "
                        "Попробуйте заказать меньше — или напишите нам, "
                        "мы поднимем лимит."],
                    "attempts": attempt}

        program, errors = parse_program(raw)
        if program is not None:
            errors = validate_program(program, banned=banned)
            if not errors:
                logger.info("конкурсы: блок собран с попытки {}", attempt)
                return {"program": program.model_dump(), "errors": [],
                        "attempts": attempt}
            # Держим лучшую версию: вдруг следующая попытка окажется хуже.
            if best is None or len(errors) < len(best_errors):
                best, best_errors = program, errors
        else:
            if best is None:
                best_errors = errors

        logger.warning("конкурсы: брак на попытке {}: {}", attempt,
                       "; ".join(errors[:3]))
        prompt = build_retry_prompt(raw, errors)

    return {"program": best.model_dump() if best else None,
            "errors": best_errors, "attempts": MAX_RETRIES}
