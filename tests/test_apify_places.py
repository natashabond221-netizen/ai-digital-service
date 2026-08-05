"""Task 2 spec §5.1-5.2 — batchevyy klient Apify (2GIS places).

Vse testy — na fiksturakh, BEZ seti. Zhivaya proba — stop-tochka Mikhaila.
"""
from __future__ import annotations

import asyncio

import pytest

from backend.sources import apify_places
from backend.sources.apify_places import (
    ApifyBatchOutcome,
    ApifyPlacesResult,
    BatchItem,
    build_actor_input,
    match_batch,
)

# Vydacha aktora m_mamaev/2gis-places-scraper (forma polya proverena po Store API).
# Имена полей выверены по живой пробе 2026-08-04 (см. LIVE_CARD ниже):
# title / phoneValue / website списком / url = страница карточки в 2ГИС.
DATASET = [
    {
        "title": 'ООО "Фиера"',
        "address": "Пермь, ул. Ленина, 1",
        "city": "Пермь",
        "url": "https://2gis.ru/perm/firm/70000001000000001",
        "website": ["https://fiera.ru"],
        "phoneValue": "+7 342 200-00-00",
        "email": "info@fiera.ru",
        "inn": "5902000001",
        "rubrics": ["Юридические услуги"],
        "reviewsCount": 12,
        "socials": {"telegram": "https://t.me/fiera"},
    },
    {
        "title": "Правовое агентство АДВАЙС",
        "address": "Котельники, ул. Мира, 5",
        "city": "Котельники",
        "url": "https://2gis.ru/moscow_region/firm/70000001000000002",
        "website": [],
        "phoneValue": "+7 495 111-11-11",
        "email": None,
        "rubrics": ["Юристы"],
        "reviewsCount": 3,
        "socials": {"whatsapp": "https://wa.me/74951111111"},
    },
]


# Карточка из ЖИВОЙ пробы 2026-08-04 (run SUCCEEDED, $0.084) — сокращена, поля
# и их форма не тронуты. Фикстуры выше писались по описанию Store API и угадали
# имена неверно; здесь — то, что актор отдаёт на самом деле:
#   title (не name) · phoneValue (не phones) · website СПИСКОМ · city=null у
#   филиалов в области (есть region) · url = страница КАРТОЧКИ в 2ГИС, не сайт.
LIVE_CARD = {
    "id": "70000001050174880",
    "objectType": "branch",
    "title": "Лимонцев и партнеры, юридическая компания",
    "url": "https://2gis.ru/moscow_region/firm/70000001050174880",
    "website": ["http://partners77.ru"],
    "phoneValue": "+7 496 375-11-11",
    "phoneText": "+7 496 375-11-11",
    "email": None,
    "rubrics": ["Юридические услуги", "Ведение дел в судах"],
    "country": "Россия",
    "region": "Московская область",
    "city": None,
    "street": "1-я Советская улица",
    "houseNumber": "7",
    "address": "1-я Советская улица, 7",
    "reviewsCount": 1,
    "socials": {},
}


def test_live_card_website_is_company_site_not_2gis_page():
    """`url` карточки — страница справочника, она заполнена ВСЕГДА.

    Если брать её как сайт компании, http_probe пойдёт скрести 2gis.ru, а
    маршрутизация решит «сайт есть» там, где его нет, и лид не попадёт в
    PHONE_ONLY. Сайт — только `website`, и он приходит списком.
    """
    res = ApifyPlacesResult(fetched_at="2026-08-04T00:00:00+00:00")
    apify_places._fill_contacts(res, LIVE_CARD)
    assert res.website == "http://partners77.ru"
    assert "2gis.ru" not in (res.website or "")


def test_live_card_phone_read_from_phone_value():
    """Телефон в карточке — `phoneValue`; `phones`/`phone` там нет вовсе."""
    res = ApifyPlacesResult(fetched_at="2026-08-04T00:00:00+00:00")
    apify_places._fill_contacts(res, LIVE_CARD)
    assert res.phones == ["+7 496 375-11-11"]


def test_live_card_name_and_city_fall_back_to_title_and_region():
    """`title` вместо `name`; у филиалов в области `city` пуст — берём `region`."""
    cand = apify_places._candidate_from_row(LIVE_CARD)
    assert cand.name.startswith("Лимонцев и партнеры")
    assert cand.city == "Московская область"


def _items() -> list[BatchItem]:
    return [
        BatchItem(inn="5902000001", name='ООО "Фиера"', city="Пермь", address_hint="ул. Ленина, 1"),
        BatchItem(inn="5000000002", name="Правовое агентство АДВАЙС", city="Котельники",
                  address_hint=None),
        BatchItem(inn="7700000003", name="ООО Несуществующая", city="Москва", address_hint=None),
    ]


