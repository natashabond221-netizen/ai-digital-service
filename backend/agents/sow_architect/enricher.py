"""Enricher для SoW-Architect (Sprint 6).

Детерминированно (без LLM) сканирует `lead.enrichment.outreach_log` и
`briefer_verdict.raw_answers` на упоминания внешних систем — и предлагает
соответствующие add-on'ы из pricing.yaml + список используемых систем
(`current_stack`).

Why детерминированный enricher вместо LLM-обнаружения:
  - LLM может выдумать «1С» там, где её нет (галлюцинация по контексту).
  - Add-on увеличивает цену — это юридическая фиксация в ТЗ, ошибка
    стоит репутации. Whitelist + регекс безопаснее.

Две публичные функции:
  - `suggest_addons(...)` — кандидаты на `addon_codes` в LLMSowOutput.
  - `detect_current_stack(...)` — что у клиента уже используется,
    для секции «Архитектура» (миграция / интеграция / параллельная работа).
"""
from __future__ import annotations

from collections import Counter
from typing import Any, TypedDict

from backend.config.pricing import get_pricing


class AddonSuggestion(TypedDict):
    """Один предложенный add-on. Не Pydantic — внутренний контракт
    между enricher и runner, в БД/PDF не сохраняется."""
    code: str
    name: str
    evidence: str
    source: str  # "outreach_log" | "briefer_answers"


# ─────────────────────────────────────────────────────────────────────
# Current stack: whitelist систем, которые упоминаем в ТЗ как
# существующий стек клиента (для process миграции/интеграции).
#
# Это НЕ add-on'ы — `current_stack` идёт в текст промпта Claude
# для контекста, а add-on'ы идут в `addon_codes` финального SoW.
#
# Формат: каноническое имя → список подстрок-триггеров (lowercase).
# ─────────────────────────────────────────────────────────────────────
STACK_TRIGGERS: dict[str, tuple[str, ...]] = {
    "Excel":      ("excel", "эксель", "эксел"),
    "Google Sheets": ("google sheets", "гугл-таблиц", "гугл табл", "google docs"),
    "1С":         ("1с", "1c", "одинэс"),
    "Bitrix24":   ("bitrix", "битрикс"),
    "amoCRM":     ("amocrm", "амоcrm", "амо crm"),
    "МойСклад":   ("мойсклад", "moysklad", "мой склад"),
    "WhatsApp":   ("whatsapp", "ватсап", "wa "),
    "Telegram":   ("telegram", "телеграм", "тг "),
    "Авито":      ("авито", "avito"),
    "Звонки":     ("звонк", "телефон", "phone"),
    "Сайт-форма": ("сайт-форм", "сайтформ", "форма на сайт", "site form"),
    "Диадок":     ("диадок", "diadoc"),
    "СБИС":       ("сбис", "sbis"),
    "Контур":     ("контур.диадок", "контур.фокус", "контур фокус"),
}


# ─────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────


def _extract_text_from_briefer(briefer_answers: dict[str, Any]) -> list[tuple[str, str]]:
    """Достаёт текстовые значения из ответов Briefer.

    Returns:
        Список [(field_name, value_text)], lowercased для поиска.
    """
    out: list[tuple[str, str]] = []
    for k, v in (briefer_answers or {}).items():
        if isinstance(v, str) and v.strip():
            out.append((k, v.strip().lower()))
        elif isinstance(v, list):
            # checkbox-multi: ["1С", "Excel"]
            joined = ", ".join(str(x) for x in v if x).strip().lower()
            if joined:
                out.append((k, joined))
    return out


def _extract_text_from_outreach(outreach_log: list[dict[str, Any]]) -> list[tuple[int, str]]:
    """Достаёт текст сообщений из outreach_log.

    Returns:
        Список [(index, text_lowercase)] в порядке прихода.
    """
    out: list[tuple[int, str]] = []
    for idx, msg in enumerate(outreach_log or []):
        text = msg.get("text") or msg.get("body") or ""
        if isinstance(text, str) and text.strip():
            out.append((idx, text.strip().lower()))
    return out


def _find_trigger_match(haystack: str, triggers: tuple[str, ...]) -> str | None:
    """Возвращает первую подстроку из triggers, найденную в haystack.

    Все подстроки и haystack — lowercase. Word-boundary НЕ требуем —
    «1с» внутри «1с учт» тоже считаем за совпадение (так пишут люди).
    """
    for t in triggers:
        if t in haystack:
            return t
    return None


def _quote_around(text: str, needle: str, radius: int = 60) -> str:
    """Возвращает короткую цитату ±radius символов вокруг needle.

    Использует ОРИГИНАЛЬНЫЙ регистр текста — для evidence важно,
    чтобы менеджер видел контекст как клиент написал.

    Returns:
        Цитата вида "...текст с upмином 1С УТ и нашего стека..."
        либо весь text, если он короче.
    """
    if len(text) <= radius * 2 + len(needle):
        return text.strip()

    low = text.lower()
    pos = low.find(needle.lower())
    if pos < 0:
        return text[:radius * 2].strip() + "..."

    start = max(0, pos - radius)
    end = min(len(text), pos + len(needle) + radius)
    snippet = text[start:end].strip()
    if start > 0:
        snippet = "..." + snippet
    if end < len(text):
        snippet = snippet + "..."
    return snippet


