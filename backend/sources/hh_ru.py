"""
hh.ru — поиск активных вакансий «менеджер по продажам» + контакты компании.

С 2024 анонимный доступ к /employers и /vacancies закрыт (403 forbidden).
Нужен OAuth-токен. Регистрация приложения: https://dev.hh.ru/admin
Используем grant_type=client_credentials → access_token живёт ~14 дней,
кэшируем in-memory с auto-refresh при 401.

Сценарий Researcher:
1. Найти работодателя по названию (из DaData) — `/employers?text=<name>`.
2. Посчитать его активные «продажные» вакансии за 30 дней —
   `/vacancies?employer_id=<id>&text=менеджер по продажам&period=30`.
3. Догрузить site_url работодателя — `/employers/{id}` (есть только в деталях).
4. Достать contacts (email/phones HR) — `/vacancies/{id}.contacts`.

Любая сетевая ошибка → `error` в результате, не исключение наружу.
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx
from loguru import logger

from backend.core.settings import settings

BASE_URL = "https://api.hh.ru"
TOKEN_URL = "https://api.hh.ru/token"
USER_AGENT = "AI-Digital-Service-Researcher/1.0 (lqaz991@gmail.com)"  # hh.ru требует контактный UA
SEARCH_TEXT = "менеджер по продажам"
PERIOD_DAYS = 30
TIMEOUT_S = 8.0

# Кэш токена в памяти процесса. Получаем по запросу, обновляем за 60 сек до истечения.
_token_cache: dict[str, Any] = {"access_token": None, "expires_at": 0.0}


@dataclass
class HhRuResult:
    """Сырой ответ — кладётся в `lead.enrichment["hh_ru"]`."""
    fetched_at: str
    found_employer: bool = False
    employer_id: str | None = None
    employer_name: str | None = None
    employer_open_vacancies_total: int = 0  # все вакансии работодателя
    sales_vacancies_count: int = 0           # отфильтрованные по «менеджер по продажам»
    sample_titles: list[str] = field(default_factory=list)
    # Контакты работодателя (для Researcher → Lead.website / email / phone).
    # site_url приходит только из `/employers/{id}` (в search-выдаче его нет).
    employer_site_url: str | None = None
    employer_alternate_url: str | None = None  # карточка на hh.ru — fallback ссылка
    # Контакты HR из карточки одной из вакансий (`/vacancies/{id}`).
    # Это публичные контакты для отклика — серый, но допустимый канал B2B-outreach.
    vacancy_contact_email: str | None = None
    vacancy_contact_phone: str | None = None
    vacancy_contact_name: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


async def _get_access_token() -> str | None:
    """Получить (или вернуть из кэша) OAuth-токен hh.ru.

    grant_type=client_credentials. Токен живёт ~14 дней. Если в .env нет
    client_id/secret — возвращаем None (вызывающий код пометит error).
    """
    if not (settings.hh_client_id and settings.hh_client_secret):
        return None

    now = time.time()
    if _token_cache["access_token"] and _token_cache["expires_at"] - 60 > now:
        return _token_cache["access_token"]

    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S) as c:
            resp = await c.post(
                TOKEN_URL,
                data={
                    "grant_type": "client_credentials",
                    "client_id": settings.hh_client_id,
                    "client_secret": settings.hh_client_secret,
                },
            )
            resp.raise_for_status()
    except httpx.HTTPError as e:
        logger.warning("hh.ru _get_access_token failed: {}", e)
        return None

    payload = resp.json()
    token = payload.get("access_token")
    expires_in = int(payload.get("expires_in", 0))
    if not token:
        logger.warning("hh.ru: токен не пришёл в ответе: {}", payload)
        return None
    _token_cache["access_token"] = token
    _token_cache["expires_at"] = now + expires_in
    logger.info("hh.ru: новый OAuth-токен (живёт {}ч)", expires_in // 3600)
    return token


async def _find_employer(client: httpx.AsyncClient, name: str) -> dict[str, Any] | None:
    """Найти работодателя по названию. Берём первый с >0 открытых вакансий."""
    params = {"text": name, "only_with_vacancies": "true", "per_page": 5}
    try:
        resp = await client.get(f"{BASE_URL}/employers", params=params)
        resp.raise_for_status()
    except httpx.HTTPError as e:
        logger.warning("hh.ru _find_employer({!r}): {}", name, e)
        return None

    items = resp.json().get("items", [])
    return items[0] if items else None


async def _count_sales_vacancies(
    client: httpx.AsyncClient, employer_id: str
) -> tuple[int, list[str], list[str]]:
    """Сколько у работодателя вакансий по «менеджер по продажам» за 30 дней.

    Returns:
        (count, list_of_titles_first_5, list_of_vacancy_ids_first_5)
    """
    params = {
        "employer_id": employer_id,
        "text": SEARCH_TEXT,
        "search_field": "name",
        "period": PERIOD_DAYS,
        "per_page": 5,
    }
    try:
        resp = await client.get(f"{BASE_URL}/vacancies", params=params)
        resp.raise_for_status()
    except httpx.HTTPError as e:
        logger.warning("hh.ru _count_sales_vacancies({}): {}", employer_id, e)
        return 0, [], []

    payload = resp.json()
    items = payload.get("items", [])
    return (
        payload.get("found", 0),
        [it.get("name", "") for it in items],
        [str(it.get("id")) for it in items if it.get("id")],
    )


async def _get_employer_details(
    client: httpx.AsyncClient, employer_id: str
) -> dict[str, Any] | None:
    """Карточка работодателя: site_url, description, area.

    site_url не возвращается в `/employers?text=...` (search-выдаче),
    он есть ТОЛЬКО в `/employers/{id}` (deep-fetch).
    """
    try:
        resp = await client.get(f"{BASE_URL}/employers/{employer_id}")
        resp.raise_for_status()
    except httpx.HTTPError as e:
        logger.warning("hh.ru _get_employer_details({}): {}", employer_id, e)
        return None
    return resp.json()


async def _get_vacancy_contacts(
    client: httpx.AsyncClient, vacancy_id: str
) -> dict[str, Any] | None:
    """Контакты HR из карточки вакансии (`/vacancies/{id}.contacts`).

    Поле `contacts` есть, только если работодатель явно указал контактного
    человека для отклика — обычно у активно нанимающих SMB это заполнено.
    Структура: {name, email, phones: [{country, city, number}]}.
    """
    try:
        resp = await client.get(f"{BASE_URL}/vacancies/{vacancy_id}")
        resp.raise_for_status()
    except httpx.HTTPError as e:
        logger.warning("hh.ru _get_vacancy_contacts({}): {}", vacancy_id, e)
        return None
    return (resp.json() or {}).get("contacts")


def _format_phone(phone_obj: dict[str, Any]) -> str | None:
    """{country: '7', city: '495', number: '123-45-67'} → '+74951234567'."""
    if not isinstance(phone_obj, dict):
        return None
    country = (phone_obj.get("country") or "").strip()
    city = (phone_obj.get("city") or "").strip()
    number = "".join(c for c in (phone_obj.get("number") or "") if c.isdigit())
    if not (country or city or number):
        return None
    return f"+{country}{city}{number}" if country else f"{city}{number}" or None


async def find_sales_vacancies(name: str | None) -> HhRuResult:
    """Главная точка входа — по названию компании из DaData.

    Не падает: при ошибке возвращает result с `error`.
    """
    result = HhRuResult(fetched_at=datetime.now(timezone.utc).isoformat())
    if not name:
        result.error = "no_company_name"
        return result

    token = await _get_access_token()
    if not token:
        result.error = "no_oauth_token (зарегистрируй приложение на dev.hh.ru/admin)"
        return result

    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }
    timeout = httpx.Timeout(TIMEOUT_S, connect=4.0)

    try:
        async with httpx.AsyncClient(headers=headers, timeout=timeout) as client:
            employer = await _find_employer(client, name)
            if not employer:
                return result  # found_employer остаётся False

            result.found_employer = True
            result.employer_id = str(employer.get("id"))
            result.employer_name = employer.get("name")
            result.employer_open_vacancies_total = employer.get("open_vacancies", 0)
            result.employer_alternate_url = employer.get("alternate_url")

            count, titles, vacancy_ids = await _count_sales_vacancies(
                client, result.employer_id
            )
            result.sales_vacancies_count = count
            result.sample_titles = titles

            # Догружаем site_url работодателя — для Researcher → Lead.website.
            details = await _get_employer_details(client, result.employer_id)
            if details:
                result.employer_site_url = details.get("site_url") or None
                # Если в первичном поиске не было alternate_url — берём из деталей.
                result.employer_alternate_url = (
                    result.employer_alternate_url or details.get("alternate_url")
                )

            # Тянем контакты HR из первой найденной вакансии (если есть).
            if vacancy_ids:
                contacts = await _get_vacancy_contacts(client, vacancy_ids[0])
                if contacts:
                    result.vacancy_contact_email = contacts.get("email") or None
                    result.vacancy_contact_name = contacts.get("name") or None
                    phones = contacts.get("phones") or []
                    if phones:
                        result.vacancy_contact_phone = _format_phone(phones[0])
    except Exception as e:  # noqa: BLE001 — граница с внешней сетью
        result.error = f"{type(e).__name__}: {e}"
        logger.exception("hh.ru: unexpected error for {!r}", name)

    return result


def hh_ru_to_features(result: HhRuResult) -> dict[str, bool]:
    """Маппинг → бинарные признаки для scorer (см. SIGNALS_V1)."""
    return {
        "has_active_vacancy_sales": result.sales_vacancies_count > 0,
    }