# ---------------------------------------------------------------- actor input

def test_build_actor_input_batches_queries_with_single_city():
    payload = build_actor_input(_items()[:2], city="Пермь")
    assert payload["locationQuery"] == "Пермь"
    assert payload["query"] == ['ООО "Фиера"', "Правовое агентство АДВАЙС"]
    assert payload["includeContacts"] is True
    assert payload["language"] == "ru"


def test_build_actor_input_without_city_omits_location():
    payload = build_actor_input(_items()[:1], city=None)
    assert "locationQuery" not in payload


def test_build_actor_input_domain_is_full_host_not_country_code():
    """`domain` — полное имя домена 2ГИС, не код страны.

    Прод-прогон 6d37e0bb (2026-08-04) дал `apify_errors=1` при 4 lookups:
    актор отбивал запуск с 400 `invalid-input`, потому что код слал "ru".
    Допустимые значения — "", "2gis.ru", "2gis.kz", ... (схема актора).
    Денег такой отказ не стоит, но и контактов не приносит — молчаливый ноль.
    """
    payload = build_actor_input(_items()[:1], city="Пермь")
    assert payload["domain"] == "2gis.ru"
    assert payload["domain"] != "ru"


# ---------------------------------------------------------------- matching

def test_match_batch_returns_key_for_every_requested_inn():
    """Invariant §5.1: klyuch na KAZHDYY zaproshennyy INN.

    Inache «ne nashli» ne otlichit' ot «aktor upal na seredine».
    """
    out = match_batch(_items(), DATASET)
    assert set(out.keys()) == {"5902000001", "5000000002", "7700000003"}
    assert all(isinstance(v, ApifyPlacesResult) for v in out.values())


def test_match_batch_inn_exact_pulls_contacts():
    out = match_batch(_items(), DATASET)
    r = out["5902000001"]
    assert r.found is True and r.matched is True
    assert r.match_reason == "inn_exact"
    assert r.website == "https://fiera.ru"
    assert r.emails == ["info@fiera.ru"]
    assert r.phones == ["+7 342 200-00-00"]
    assert r.socials.get("telegram") == "https://t.me/fiera"
    assert r.reviews_count == 12


def test_match_batch_name_city_pulls_phone_only_card():
    """Kartochka bez sayta i bez email — telefon i messendzhery vsyo ravno berem."""
    out = match_batch(_items(), DATASET)
    r = out["5000000002"]
    assert r.matched is True
    assert r.match_reason == "name_city"
    assert r.website is None
    assert r.emails == []
    assert r.phones == ["+7 495 111-11-11"]
    assert r.socials.get("whatsapp")


def test_match_batch_not_found_marks_reason():
    out = match_batch(_items(), DATASET)
    r = out["7700000003"]
    assert r.found is False
    assert r.matched is False
    assert r.match_reason == "not_found"
    assert r.emails == [] and r.phones == []


def test_match_batch_rejected_does_not_leak_contacts():
    """Otbitiy match ne dolzhen otdavat' ni odnogo kontakta."""
    items = [BatchItem(inn="9999999999", name="ООО Ромашка", city="Пермь", address_hint=None)]
    out = match_batch(items, DATASET)
    r = out["9999999999"]
    assert r.matched is False
    assert r.website is None and r.emails == [] and r.phones == []


def test_result_to_dict_is_json_ready():
    out = match_batch(_items(), DATASET)
    d = out["5902000001"].to_dict()
    assert d["matched"] is True
    assert d["match_score"] == 1.0
    assert "fetched_at" in d


# ---------------------------------------------------------------- lookup_batch

class _FakeResponse:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            raise httpx.HTTPStatusError("boom", request=None, response=None)


class _FakeClient:
    """Podmena httpx.AsyncClient: otdaet zaranee zapisannye otvety po URL."""

    def __init__(self, routes, calls):
        self._routes = routes
        self.calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, **kw):
        self.calls.append(("POST", url, kw))
        return self._routes["post"]

    async def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        route = self._routes["get"]
        return route.pop(0) if isinstance(route, list) else route


def _patch_client(monkeypatch, routes, calls):
    monkeypatch.setattr(
        apify_places.httpx, "AsyncClient",
        lambda *a, **kw: _FakeClient(routes, calls),
    )


def test_lookup_batch_disabled_by_killswitch(monkeypatch):
    """apify_enabled=False -> ni odnogo setevogo vyzova."""
    monkeypatch.setattr(apify_places.settings, "apify_enabled", False)
    calls: list = []
    _patch_client(monkeypatch, {"post": None, "get": None}, calls)

    out = asyncio.run(apify_places.lookup_batch(_items(), city="Пермь"))

    assert calls == []
    assert out.batch_error == "disabled"
    assert set(out.results.keys()) == {"5902000001", "5000000002", "7700000003"}
    assert all(r.matched is False for r in out.results.values())