# ─────────────────────────────────────────────────────────────────────
# Публичные функции
# ─────────────────────────────────────────────────────────────────────


def suggest_addons(
    outreach_log: list[dict[str, Any]],
    briefer_answers: dict[str, Any],
) -> list[AddonSuggestion]:
    """Сканирует переписку и ответы Briefer на упоминания систем из
    pricing.yaml::addons[*].triggers.

    Args:
        outreach_log: lead.enrichment.outreach_log
        briefer_answers: lead.enrichment.briefer_verdict.raw_answers

    Returns:
        Список найденных совпадений. Без дублей (один code — одна запись).
        Порядок: сначала наиболее часто упомянутые.
    """
    pricing = get_pricing()

    # Соберём оригинальные тексты (не lowercase) для цитат + lowercase для поиска.
    raw_briefer: list[tuple[str, str, str]] = []  # (field, raw, lower)
    for k, v in (briefer_answers or {}).items():
        if isinstance(v, str) and v.strip():
            raw_briefer.append((k, v.strip(), v.strip().lower()))
        elif isinstance(v, list):
            joined = ", ".join(str(x) for x in v if x).strip()
            if joined:
                raw_briefer.append((k, joined, joined.lower()))

    raw_outreach: list[tuple[int, str, str]] = []  # (idx, raw, lower)
    for idx, msg in enumerate(outreach_log or []):
        text = msg.get("text") or msg.get("body") or ""
        if isinstance(text, str) and text.strip():
            raw_outreach.append((idx, text.strip(), text.strip().lower()))

    # code → (suggestion, n_matches). Берём ПЕРВОЕ найденное evidence и
    # копим счётчик для последующей сортировки.
    found: dict[str, tuple[AddonSuggestion, int]] = {}

    for addon in pricing.addons:
        triggers = tuple(t.lower() for t in addon.triggers)
        if not triggers:
            continue

        # 1) Сначала ищем в briefer_answers — это «свежие» ответы.
        for field, raw, low in raw_briefer:
            match = _find_trigger_match(low, triggers)
            if match is None:
                continue
            evidence = f"briefer.{field}: «{_quote_around(raw, match)}»"
            if addon.code in found:
                _, n = found[addon.code]
                found[addon.code] = (found[addon.code][0], n + 1)
            else:
                found[addon.code] = (
                    AddonSuggestion(
                        code=addon.code,
                        name=addon.name,
                        evidence=evidence,
                        source="briefer_answers",
                    ),
                    1,
                )

        # 2) Затем в outreach_log.
        for idx, raw, low in raw_outreach:
            match = _find_trigger_match(low, triggers)
            if match is None:
                continue
            evidence = f"outreach_log[{idx}]: «{_quote_around(raw, match)}»"
            if addon.code in found:
                _, n = found[addon.code]
                found[addon.code] = (found[addon.code][0], n + 1)
            else:
                found[addon.code] = (
                    AddonSuggestion(
                        code=addon.code,
                        name=addon.name,
                        evidence=evidence,
                        source="outreach_log",
                    ),
                    1,
                )

    # Сортируем по убыванию числа упоминаний; при равенстве — стабильно
    # (по порядку в pricing.yaml).
    ordered = sorted(found.values(), key=lambda x: -x[1])
    return [sug for sug, _ in ordered]


def detect_current_stack(
    briefer_answers: dict[str, Any],
    outreach_log: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Возвращает канонические имена систем, упоминания которых найдены.

    Используется в build_user_prompt → секция `current_stack`. Помогает
    Claude обосновать миграцию / интеграцию, а не «придумать» процесс.

    Args:
        briefer_answers: lead.enrichment.briefer_verdict.raw_answers
        outreach_log: lead.enrichment.outreach_log (опционально)

    Returns:
        Список канонических имён ["1С", "WhatsApp", ...]. Без дублей.
        Порядок: по количеству упоминаний (популярное первым).
    """
    haystacks: list[str] = []

    for _field, text in _extract_text_from_briefer(briefer_answers):
        haystacks.append(text)
    if outreach_log:
        for _idx, text in _extract_text_from_outreach(outreach_log):
            haystacks.append(text)

    counter: Counter[str] = Counter()
    for canonical, triggers in STACK_TRIGGERS.items():
        for hs in haystacks:
            for t in triggers:
                if t in hs:
                    counter[canonical] += 1
                    break  # одно совпадение на haystack — не задваиваем

    # Сортировка: чаще упомянутое — выше. При равенстве — стабильный порядок dict'а.
    return [name for name, _ in counter.most_common()]
