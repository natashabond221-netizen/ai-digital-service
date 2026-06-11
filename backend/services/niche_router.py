"""Детерминированный routing ОКВЭД + название компании → внутренний пакет.

Вынесено из `backend.agents.pain_mapper.prompts` в Sprint 10
(см. docs/superpowers/specs/2026-05-21-niche-routing-v10-design.md):
функция нужна не только промптам, и `prompts.py` уже распух.

Публичный API:
- `_classify(okved, name) -> NicheClassification` — pure, для тестов.
- `okved_to_package(okved, name=None, inn=None) -> str` — обёртка с
  записью решения в БД. Возвращает имя пакета. Ошибки записи в БД
  не валят функцию (best-effort telemetry).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from loguru import logger


VALID_PACKAGES = (
    "Авто-Сейлз",
    "Авто-Юрист",
    "Авто-Сервис",
    "Авто-Пилорама",
    "Авто-Бухгалтер",
    "Авто-Селлер",
    "Авто-Помощник",
)


@dataclass(frozen=True)
class NicheClassification:
    """Результат routing'а.

    Attributes:
        package: Внутреннее имя пакета (один из `VALID_PACKAGES`).
        routing_path: Какой шаг сработал. Один из:
            `exact_70_22_legal`, `exact_70_22_holding`,
            `exact_69_10_legal`, `exact_69_20_accountant`,
            `exact_47_91_seller`,
            `class`, `keyword`, `fallback`.
        keyword_matched: Какое слово в `name` сработало (только для
            `routing_path == "keyword"`, иначе None).
    """

    package: str
    routing_path: str
    keyword_matched: Optional[str] = None


_OKVED_PREFIX_LEN = 5  # длина префикса для exact-сравнения (напр. "70.22")

# Стоп-слова для ОКВЭД 70.22: если имя компании содержит — это
# управляющая компания холдинга, не юр-консалтинг. Сравнение через
# casefold-подстроку (см. `_classify`).
_HOLDING_STOPWORDS: tuple[str, ...] = (
    "инвест",
    "холдинг",
    "ук ",   # "УК Прикамье" — УК в начале слова
    " ук",   # "ООО УК" — УК в конце
    "капитал",
    "групп",
    "менеджмент",
)

# Двузначный класс ОКВЭДа (до первой точки) → внутреннее имя пакета.
# Класс 69 НЕ включён сюда сознательно: 69.10 («деятельность в области права»)
# и 69.20 («бухучёт и аудит») разнесены по разным пакетам через EXACT-правила
# в `_classify` (см. v10.1, 2026-05-25).
_CLASS_TO_PACKAGE: dict[str, str] = {
    "16": "Авто-Пилорама",
    "25": "Авто-Пилорама",
    "27": "Авто-Пилорама",
    "28": "Авто-Пилорама",
    "29": "Авто-Пилорама",
    "30": "Авто-Пилорама",
    "31": "Авто-Пилорама",
    "46": "Авто-Сейлз",
}

# Keyword'ы в name → пакет. Применяются ТОЛЬКО когда EXACT и CLASS
# не сработали. Порядок важен: первое совпадение выигрывает.
_NAME_KEYWORDS: tuple[tuple[str, str], ...] = (
    # Производство
    ("завод", "Авто-Пилорама"),
    ("производство", "Авто-Пилорама"),
    ("комбинат", "Авто-Пилорама"),
    ("фабрика", "Авто-Пилорама"),
    ("лпк", "Авто-Пилорама"),
    ("мпк", "Авто-Пилорама"),
    # Опт
    ("опт", "Авто-Сейлз"),
    ("трейд", "Авто-Сейлз"),
    ("снабжение", "Авто-Сейлз"),
    ("торговая", "Авто-Сейлз"),
    ("снаб", "Авто-Сейлз"),
    # Юр
    ("юрист", "Авто-Юрист"),
    ("юр.", "Авто-Юрист"),
    ("юрбюро", "Авто-Юрист"),
    ("юридическ", "Авто-Юрист"),
    ("адвокат", "Авто-Юрист"),
    ("право", "Авто-Юрист"),
    # Бух
    ("бухгалтер", "Авто-Бухгалтер"),
    ("бухучёт", "Авто-Бухгалтер"),
    ("бухучет", "Авто-Бухгалтер"),
    ("налог", "Авто-Бухгалтер"),
)

# Word-boundary keyword'ы Авто-Сервиса. Подстрока тут опасна:
# «СТО» ловит «столярная»/«частота», «сервис» — «сервисный центр бытовой
# техники». Матчим по границам слова через \b. Каждый элемент —
# (regex_pattern, package). Срабатывает ПЕРЕД подстрочным _NAME_KEYWORDS.
# Голый «ремонт» сознательно НЕ берём (ремонт квартир/техники — не авто).
_NAME_KEYWORDS_WORD_BOUNDARY: tuple[tuple[str, str], ...] = (
    (r"\bавтосервис\w*", "Авто-Сервис"),
    (r"\bсто\b", "Авто-Сервис"),
    (r"\bмастерск\w*", "Авто-Сервис"),
    (r"\bавто\w*сервис\w*", "Авто-Сервис"),
    (r"\bавторемонт\w*", "Авто-Сервис"),
    (r"\bремонт\s+авто\w*", "Авто-Сервис"),
)


def _classify(okved: str | None, name: str | None) -> NicheClassification:
    """Чистая классификация ОКВЭД + имя → пакет/path/matched-keyword.

    Шаги (по очереди, первый match выигрывает):
        1. EXACT — точечные правила (70.22 split по стоп-словам,
           69.10 → Юрист, 69.20.* → Бухгалтер).
        2. CLASS — двузначный класс ОКВЭДа.
        3. KEYWORD — поиск стоп-слов в `name` (только если 1 и 2 не сработали).
        4. FALLBACK → Авто-Помощник.

    Args:
        okved: Основной ОКВЭД из ЕГРЮЛ (форматы XX, XX.YY, XX.YY.Z).
        name: Название компании, как в ЕГРЮЛ.

    Returns:
        `NicheClassification` с `package`, `routing_path` и
        опциональным `keyword_matched`.
    """
    okved_norm = (okved or "").strip()
    name_cf = (name or "").casefold()

    # --- Step 1: EXACT ---
    prefix_5 = okved_norm[:_OKVED_PREFIX_LEN]
    if prefix_5 == "70.22":
        if any(sw in name_cf for sw in _HOLDING_STOPWORDS):
            # УК/инвест/холдинг = рутина у главного → Авто-Помощник (был Авто-Сервис).
            return NicheClassification("Авто-Помощник", "exact_70_22_holding")
        return NicheClassification("Авто-Юрист", "exact_70_22_legal")

    # 69.10 «Деятельность в области права» → Юрист.
    # 69.20 «Деятельность по бухучёту и аудиту» (включая 69.20.1/.2/.9) → Бухгалтер.
    # До v10.1 класс 69 целиком шёл в Юрист, что давало ложные срабатывания
    # для бухгалтеров и аудиторов (см. project_sprint101_backlog).
    if prefix_5 == "69.10":
        return NicheClassification("Авто-Юрист", "exact_69_10_legal")
    if prefix_5 == "69.20":
        return NicheClassification("Авто-Бухгалтер", "exact_69_20_accountant")

    # 47.91 «розничная торговля через интернет» (включая подкоды
    # 47.91.1/.2/.3) → Селлер маркетплейсов. Префикс, НЕ ==: в реестре
    # почти всегда детальный подкод. startswith не зацепит 47.11/47.71
    # (офлайн-розница), т.к. те не начинаются на "47.91".
    if okved_norm.startswith("47.91"):
        return NicheClassification("Авто-Селлер", "exact_47_91_seller")

    # --- Step 2: CLASS ---
    okved_class = okved_norm.split(".", 1)[0]
    if okved_class in _CLASS_TO_PACKAGE:
        return NicheClassification(_CLASS_TO_PACKAGE[okved_class], "class")

    # --- Step 3: KEYWORD (только если 1 и 2 не сработали) ---
    if name_cf:
        # 3a. Word-boundary keyword'ы (Авто-Сервис) — приоритет над подстрокой.
        for pattern, package in _NAME_KEYWORDS_WORD_BOUNDARY:
            if re.search(pattern, name_cf):
                return NicheClassification(package, "keyword", keyword_matched=pattern)
        # 3b. Подстрочные keyword'ы (опт, юрист, бухгалтер и т.д.).
        for keyword, package in _NAME_KEYWORDS:
            if keyword in name_cf:
                return NicheClassification(package, "keyword", keyword_matched=keyword)

    # --- Step 4: FALLBACK → Авто-Помощник (горизонтальная ниша, релевантна всем) ---
    if not okved_norm:
        logger.warning("niche_router: пустой ОКВЭД, name={!r} → Авто-Помощник", name)
    else:
        logger.warning(
            "niche_router: ОКВЭД {!r} не покрыт правилами, name={!r} → Авто-Помощник",
            okved,
            name,
        )
    return NicheClassification("Авто-Помощник", "fallback")


def okved_to_package(
    okved: str | None,
    name: str | None = None,
    inn: str | None = None,
) -> str:
    """ОКВЭД + название компании → пакет (обёртка над `_classify`).

    Если передан `inn` — пишет полное решение в `niche_routing_decisions`
    (best-effort: ошибка SQL логируется, но НЕ валит вызов). Без `inn` —
    это self-test или legacy-вызов, запись пропускается.

    Args:
        okved: Основной ОКВЭД из ЕГРЮЛ.
        name: Название компании.
        inn: ИНН лида. Если None — телеметрия отключена.

    Returns:
        Внутреннее имя пакета (один из `VALID_PACKAGES`).
    """
    classification = _classify(okved, name)

    if inn:
        try:
            _record_decision(inn=inn, okved=okved, name=name, c=classification)
        except Exception as exc:  # noqa: BLE001 — telemetry не валит routing
            logger.error(
                "niche_router: не записал routing-decision для {} ({}): {!r}",
                inn,
                okved,
                exc,
            )

    return classification.package


def _record_decision(
    inn: str,
    okved: str | None,
    name: str | None,
    c: NicheClassification,
) -> None:
    """Insert одной строки в `niche_routing_decisions`.

    Вынесен в отдельную функцию, чтобы тесты могли его замокать через
    `monkeypatch.setattr(niche_router, "_record_decision", ...)`.
    """
    from backend.db.models import NicheRoutingDecision
    from backend.db.session import SessionLocal

    with SessionLocal() as session:
        session.add(
            NicheRoutingDecision(
                inn=inn,
                okved_main=okved,
                company_name=name,
                chosen_package=c.package,
                routing_path=c.routing_path,
                keyword_matched=c.keyword_matched,
            )
        )
        session.commit()
