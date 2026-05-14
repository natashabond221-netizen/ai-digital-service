"""
Yandex Maps Search API — обогащение лида рубриками, телефонами, сайтом.

Реальный клиент включается автоматически, когда в .env есть
`YANDEX_API_KEY` (см. `get_yandex_maps_client`). Без ключа — mock
с детерминированными ответами по ИНН (для отладки логики Researcher
и cross_validation без бюрократии).

Search API endpoint: https://search-maps.yandex.ru/v1/
Документация: https://yandex.ru/maps-api/products/search-api
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

import httpx
from loguru import logger


@dataclass
class YandexMapsResult:
    """Сырой ответ — кладётся в `lead.enrichment["yandex_maps"]`."""
    fetched_at: str
    found: bool = False
    name: str | None = None
    rubrics: list[str] = field(default_factory=list)  # ["Реклама", "Веб-студия", ...]
    phones: list[str] = field(default_factory=list)
    website: str | None = None
    rating: float | None = None              # 0.0 — 5.0, None если нет отзывов
    reviews_count: int | None = None
    is_mock: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------- ОКВЭД → рубрики
#
# Маппинг для cross-validation (см. researcher/cross_validation.py).
# Покрывает только то, что реально нужно сейчас: ОКВЭДы из
# `settings.hunter_target_okveds` (73.11 «Реклама», 70.22 «Консалтинг»).
# Расширять по мере того, как Hunter будет ходить в новые ОКВЭДы.
#
# Значения — _подстроки_ рубрик Yandex Maps (нижний регистр), которые
# считаются «совпадающими» с этим ОКВЭДом. Совпадение — substring,
# чтобы «Рекламное агентство», «Реклама» и «Реклама в Интернете»
# все засчитывались за 73.11.
OKVED_TO_YANDEX_RUBRICS: dict[str, tuple[str, ...]] = {
    "73.11": ("реклам", "маркетинг", "брендинг", "медиа"),
    "70.22": ("консалтинг", "консультац", "бизнес-консульт", "управленческ"),
}


# ---------------------------------------------------------------- интерфейс

class YandexMapsClient(Protocol):
    """Интерфейс — общий для mock и real, чтобы Researcher не знал, что под ним."""

    async def search_by_company(
        self,
        name: str,
        address: str | None = None,
        inn: str | None = None,
        okved_main: str | None = None,
    ) -> YandexMapsResult: ...

    async def aclose(self) -> None: ...


# ---------------------------------------------------------------- real

YANDEX_SEARCH_URL = "https://search-maps.yandex.ru/v1/"


def _strip_opf(name: str) -> str:
    """Убрать ОПФ из названия: 'ООО "Ромашка"' → 'Ромашка'.

    Yandex Search лучше находит компании по «короткому» названию без ООО/АО/ЗАО
    и без кавычек. Если очистка дала пустую строку — возвращаем оригинал.
    """
    cleaned = name
    for opf in ('ООО', 'ОАО', 'АО', 'ЗАО', 'ПАО', 'ИП', 'НКО', 'НПО', 'ТОО'):
        cleaned = cleaned.replace(opf, '')
    cleaned = cleaned.replace('"', '').replace('«', '').replace('»', '').strip()
    return cleaned or name


class RealYandexMapsClient:
    """Yandex Search API (geosearch). Выдаёт карточку организации.

    Тариф «бесплатный» / «free» в Кабинете разработчика → ~500 запросов/сутки.
    Превышение лимита = 403 Forbidden — это не ошибка нашего кода, а сигнал
    «пора платить». Мы превращаем это в `error="rate_limited"`.

    Нюанс: rating и reviews_count в Search API НЕ возвращаются (это есть
    только в платном Places API). Оставляем None — не критично, для
    скоринга у нас есть отдельный сигнал `reviews_2gis_10plus` (см. ICP §4.3).
    """

    def __init__(self, api_key: str, default_city: str = "Москва", timeout: float = 8.0) -> None:
        if not api_key:
            raise ValueError("YANDEX_API_KEY пустой")
        self._api_key = api_key
        self._default_city = default_city
        self._client = httpx.AsyncClient(
            timeout=timeout,
            headers={"Accept": "application/json"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def search_by_company(
        self,
        name: str,
        address: str | None = None,
        inn: str | None = None,
        okved_main: str | None = None,
    ) -> YandexMapsResult:
        result = YandexMapsResult(fetched_at=datetime.now(timezone.utc).isoformat())

        # Запрос: «Название Город» — Yandex по адресу не очень точно матчит ЮЛ.
        # ИНН в text не передаём: Search не индексирует по ИНН, только мешает.
        query = f"{_strip_opf(name)} {self._default_city}".strip()
        params = {
            "apikey": self._api_key,
            "text": query,
            "lang": "ru_RU",
            "type": "biz",  # организации, не топонимы
            "results": 5,
        }
        try:
            resp = await self._client.get(YANDEX_SEARCH_URL, params=params)
            if resp.status_code == 403:
                result.error = "rate_limited_or_invalid_key"
                logger.warning("yandex_maps: 403 (лимит исчерпан или ключ не активирован)")
                return result
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPError as e:
            result.error = f"{type(e).__name__}: {e}"
            return result
        except ValueError as e:  # JSONDecodeError
            result.error = f"bad_json: {e}"
            return result

        features = (data or {}).get("features") or []
        if not features:
            return result  # found=False по умолчанию

        # Эвристика выбора: первый результат, у которого название содержит
        # подстроку из исходного name (без ОПФ). Иначе — первый из выдачи.
        clean_name = _strip_opf(name).lower()
        chosen = None
        for f in features:
            f_name = ((f.get("properties") or {}).get("name") or "").lower()
            if clean_name and clean_name[:20] in f_name:
                chosen = f
                break
        chosen = chosen or features[0]

        props = chosen.get("properties") or {}
        meta = props.get("CompanyMetaData") or {}

        result.found = True
        result.name = meta.get("name") or props.get("name")
        result.website = meta.get("url") or None
        result.phones = [
            p.get("formatted") for p in (meta.get("Phones") or []) if p.get("formatted")
        ]
        result.rubrics = [
            cat.get("name") for cat in (meta.get("Categories") or []) if cat.get("name")
        ]
        # Search API не отдаёт рейтинг/отзывы — оставляем None.
        return result


# ---------------------------------------------------------------- mock

# Фикстура рубрик по ОКВЭД-префиксу — что mock «находит» для лида.
# Берём первую подходящую рубрику из OKVED_TO_YANDEX_RUBRICS, плюс
# смежную для разнообразия. Если ОКВЭД незнакомый — возвращаем
# generic «Услуги для бизнеса», чтобы cross-validation честно дал «не совпало».
_MOCK_RUBRIC_BY_OKVED_PREFIX: dict[str, list[str]] = {
    "73.11": ["Рекламное агентство", "Маркетинговое агентство"],
    "70.22": ["Бизнес-консалтинг", "Управленческий консалтинг"],
}


class MockYandexMapsClient:
    """Детерминированная заглушка по ИНН.

    Логика:
    - 80% лидов «найдены» (hash(inn) % 5 != 0) — имитируем реальное
      покрытие Яндекс.Карт по SMB.
    - Рубрики берутся из ОКВЭДа компании (передаётся через `name`-эвристику —
      так не хочется; поэтому Researcher в Sprint 2 будет передавать ОКВЭД
      явно через kw `okved_main`. См. `search_by_company` ниже).
    - Каждый 7-й лид (hash(inn) % 7 == 0) — «найден без рубрик»,
      имитирует пустую карточку. Это даёт сигнал «компания есть, но мёртвая».
    """

    async def search_by_company(
        self,
        name: str,
        address: str | None = None,
        inn: str | None = None,
        okved_main: str | None = None,
    ) -> YandexMapsResult:
        result = YandexMapsResult(
            fetched_at=datetime.now(timezone.utc).isoformat(),
            is_mock=True,
        )

        if not inn:
            result.error = "mock_requires_inn"
            return result

        h = sum(int(c) for c in inn if c.isdigit())

        # 1 из 5 — «не найден»
        if h % 5 == 0:
            return result

        result.found = True
        result.name = name

        # Рубрики — из ОКВЭДа, если знаем; иначе — generic
        if okved_main:
            for prefix, rubrics in _MOCK_RUBRIC_BY_OKVED_PREFIX.items():
                if okved_main.startswith(prefix):
                    # каждый 7-й — без рубрик («мёртвая» карточка)
                    result.rubrics = [] if h % 7 == 0 else list(rubrics)
                    break
            else:
                result.rubrics = ["Услуги для бизнеса"]
        else:
            result.rubrics = ["Услуги для бизнеса"]

        # Телефон — генерим стабильный +7 на основе ИНН (последние 10 цифр)
        digits = "".join(c for c in inn if c.isdigit())[-10:]
        if len(digits) == 10:
            result.phones = [f"+7{digits}"]

        result.website = f"https://{name.lower().replace(' ', '-')}.ru" if h % 3 == 0 else None
        result.rating = 4.0 + (h % 10) / 10  # 4.0–4.9
        result.reviews_count = (h * 3) % 50  # 0–49
        return result

    async def aclose(self) -> None:
        return None


# ---------------------------------------------------------------- factory

_singleton: YandexMapsClient | None = None


def get_yandex_maps_client() -> YandexMapsClient:
    """Real, если в .env есть YANDEX_API_KEY; иначе Mock с логом-предупреждением."""
    global _singleton
    if _singleton is None:
        from backend.core.settings import settings

        if settings.yandex_api_key:
            logger.info("yandex_maps: RealYandexMapsClient (ключ найден)")
            _singleton = RealYandexMapsClient(api_key=settings.yandex_api_key)
        else:
            logger.warning(
                "yandex_maps: MockYandexMapsClient (YANDEX_API_KEY не задан в backend/.env). "
                "Получить ключ: https://developer.tech.yandex.ru/services"
            )
            _singleton = MockYandexMapsClient()
    return _singleton
