"""Мост ОКВЭД → niche_type.

okved_to_package() возвращает ИМЯ ПАКЕТА (Авто-Юрист), а воронка/формы/скоринг
работают с niche_type (legal). Этот мост соединяет их, переиспользуя готовый
PACKAGE_TO_TYPE (backend/agents/pain_mapper/prompts.py). Биективность пакет↔niche
проверяется тестом test_bridge_completeness_bijection.

resolve_niche_by_inn закрывает Блокер 1: ниша определяется ПО ОКВЭД (тянем из
DaData по ИНН), а не по name. fail-soft: при сбое DaData деградируем на name.
"""
from __future__ import annotations

from typing import Any

from loguru import logger

from backend.agents.pain_mapper.prompts import PACKAGE_TO_TYPE
from backend.services.niche_router import okved_to_package

# fallback-ниша если пакет почему-то не в маппинге (defense-in-depth)
_FALLBACK_NICHE = "assistant"


def okved_to_niche(
    okved: str | None, name: str | None = None, inn: str | None = None
) -> str:
    """ОКВЭД → niche_type через okved_to_package + PACKAGE_TO_TYPE (sync, чистый)."""
    package = okved_to_package(okved, name=name, inn=inn)
    return PACKAGE_TO_TYPE.get(package, _FALLBACK_NICHE)


async def find_party_by_inn(inn: str) -> dict[str, Any] | None:
    """Тонкая обёртка над DaData-singleton (импортируемое имя для мока в тестах)."""
    from backend.sources.dadata import get_dadata_client

    return await get_dadata_client().find_party_by_inn(inn)


async def resolve_niche_by_inn(
    inn: str, name: str | None = None
) -> tuple[str, str | None]:
    """Достать ОКВЭД из DaData по ИНН и вернуть (niche_type, okved).

    Закрывает Блокер 1: ниша определяется ПО ОКВЭД, а не по name.
    fail-soft: если DaData недоступна/вернула None — деградируем на name
    (okved=None) как ЯВНЫЙ fallback с логом, не как молчаливый дефолт.
    """
    okved: str | None = None
    try:
        data = await find_party_by_inn(inn)
        if data:
            okved = data.get("okved")
        if not okved:
            logger.warning(
                "resolve_niche_by_inn: DaData без ОКВЭД для inn={} → fallback на name", inn
            )
    except Exception as exc:  # сеть/DaData не валит приём — fail-soft
        logger.warning(
            "resolve_niche_by_inn: DaData упала для inn={} ({!r}) → fallback на name",
            inn, exc,
        )
    return okved_to_niche(okved, name=name, inn=inn), okved
