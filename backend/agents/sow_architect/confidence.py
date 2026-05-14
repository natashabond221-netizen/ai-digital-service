"""Расчёт computed_confidence_score для SoW-Architect (Sprint 6).

Детерминированная метрика качества готового SowDraft. Не путать с
`llm_self_confidence` — то самооценка модели (она может быть оптимистичной).

Формула:
    score = 0.4 * completeness
          + 0.3 * specificity
          + 0.3 * pain_coverage

Если итог < `settings.sow_architect_min_confidence` → runner.py
выставляет `requires_human_review=True` и карточка в Inbox
подсвечивается красным.

Компоненты документированы в `_completeness()`, `_specificity()`,
`_pain_coverage()` ниже.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.agents.sow_architect.schema import SowDraft


# Веса компонент в итоговом score (сумма = 1.0).
WEIGHT_COMPLETENESS = 0.4
WEIGHT_SPECIFICITY = 0.3
WEIGHT_PAIN_COVERAGE = 0.3

# Минимальная длина summary, чтобы считать его «заполненным» (из Pydantic-схемы).
MIN_SUMMARY_LEN = 50

# Маркер «принципа минимализма» — если встречается в summary, специфика
# проседает (LLM не смогла описать боль клиента конкретно).
PLACEHOLDER_MARKER = "требует уточнения"

# Минимум полезных слов в боли, чтобы засчитать matched (длинные «менеджер»,
# «заявка» и т.п.). Короткие слова — союзы и предлоги — фильтруем.
MIN_PAIN_TOKEN_LEN = 4

# Стоп-слова (нерелевантные для поиска боли в архитектуре).
PAIN_STOPWORDS = frozenset({
    "ведём", "ведут", "вручную", "тратят", "тратит", "уйдёт", "ушло",
    "более", "менее", "около", "примерно",
    "которые", "которая", "который", "которых",
    "сейчас", "очень", "сильно", "часто", "иногда",
    "наши", "ваши", "свои", "этот", "этого",
})


# ─────────────────────────────────────────────────────────────────────
# Компоненты score
# ─────────────────────────────────────────────────────────────────────


def _completeness(draft: "SowDraft") -> float:
    """Доля «значимых» полей в SowDraft.

    Считаем 8 чек-боксов (по 1 баллу) + 2 бонуса (по 0.5).
    Нормализуем на 8.0 (бонусы могут довести до 1.125 — кэпом до 1.0).
    """
    score = 0.0

    # 1. summary заполнен (Pydantic требует ≥50, но проверим явно).
    if len(draft.summary or "") >= MIN_SUMMARY_LEN:
        score += 1.0

    # 2. solution_architecture ≥ 2 агентов.
    n_agents = len(draft.solution_architecture)
    if n_agents >= 2:
        score += 1.0
        if n_agents >= 3:
            score += 0.5  # бонус за насыщенную архитектуру

    # 3. У всех агентов заполнен tools (хотя бы один инструмент).
    if draft.solution_architecture and all(
        agent.tools for agent in draft.solution_architecture
    ):
        score += 1.0

    # 4. stages ≥ 2 этапов.
    n_stages = len(draft.stages)
    if n_stages >= 2:
        score += 1.0
        if n_stages >= 3:
            score += 0.5

    # 5. assumptions непустой.
    if draft.assumptions:
        score += 1.0

    # 6. out_of_scope непустой (юридически важно).
    if draft.out_of_scope:
        score += 1.0

    # 7. next_steps ≥ 2 шагов.
    if len(draft.next_steps) >= 2:
        score += 1.0

    # 8. Если LLM указала confidence < 1.0 — должна быть critique.
    if draft.llm_self_confidence < 1.0 and draft.llm_self_critique.strip():
        score += 1.0
    elif draft.llm_self_confidence >= 1.0:
        # LLM уверена на 100% — critique не обязательна.
        score += 1.0

    # Нормализация: максимум при всех чек-боксах + бонусах = 9.0,
    # но базовая шкала на 8.0, всё что выше — это «отлично».
    return min(score / 8.0, 1.0)


def _specificity(
    draft: "SowDraft",
    company_name: str,
    fio_director: str | None,
) -> float:
    """Конкретика про клиента: имя компании, ФИО, отсутствие placeholder'ов.

    4 чек-бокса (по 0.25 балла, итого 0..1).
    """
    score = 0.0
    summary_lower = (draft.summary or "").lower()
    arch_text = " ".join(
        f"{a.name} {a.role} {' '.join(a.outputs)}"
        for a in draft.solution_architecture
    ).lower()

    # 1. Название компании упомянуто в summary.
    # Сравниваем без ОПФ — «ООО «Тест-Авто»» → «тест-авто».
    company_core = _strip_opf(company_name).lower()
    if company_core and company_core in summary_lower:
        score += 0.25

    # 2. ФИО (Имя Отчество) упомянуто в next_steps[0] (по требованию промпта).
    # Если ФИО нет — считаем чекбокс выполненным «по умолчанию».
    if fio_director:
        parts = fio_director.split()
        # Берём «Имя Отчество», если ФИО состоит из 3 слов.
        if len(parts) >= 3:
            name_patronymic = f"{parts[1]} {parts[2]}".lower()
            first_step_lower = (draft.next_steps[0] if draft.next_steps else "").lower()
            if name_patronymic in first_step_lower:
                score += 0.25
        else:
            # ФИО неполное (только ИП?) — не штрафуем.
            score += 0.25
    else:
        score += 0.25  # ФИО неизвестно — чекбокс «по умолчанию» закрыт

    # 3. Нет «Требует уточнения» в summary (в других секциях — допустимо).
    if PLACEHOLDER_MARKER not in summary_lower:
        score += 0.25

    # 4. Архитектура ссылается на клиента: имя компании ИЛИ name пакета.
    package_name_lower = (draft.pricing.package_name or "").lower()
    if (
        (company_core and company_core in arch_text)
        or (package_name_lower and package_name_lower in arch_text)
    ):
        score += 0.25

    return min(score, 1.0)


def _pain_coverage(
    draft: "SowDraft",
    key_pains: list[str],
) -> float:
    """Доля болей из Briefer, упомянутых в summary или solution_architecture.

    Алгоритм: для каждой боли извлекаем ключевые токены (длинные слова
    кроме стоп-слов) и проверяем — упоминается ли хотя бы один в тексте
    решения. Если да — боль «покрыта».

    Edge case: пустой key_pains → возвращаем 0.5 (neutral), чтобы не
    штрафовать SoW для лидов без явных болей в Briefer.
    """
    if not key_pains:
        return 0.5

    haystack = (draft.summary or "").lower() + " " + " ".join(
        f"{a.name} {a.role} {' '.join(a.outputs)} {' '.join(a.tools)}"
        for a in draft.solution_architecture
    ).lower()

    matched = 0
    for pain in key_pains:
        tokens = _pain_tokens(pain)
        if not tokens:
            # Боль из одних стоп-слов — считаем покрытой (нечего матчить).
            matched += 1
            continue
        if any(t in haystack for t in tokens):
            matched += 1

    return matched / len(key_pains)


# ─────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────


# ОПФ-префиксы, которые отбрасываем при поиске имени компании.
_OPF_PATTERN = re.compile(
    r"^(ООО|ОАО|АО|ЗАО|ПАО|ИП|НКО|ТСЖ|ФГУП|ГУП|МУП)\s*[«\"']?",
    flags=re.IGNORECASE,
)


def _strip_opf(name: str) -> str:
    """Убирает ОПФ и кавычки из названия: «ООО «Тест-Авто»» → «Тест-Авто».

    Используется для нечёткого поиска названия в тексте — LLM может
    написать просто «Тест-Авто» без «ООО».
    """
    if not name:
        return ""
    stripped = _OPF_PATTERN.sub("", name.strip()).strip()
    # Убираем закрывающие кавычки и точки.
    stripped = stripped.strip("»\"'. ")
    return stripped


def _pain_tokens(pain: str) -> list[str]:
    """Извлекает значимые токены из формулировки боли.

    «Менеджер >30 мин на ввод в CRM» → ["менеджер", "ввод"]
    «Заявки теряются в WhatsApp»     → ["заявки", "теряются", "whatsapp"]

    Фильтрация:
      - lowercase;
      - удаляем символы кроме букв/цифр (≥4 символов);
      - выбрасываем стоп-слова PAIN_STOPWORDS.
    """
    # Извлекаем слова — кириллица + латиница + цифры.
    raw_tokens = re.findall(r"[а-яёa-z0-9]+", pain.lower())
    return [
        t for t in raw_tokens
        if len(t) >= MIN_PAIN_TOKEN_LEN and t not in PAIN_STOPWORDS
    ]


# ─────────────────────────────────────────────────────────────────────
# Публичная функция
# ─────────────────────────────────────────────────────────────────────


def compute_confidence(
    draft: "SowDraft",
    key_pains: list[str],
    company_name: str,
    fio_director: str | None,
) -> float:
    """Считает computed_confidence_score 0..1 для готового SowDraft.

    Args:
        draft: финальный SowDraft (после инжекта pricing/sla).
        key_pains: список болей из briefer_verdict.key_pains.
        company_name: lead.name (с ОПФ и кавычками — нормализуем внутри).
        fio_director: lead.fio_director или None.

    Returns:
        Float [0.0, 1.0] — взвешенная сумма трёх компонент.
    """
    c = _completeness(draft)
    s = _specificity(draft, company_name, fio_director)
    p = _pain_coverage(draft, key_pains)

    score = (
        WEIGHT_COMPLETENESS * c
        + WEIGHT_SPECIFICITY * s
        + WEIGHT_PAIN_COVERAGE * p
    )
    return min(max(score, 0.0), 1.0)
