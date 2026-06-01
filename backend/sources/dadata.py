"""
Async-клиент DaData для поиска юрлиц по ОКВЭД и обогащения по ИНН.

Используется два эндпоинта:

1. POST /suggestions/api/4_1/rs/suggest/party
   — поиск по ОКВЭД + регион + статус. Возвращает базовые реквизиты
   (наименование, адрес, ИНН/ОГРН/КПП, дата регистрации, ОПФ).
   Авторизация: только Token.

2. POST /suggestions/api/4_1/rs/findById/party
   — обогащение по ИНН. Возвращает finance.income, employee_count, okveds[]
   и пр. Авторизация: только Token.

Лимиты бесплатного тарифа: 10 000 запросов/день, 30 RPS.
"""
from __future__ import annotations

import asyncio
from typing import Any

import httpx
from loguru import logger

SUGGEST_URL = "https://suggestions.dadata.ru/suggestions/api/4_1/rs/suggest/party"
FIND_BY_ID_URL = "https://suggestions.dadata.ru/suggestions/api/4_1/rs/findById/party"

# КЛАДР-код Москвы (субъект РФ). DaData принимает его в locations.kladr_id.
MOSCOW_KLADR = "7700000000000"


class DaDataError(Exception):
    """Базовая ошибка обращения к DaData."""


class DaDataClient:
    """Тонкий async-клиент над DaData REST API.

    Создаётся один на приложение. Не закрывается явно — закроется
    при остановке процесса; для тестов есть `aclose()`.
    """

    def __init__(self, api_key: str, timeout: float = 10.0) -> None:
        if not api_key:
            raise DaDataError("DADATA_API_KEY не задан")
        self._client = httpx.AsyncClient(
            timeout=timeout,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Authorization": f"Token {api_key}",
            },
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def suggest_party(
        self,
        query: str,
        okved: list[str] | None = None,
        region_kladr_id: str | None = MOSCOW_KLADR,
        count: int = 100,
        active_only: bool = True,
        main_branch_only: bool = True,
    ) -> list[dict[str, Any]]:
        """Поиск компаний по подстроке `query` + ОКВЭД и региону.

        DaData suggest — это автокомплит, не batch-выгрузка: query
        обязателен (пустой query вернёт 0 даже при заданных фильтрах).
        Для широкого охвата вызывают много раз с разными query
        (см. runner: ['ООО', 'ИП', 'АО', ...]).

        Возвращает список «suggestion»-словарей; полезное лежит в `[i]["data"]`.
        """
        if not query:
            raise DaDataError("DaData suggest требует непустой query")

        body: dict[str, Any] = {"query": query, "count": count}
        if okved:
            body["okved"] = okved
        if region_kladr_id:
            body["locations"] = [{"kladr_id": region_kladr_id}]
        if active_only:
            body["status"] = ["ACTIVE"]
        if main_branch_only:
            body["branch_type"] = "MAIN"

        logger.debug("DaData suggest_party body={}", body)
        try:
            response = await self._client.post(SUGGEST_URL, json=body)
            response.raise_for_status()
        except httpx.HTTPError as e:
            logger.exception("DaData suggest_party failed")
            raise DaDataError(f"suggest_party: {e}") from e

        suggestions = response.json().get("suggestions", [])
        logger.info(
            "DaData suggest_party: query={!r} okved={} region={} → {} компаний",
            query,
            okved,
            region_kladr_id,
            len(suggestions),
        )
        return suggestions

    async def find_party_by_inn(self, inn: str) -> dict[str, Any] | None:
        """Обогащение по ИНН: finance, employee_count, okveds[].

        Возвращает `data`-словарь первой найденной записи или None.
        """
        body = {"query": inn, "count": 1, "branch_type": "MAIN"}
        try:
            response = await self._client.post(FIND_BY_ID_URL, json=body)
            response.raise_for_status()
        except httpx.HTTPError as e:
            logger.exception("DaData find_party_by_inn({}) failed", inn)
            raise DaDataError(f"find_party_by_inn({inn}): {e}") from e

        suggestions = response.json().get("suggestions", [])
        if not suggestions:
            return None
        return suggestions[0].get("data")


_singleton: DaDataClient | None = None
_singleton_loop: asyncio.AbstractEventLoop | None = None


def get_dadata_client() -> DaDataClient:
    """Lazy-singleton, привязанный к текущему event loop.

    httpx.AsyncClient держит connection pool, привязанный к event loop, в
    котором был создан. Hunter-job запускается через asyncio.run(), который
    закрывает loop после каждого прогона. Если бы клиент кэшировался навсегда,
    повторный прогон в новом loop падал бы с RuntimeError('Event loop is
    closed') / тихо возвращал 0 (Sprint 15.1 регрессия). Поэтому при смене
    running loop пересоздаём клиента — он всегда привязан к живому loop.
    """
    global _singleton, _singleton_loop
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None

    if _singleton is None or _singleton_loop is not current_loop:
        from backend.core.settings import settings

        if not settings.has_dadata:
            raise DaDataError(
                "DADATA_API_KEY/DADATA_SECRET_KEY не заданы в backend/.env. "
                "Получить ключи: https://dadata.ru/api/find-party/"
            )
        _singleton = DaDataClient(api_key=settings.dadata_api_key)  # type: ignore[arg-type]
        _singleton_loop = current_loop
    return _singleton
