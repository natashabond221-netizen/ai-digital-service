"""Hunter «Найти по картам»: 2ГИС через Apify → очередь разборов (prospects queued)."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.agents.hunter.maps_runner as mr
from backend.core.settings import settings
from backend.db import session as sm
from backend.db.models import Base, HunterJob, Prospect, ProspectStatus
from backend.sources import apify_2gis_search
from tests.conftest import register_sqlite_json_merge

# Поля — как в живом датасете актора 06.08.2026 (dataset_2gis-places-scraper).
SITE = {"id": "701", "title": "Золотой мебельщик", "city": "Пермь", "website": ["http://zm.ru"],
        "email": ["mr.mebel@mail.ru"], "phoneValue": ["+73422069421"], "totalScore": 4.2,
        "reviewsCount": 36, "socials": {"whatsapp": ["https://wa.me/7992"], "vk": ["https://vk.com/zm"]},
        "brand": {"branchCount": 1}, "url": "https://2gis.ru/perm/firm/701", "rubrics": ["Мебель на заказ"]}
PHONE = {"id": "702", "title": "Кухни у дома", "region": "Пермский край", "website": ["https://kuhni.tilda.ws"],
         "phoneValue": ["+7342"], "brand": {"branchCount": 1}}
CHAIN = {"id": "703", "title": "Хофф", "website": ["https://hoff.ru"], "brand": {"branchCount": 120}}


@pytest.fixture()
def factory(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    monkeypatch.setattr(sm, "SessionLocal", f)
    monkeypatch.setattr(mr, "spent_last_24h", lambda: 0.0)
    return f


def test_карточка_с_сайтом():
    kind, f = mr.parse_card(SITE, "мебель на заказ")
    assert kind == "site" and f["website"] == "http://zm.ru" and f["email"] == "mr.mebel@mail.ru"
    assert f["source"] == "2gis" and f["source_id"] == "701" and f["city"] == "Пермь"
    assert "★4.2 · 36 отзывов" in f["summary"] and "сайт есть" in f["summary"]
    assert f["razbor"]["card"]["socials"] == {"whatsapp": "https://wa.me/7992", "vk": "https://vk.com/zm"}


def test_заглушка_не_сайт_и_город_из_региона():
    kind, f = mr.parse_card(PHONE, "кухни")
    assert kind == "phone" and f["website"] is None and f["city"] == "Пермский край"
    assert f["razbor"]["card"]["stub_site"] == "https://kuhni.tilda.ws"


def test_сеть_и_пустая_мимо():
    assert mr.parse_card(CHAIN, "x") == ("chain", None)
    assert mr.parse_card({"title": ""}, "x") == ("empty", None)


def test_очередь_без_дублей(factory):
    stats = {}
    with factory() as db:
        mr.save_cards(db, [SITE, PHONE, CHAIN], "мебель", stats)
        mr.save_cards(db, [SITE], "мебель", stats)
        rows = db.scalars(select(Prospect)).all()
    assert sorted(r.name for r in rows) == ["Золотой мебельщик", "Кухни у дома"]
    assert all(r.status == ProspectStatus.QUEUED for r in rows)
    assert stats == {"found": 4, "queued_site": 1, "queued_phone": 1, "chain": 1, "duplicates": 1}


def _fake_search(items, charged=0.3, error=None):
    async def _s(niche, city, max_items, *a, **k):
        return apify_2gis_search.SearchOutcome(items=items, run_id="r", charged_usd=charged, error=error)
    return _s


def test_прогон_по_городам_пишет_счётчики(factory, monkeypatch):
    monkeypatch.setattr(apify_2gis_search, "search", _fake_search([SITE, PHONE]))
    job = uuid.uuid4()
    with factory() as db:
        db.add(HunterJob(id=job, status="running", params={}, stats={})); db.commit()
    stats = asyncio.run(mr.run_maps(job, "мебель", ["Пермь", "Казань"], 50))
    assert stats["cities_done"] == ["Пермь", "Казань"] and stats["apify_charged_usd"] == 0.6
    assert stats["queued_site"] == 1 and stats["duplicates"] == 2  # во втором городе те же id


def test_дневной_бюджет_останавливает(factory, monkeypatch):
    monkeypatch.setattr(apify_2gis_search, "search", _fake_search([SITE]))
    monkeypatch.setattr(mr, "spent_last_24h", lambda: settings.apify_daily_budget_usd)
    stats = asyncio.run(mr.run_maps(uuid.uuid4(), "мебель", ["Пермь"], 50))
    assert stats["cities_done"] == [] and "дневной бюджет" in stats["errors"][0]


@pytest.fixture()
def client(factory, monkeypatch):
    from backend.api.hunter import get_db
    from backend.main import app

    def _get_db():
        with factory() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    monkeypatch.setattr(settings, "apify_token", "t")
    import backend.agents.hunter.maps_runner as runner
    monkeypatch.setattr(runner, "run_maps_job", lambda **k: None)
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_api_запуск_и_оценка(client, factory):
    r = client.post("/hunter/maps-jobs", json={"niche": "мебель на заказ", "cities": ["Пермь", " Казань "], "per_city": 50})
    assert r.status_code == 202 and r.json()["estimate_usd"] == apify_2gis_search.estimate_usd(2, 50)
    with factory() as db:
        job = db.scalars(select(HunterJob)).one()
        assert job.params["cities"] == ["Пермь", "Казань"] and job.params["mode"] == "maps"
    assert client.post("/hunter/maps-jobs", json={"niche": "кухни", "cities": ["Пермь"]}).status_code == 409
    assert client.get("/hunter/maps-estimate?cities=4&per_city=50").json()["estimate_usd"] == 1.4


def test_api_без_ключа(client, monkeypatch):
    monkeypatch.setattr(settings, "apify_token", None)
    assert client.post("/hunter/maps-jobs", json={"niche": "кухни", "cities": ["Пермь"]}).status_code == 503


def test_очередь_видна_в_разборах(factory, monkeypatch):
    from backend.api.leads import get_db
    from backend.main import app
    with factory() as db:
        mr.save_cards(db, [SITE], "мебель", {})

    def _get_db():
        with factory() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    try:
        items = TestClient(app).get("/leads/prospects?status=queued").json()["items"]
    finally:
        app.dependency_overrides.clear()
    assert [i["name"] for i in items] == ["Золотой мебельщик"]



# ─── Яндекс Карты и СНГ (03.11) ───
# Поля — по схеме выдачи актора m_mamaev/yandex-maps-places-scraper.
YA = {"placeId": "1309782827", "title": "Золотой Мебельщик", "website": ["http://www.zm.ru/"],
      "phones": [{"number": "+7 (342) 206-70-07"}], "totalScore": 4.4, "reviewsCount": 24,
      "socialLinks": [{"type": "vkontakte", "href": "https://vk.ru/zm"}, {"type": "whatsapp", "href": "https://wa.me/7"}],
      "region": {"name": "Пермь"}, "url": "https://yandex.ru/maps/org/1309782827/", "categories": ["Мебель на заказ"]}


def test_карточка_яндекса():
    kind, f = mr.parse_yandex_card(YA, "мебель")
    assert kind == "site" and f["source"] == "yandex" and f["source_id"] == "1309782827"
    assert f["website"] == "http://www.zm.ru" and f["phone"] == "+7 (342) 206-70-07" and f["city"] == "Пермь"
    assert f["razbor"]["card"]["socials"] == {"vk": "https://vk.ru/zm", "whatsapp": "https://wa.me/7"}
    assert mr.parse_yandex_card({"title": "x"}, "m") == ("empty", None)


def test_одна_компания_в_2гис_и_яндексе_не_дублируется(factory):
    stats = {}
    with factory() as db:
        mr.save_cards(db, [SITE], "мебель", stats, "2gis")      # http://zm.ru
        mr.save_cards(db, [YA], "мебель", stats, "yandex")      # http://www.zm.ru/ — тот же домен
        assert len(db.scalars(select(Prospect)).all()) == 1
    assert stats["duplicates"] == 1


def test_вход_актора_снг_и_только_с_сайтом():
    p = apify_2gis_search.build_input("мебель", "Алматы", 30, apify_2gis_search.COUNTRY_2GIS["kz"], True)
    assert p["domain"] == "2gis.kz" and p["filterHasSite"] is True and p["locationQuery"] == "Алматы"
    assert "filterHasSite" not in apify_2gis_search.build_input("x", "y", 10, only_site=False)
    y = apify_2gis_search.build_input_yandex("мебель", "Ташкент", 30)
    assert y == {"query": ["мебель"], "locations": "Ташкент", "maxItems": 30, "language": "RU", "mapsDomain": "yandex.ru"}


def test_прогон_по_двум_источникам(factory, monkeypatch):
    calls = []

    async def _gis(niche, city, n, domain, only_site):
        calls.append(("2gis", city, domain, only_site))
        return apify_2gis_search.SearchOutcome(items=[SITE], charged_usd=0.1)

    async def _ya(niche, city, n):
        calls.append(("yandex", city))
        return apify_2gis_search.SearchOutcome(items=[YA], charged_usd=0.2)
    monkeypatch.setattr(apify_2gis_search, "search", _gis)
    monkeypatch.setattr(apify_2gis_search, "search_yandex", _ya)
    stats = asyncio.run(mr.run_maps(uuid.uuid4(), "мебель", ["Алматы"], 30, ("2gis", "yandex"), "kz", True))
    assert calls == [("2gis", "Алматы", "2gis.kz", True), ("yandex", "Алматы")]
    assert stats["charged_2gis"] == 0.1 and stats["charged_yandex"] == 0.2 and stats["duplicates"] == 1


def test_api_страна_и_источники(client, factory):
    r = client.post("/hunter/maps-jobs", json={"niche": "мебель", "cities": ["Алматы"], "per_city": 30,
                                               "sources": ["2gis", "yandex"], "country": "kz"})
    assert r.status_code == 202 and r.json()["estimate_usd"] == round(apify_2gis_search.estimate_usd(1, 30) * 2, 2)
    with factory() as db:
        p = db.scalars(select(HunterJob)).one().params
    assert p["country"] == "kz" and p["sources"] == ["2gis", "yandex"] and p["only_site"] is True
    assert client.post("/hunter/maps-jobs", json={"niche": "мебель", "cities": ["X"], "country": "us"}).status_code == 422



# ─── проба Яндекса 03.11: сети-рекламодатели, метки в адресе, float32-рейтинг ───

def test_яндекс_сеть_мимо():
    assert mr.parse_yandex_card({**YA, "chain": {"id": "6002084", "name": "Hoff"}}, "м") == ("chain", None)


def test_рекламные_метки_отрезаются():
    kind, f = mr.parse_yandex_card({**YA, "website": ["https://зевс59.рф/?utm_source=kartochka_yk&yclid=138"],
                                    "totalScore": 4.900000095367432}, "м")
    assert f["website"] == "https://зевс59.рф" and f["razbor"]["card"]["rating"] == 4.9
    kind, f = mr.parse_card({**SITE, "website": ["http://zm.ru/catalog/?utm_source=2gis"]}, "м")
    assert f["website"] == "http://zm.ru/catalog"


def test_мессенджеры_яндекса_в_разных_ключах():
    kind, f = mr.parse_yandex_card({**YA, "socialLinks": [{"type": "telegram", "url": "https://t.me/zm"}]}, "м")
    assert f["razbor"]["card"]["socials"] == {"telegram": "https://t.me/zm"}


def test_образец_сырых_полей_в_итогах(factory):
    stats = {}
    with factory() as db:
        mr.save_cards(db, [{**YA, "chain": {"id": "1", "name": "Hoff"}}], "м", stats, "yandex")
    assert stats["sample_socialLinks"] == ["href", "type"] and stats["sample_chain"] == ["id", "name"]
