"""Разборы заказчиков (prospects) — приём от скилла /b2b-kp и выбор зацепок."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.db.models import Base, Prospect, ProspectStatus
from backend.main import app
from tests.conftest import register_sqlite_json_merge


@pytest.fixture()
def db_factory():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)


@pytest.fixture()
def client(db_factory):
    def _get_db():
        with db_factory() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _no_telegram(monkeypatch):
    """Резюме в Telegram — фоновая задача с настоящей БД; в тестах API глушим."""
    import backend.services.prospect_telegram as pt

    async def _noop(pid):
        return None
    monkeypatch.setattr(pt, "notify_new_prospect", _noop)


ZM = {
    "source": "2gis", "source_id": "2252329095319480",
    "name": "Золотой мебельщик", "city": "Пермь",
    "website": "https://zolotoi-mebelshchik.ru/", "email": "mr.mebel2014@mail.ru",
    "inn": "5948995170",
    "summary": "Связь держится на двух менеджерах в рабочие часы; цена по запросу.",
    "razbor": {"root": "связь на двух людях",
               "hooks": [{"n": 1, "title": "Ответ и расчёт сразу в Jivo и WhatsApp"},
                         {"n": 2, "title": "Статус заказа и рекламации"}],
               "approaches": [{"code": "А"}, {"code": "Б"}], "recommended": "А"},
    "razbor_md": "# Золотой мебельщик\n...",
}


def test_разбор_принимается_и_виден_в_списке(client, db_factory):
    r = client.post("/leads/prospects", json=ZM)
    assert r.status_code == 200
    assert r.json()["status"] == "researched"
    items = client.get("/leads/prospects").json()["items"]
    assert [i["name"] for i in items] == ["Золотой мебельщик"]
    assert items[0]["razbor"]["hooks"][0]["n"] == 1


def test_повторный_разбор_обновляет_а_не_дублирует(client, db_factory):
    client.post("/leads/prospects", json=ZM)
    client.post("/leads/prospects", json={**ZM, "summary": "новое резюме"})
    with db_factory() as s:
        rows = s.scalars(select(Prospect)).all()
        assert len(rows) == 1 and rows[0].summary == "новое резюме"


def test_выбор_зацепок_и_захода(client, db_factory):
    pid = client.post("/leads/prospects", json=ZM).json()["id"]
    r = client.post(f"/leads/prospects/{pid}/choice", json={"hooks": [1], "approach": "А"})
    assert r.status_code == 200
    with db_factory() as s:
        p = s.get(Prospect, __import__("uuid").UUID(pid))
        assert p.status == ProspectStatus.CHOSEN
        assert p.choice == {"hooks": [1], "approach": "А", "note": None}


def test_выбор_несуществующей_зацепки_отклоняется(client):
    pid = client.post("/leads/prospects", json=ZM).json()["id"]
    r = client.post(f"/leads/prospects/{pid}/choice", json={"hooks": [7], "approach": "А"})
    assert r.status_code == 422


def test_фильтр_по_статусу(client):
    pid = client.post("/leads/prospects", json=ZM).json()["id"]
    client.post("/leads/prospects", json={**ZM, "source_id": "1", "name": "Рондо"})
    client.post(f"/leads/prospects/{pid}/choice", json={"hooks": [1], "approach": "А"})
    names = [i["name"] for i in client.get("/leads/prospects?status=researched").json()["items"]]
    assert names == ["Рондо"]


def test_письмо_и_кп_ложатся_в_карточку_разбора(client, db_factory):
    pid = client.post("/leads/prospects", json=ZM).json()["id"]
    client.post(f"/leads/prospects/{pid}/choice", json={"hooks": [1], "approach": "А"})
    letters = {"variants": [{"approach": "А", "subject": "Заявки вечером", "body": "Здравствуйте!"}],
               "recommended": "А", "kp_html": "<html>КП</html>"}
    r = client.put(f"/leads/prospects/{pid}/letters", json=letters)
    assert r.status_code == 200
    item = client.get("/leads/prospects").json()["items"][0]
    assert item["status"] == "drafted"
    assert item["letters"]["variants"][0]["subject"] == "Заявки вечером"
    assert item["letters"]["kp_html"] == "<html>КП</html>"


def test_письмо_без_вариантов_отклоняется(client):
    pid = client.post("/leads/prospects", json=ZM).json()["id"]
    assert client.put(f"/leads/prospects/{pid}/letters", json={"variants": []}).status_code == 422


def test_резюме_в_telegram_только_для_нового_разбора(client, monkeypatch):
    import backend.services.prospect_telegram as pt
    calls = []

    async def _notify(pid):
        calls.append(pid)
    monkeypatch.setattr(pt, "notify_new_prospect", _notify)
    client.post("/leads/prospects", json=ZM)
    client.post("/leads/prospects", json={**ZM, "summary": "обновили"})
    assert len(calls) == 1



def test_разбор_из_очереди_hunter(client, db_factory, monkeypatch):
    """03.11: компания из очереди после разбора — researched, Telegram, карточка 2ГИС сохраняется."""
    import backend.services.prospect_telegram as pt
    calls = []

    async def _notify(pid):
        calls.append(pid)
    monkeypatch.setattr(pt, "notify_new_prospect", _notify)
    with db_factory() as s:
        s.add(Prospect(source="2gis", source_id=ZM["source_id"], name="ЗМ", status=ProspectStatus.QUEUED,
                       razbor={"card": {"rating": 4.2}}))
        s.commit()
    item = client.post("/leads/prospects", json=ZM).json()
    assert item["status"] == "researched" and len(calls) == 1
    assert item["razbor"]["card"] == {"rating": 4.2} and item["razbor"]["hooks"][0]["n"] == 1


def test_замечания_проверки_текста_видны_в_карточке(client, db_factory):
    """Письмо через панель не блокируется — замечания сохраняются для Михаила."""
    pid = client.post("/leads/prospects", json=ZM).json()["id"]
    r = client.put(f"/leads/prospects/{pid}/letters", json={
        "variants": [{"approach": "А", "subject": "Тема", "body": "Вы видели, что у вас нет записи?"}],
        "recommended": "А", "kp_html": "<p>КП</p>"})
    assert r.status_code == 200
    assert any("видели" in x for x in r.json()["letters"]["check"]["А"])


def _queued(db_factory, website="https://zm.ru/") -> str:
    with db_factory() as s:
        p = Prospect(source="2gis", source_id="q1", name="Очередь", status=ProspectStatus.QUEUED,
                     website=website, razbor={"card": {"rating": 4.2}})
        s.add(p)
        s.commit()
        return str(p.id)


def test_кнопка_разобрать_помечает_карточку_очереди(client, db_factory):
    """16.11: Михаил сам отбирает карточки Hunter для разбора, исполнитель берёт только их."""
    pid = _queued(db_factory)
    r = client.post(f"/leads/prospects/{pid}/research")
    assert r.status_code == 200 and r.json()["razbor"]["research_requested_at"]
    assert r.json()["razbor"]["card"] == {"rating": 4.2}


def test_разобрать_можно_только_очередь_с_сайтом(client, db_factory):
    assert client.post(f"/leads/prospects/{_queued(db_factory, website=None)}/research").status_code == 422
    pid = client.post("/leads/prospects", json=ZM).json()["id"]
    assert client.post(f"/leads/prospects/{pid}/research").status_code == 409


def test_зацепки_без_номера_нумеруются_по_месту(client, db_factory):
    """16.11: разбор «СВ-детейлинг» пришёл с зацепками без «n» — панель падала KeyError, у бота не было кнопок."""
    from backend.api.prospects import numbered_hooks
    assert numbered_hooks({"hooks": [{"title": "а"}, {"n": 5, "title": "б"}]}) == [(1, {"title": "а"}), (5, {"n": 5, "title": "б"})]
    body = {**ZM, "source_id": "nohooks", "razbor": {**ZM["razbor"], "hooks": [{"title": "Сроки"}, {"title": "Выбор услуг"}]}}
    item = client.post("/leads/prospects", json=body).json()
    assert [h["n"] for h in item["razbor"]["hooks"]] == [1, 2]
    assert client.post(f"/leads/prospects/{item['id']}/choice", json={"hooks": [2], "approach": "А"}).status_code == 200


def test_разбор_без_заходов_выбор_с_заходом_А(client):
    """16.11 «СВ-детейлинг»: у разбора нет заходов — «Берём в работу» была неактивна."""
    body = {**ZM, "source_id": "noappr", "razbor": {"hooks": [{"n": 1, "title": "Сроки"}]}}
    pid = client.post("/leads/prospects", json=body).json()["id"]
    assert client.post(f"/leads/prospects/{pid}/choice", json={"hooks": [1], "approach": "А"}).status_code == 200