def test_lookup_batch_no_token(monkeypatch):
    monkeypatch.setattr(apify_places.settings, "apify_enabled", True)
    monkeypatch.setattr(apify_places.settings, "apify_token", None)
    calls: list = []
    _patch_client(monkeypatch, {"post": None, "get": None}, calls)

    out = asyncio.run(apify_places.lookup_batch(_items(), city="Пермь"))
    assert calls == []
    assert out.batch_error == "no_token"


def test_lookup_batch_happy_path(monkeypatch):
    monkeypatch.setattr(apify_places.settings, "apify_enabled", True)
    monkeypatch.setattr(apify_places.settings, "apify_token", "tok")
    monkeypatch.setattr(apify_places, "POLL_INTERVAL_S", 0)
    calls: list = []
    routes = {
        "post": _FakeResponse(201, {"data": {"id": "run1", "status": "RUNNING"}}),
        "get": [
            _FakeResponse(200, {"data": {"id": "run1", "status": "SUCCEEDED",
                                         "usageTotalUsd": 0.042}}),
            _FakeResponse(200, DATASET),
        ],
    }
    _patch_client(monkeypatch, routes, calls)

    out = asyncio.run(apify_places.lookup_batch(_items(), city="Пермь"))

    assert isinstance(out, ApifyBatchOutcome)
    assert out.batch_error is None
    assert out.run_id == "run1"
    assert out.charged_usd == pytest.approx(0.042)
    assert out.results["5902000001"].matched is True
    # Token uezzhaet zagolovkom, ne v query (inache popadaet v logi).
    post_kw = calls[0][2]
    assert "Bearer tok" in post_kw["headers"]["Authorization"]
    assert "token" not in (post_kw.get("params") or {})
    assert post_kw["params"]["maxTotalChargeUsd"] > 0


def test_lookup_batch_auth_error(monkeypatch):
    monkeypatch.setattr(apify_places.settings, "apify_enabled", True)
    monkeypatch.setattr(apify_places.settings, "apify_token", "bad")
    calls: list = []
    routes = {"post": _FakeResponse(401, {}), "get": None}
    _patch_client(monkeypatch, routes, calls)

    out = asyncio.run(apify_places.lookup_batch(_items(), city="Пермь"))
    assert out.batch_error == "apify_auth"
    assert set(out.results.keys()) == {"5902000001", "5000000002", "7700000003"}


def test_lookup_batch_actor_failed_status(monkeypatch):
    monkeypatch.setattr(apify_places.settings, "apify_enabled", True)
    monkeypatch.setattr(apify_places.settings, "apify_token", "tok")
    monkeypatch.setattr(apify_places, "POLL_INTERVAL_S", 0)
    routes = {
        "post": _FakeResponse(201, {"data": {"id": "run2", "status": "RUNNING"}}),
        "get": [_FakeResponse(200, {"data": {"id": "run2", "status": "FAILED",
                                             "usageTotalUsd": 0.03}})],
    }
    _patch_client(monkeypatch, routes, [])

    out = asyncio.run(apify_places.lookup_batch(_items(), city="Пермь"))
    assert out.batch_error == "actor_failed"
    # Den'gi za start spisany dazhe pri padenii — telemetriya dolzhna eto videt'.
    assert out.charged_usd == pytest.approx(0.03)


def test_lookup_batch_never_raises(monkeypatch):
    """Lyuboe isklyuchenie lovitsya vnutri — istochnik fail-soft."""
    monkeypatch.setattr(apify_places.settings, "apify_enabled", True)
    monkeypatch.setattr(apify_places.settings, "apify_token", "tok")

    def _boom(*a, **kw):
        raise RuntimeError("network down")

    monkeypatch.setattr(apify_places.httpx, "AsyncClient", _boom)

    out = asyncio.run(apify_places.lookup_batch(_items(), city="Пермь"))
    assert out.batch_error is not None
    assert set(out.results.keys()) == {"5902000001", "5000000002", "7700000003"}


def test_lookup_batch_empty_items_does_not_call(monkeypatch):
    monkeypatch.setattr(apify_places.settings, "apify_enabled", True)
    monkeypatch.setattr(apify_places.settings, "apify_token", "tok")
    calls: list = []
    _patch_client(monkeypatch, {"post": None, "get": None}, calls)

    out = asyncio.run(apify_places.lookup_batch([], city="Пермь"))
    assert calls == []
    assert out.results == {}
