"""Блок поздравлений: валидатор ремесла, переспрос, ручка.

Товар здесь — ПОДВОДКА ведущего, а не сам тост: тост произносит гость
своими словами. Поэтому проверяется, что подводка годна к произнесению
вслух, заканчивается прямой передачей слова и опирается на факт о
конкретном человеке, а не на штамп из сборника.
"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from unittest.mock import AsyncMock, patch

from backend.agents.contest import toast_nodes
from backend.agents.contest.config import ContestConfig, Craft, Toasts
from backend.agents.contest.schemas import Toast, ToastBlock
from backend.agents.contest.toast_validation import validate_toasts
from backend.core.llm_router import LLMChainExhaustedError
from backend.db.models import Base, ContestProgramRow

КОД = "letmein"


def _тост(pos: int = 1, **правки) -> Toast:
    """Годное поздравление, в которое тест вносит одну поломку."""
    данные = dict(
        position=pos,
        speaker=f"Артём, сын юбиляра (№{pos})",
        moment="через двадцать минут после начала банкета",
        minutes=3,
        announce=("Друзья, у каждого мастера есть тот, кто перенял его "
                  "хватку. Двадцать пять лет Михаил водил цех, а сегодня "
                  "своё дело ведёт его сын."),
        handover="Артём, вам слово!",
        theme="как отец учил держать слово перед людьми",
        personal_hook="Артём открыл свой автосервис, отец двадцать пять лет мастером цеха",
    )
    данные.update(правки)
    return Toast(**данные)


def _блок(*тосты: Toast) -> ToastBlock:
    """Блок со сходящимся хронометражем."""
    тосты = тосты or (_тост(1), _тост(2), _тост(3))
    return ToastBlock(
        event_summary="Юбилей Михаила, 50 лет",
        toasts=list(тосты),
        total_minutes=sum(t.minutes for t in тосты),
        closing=("Друзья, списков у меня нет — кто хочет поздравить, "
                 "поднимите руку, я подойду с микрофоном."))


# ---------------------------------------------------------------- валидатор

def test_годный_блок_проходит():
    """Эталон не должен ловить ложных срабатываний."""
    assert validate_toasts(_блок(), banned=[]) == []


def test_без_закрытия_блока_это_брак():
    """Без явного закрытия зал ждёт вызова и вечер не идёт дальше.

    Типовая ошибка начинающих: официальная часть не кончается, гости
    сидят и ждут, когда назовут их.
    """
    блок = _блок()
    блок.closing = ""
    ошибки = validate_toasts(блок, banned=[])
    assert any("closing" in e for e in ошибки)


def test_нет_передачи_слова_ловится():
    """Размытый финал оставляет гостя в неуверенности: его очередь или нет."""
    ошибки = validate_toasts(
        _блок(_тост(1, handover=""), _тост(2), _тост(3)), banned=[])
    assert any("передачи слова" in e for e in ошибки)


def test_подводка_пометкой_вместо_речи_ловится():
    """«Ведущий представляет гостя» — это не речь, её нельзя произнести."""
    ошибки = validate_toasts(
        _блок(_тост(1, announce="Ведущий представляет"), _тост(2), _тост(3)),
        banned=[])
    assert any("речь ведущего" in e for e in ошибки)


def test_пустой_хук_это_шаблон():
    """Подводка без факта о человеке подойдёт любому празднику."""
    ошибки = validate_toasts(
        _блок(_тост(1, personal_hook=""), _тост(2), _тост(3)), banned=[])
    assert any("personal_hook" in e for e in ошибки)


def test_штамп_отбивается_по_словарю():
    """«За нас, за газ» — признак того, что ведущий не готовился."""
    ошибки = validate_toasts(
        _блок(_тост(1, announce="Ну что, друзья, за нас, за газ, поехали дальше и вперёд"),
              _тост(2), _тост(3)),
        banned=["за нас, за газ"])
    assert any("за нас, за газ" in e for e in ошибки)


def test_штамп_ловится_в_подсказке_темы():
    """Штамп прячется не только в подводке — сверяем все текстовые поля."""
    ошибки = validate_toasts(
        _блок(_тост(1, theme="пожелать здоровья, счастья, успехов"),
              _тост(2), _тост(3)),
        banned=["здоровья, счастья, успехов"])
    assert any("здоровья" in e for e in ошибки)


def test_один_человек_дважды_ловится():
    """Двойное слово одному — обида остальным и признак, что модель зациклилась."""
    ошибки = validate_toasts(
        _блок(_тост(1, speaker="Артём, сын"), _тост(2, speaker="Артём, сын"),
              _тост(3)),
        banned=[])
    assert any("дважды" in e for e in ошибки)


def test_перебор_поздравлений_ловится():
    """Больше двенадцати — вечер превращается в череду тостов."""
    тосты = [_тост(i) for i in range(1, 14)]
    ошибки = validate_toasts(
        ToastBlock(event_summary="перебор", toasts=тосты,
                   total_minutes=sum(t.minutes for t in тосты),
                   closing="Списков нет, кто хочет — поднимите руку, подойду"),
        banned=[])
    assert any("≤12" in e for e in ошибки)


def test_слишком_долгий_тост_ловится():
    """Тост длится минуту, предел с подводкой — пять."""
    ошибки = validate_toasts(
        _блок(_тост(1, minutes=20), _тост(2), _тост(3)), banned=[])
    assert any("вне рамок" in e for e in ошибки)


def test_разошедшийся_хронометраж_ловится():
    """Ведущий верстает вечер по минутам."""
    блок = _блок()
    блок.total_minutes = 999
    assert any("total_minutes" in e for e in validate_toasts(блок, banned=[]))


# ------------------------------------------------------------------ переспрос

class _Роутер:
    """Роутер-заглушка: отдаёт заготовленные ответы по очереди."""

    def __init__(self, ответы: list[str]):
        self.ответы = ответы
        self.запросы: list[str] = []

    async def acomplete(self, prompt: str, **kw) -> str:  # noqa: ARG002
        self.запросы.append(prompt)
        return self.ответы[min(len(self.запросы) - 1, len(self.ответы) - 1)]


def _конфиг(banned: list[str] | None = None) -> ContestConfig:
    return ContestConfig(craft=Craft(),
                         toasts=Toasts(rules=["правило"], banned=banned or []))


def _ответ(**правки) -> str:
    данные = json.loads(_блок().model_dump_json())
    for ключ, значение in правки.items():
        данные["toasts"][0][ключ] = значение
    return json.dumps(данные, ensure_ascii=False)


def test_годный_ответ_с_первой_попытки():
    """Хороший блок не должен вызывать лишних платных переспросов."""
    роутер = _Роутер([_ответ()])
    итог = asyncio.run(toast_nodes.build_toasts_node(
        {"event": "birthday"}, router=роутер, cfg=_конфиг()))
    assert итог["errors"] == [] and итог["attempts"] == 1


def test_брак_вызывает_переспрос():
    """Второй запрос несёт прошлый ответ и список претензий."""
    роутер = _Роутер([_ответ(handover=""), _ответ()])
    итог = asyncio.run(toast_nodes.build_toasts_node(
        {"event": "birthday"}, router=роутер, cfg=_конфиг()))
    assert итог["errors"] == [] and итог["attempts"] == 2
    assert "ЧТО НЕ ТАК" in роутер.запросы[1]


def test_упорный_брак_отдаёт_лучшее_с_пометками():
    """Блок с пометками полезнее пустого экрана за день до праздника."""
    роутер = _Роутер([_ответ(personal_hook="")])
    итог = asyncio.run(toast_nodes.build_toasts_node(
        {"event": "birthday"}, router=роутер, cfg=_конфиг()))
    assert итог["block"] is not None
    assert any("personal_hook" in e for e in итог["errors"])


# ---------------------------------------------------------------- ручка

@pytest.fixture()
def client(monkeypatch):
    from backend.db import session as sm

    monkeypatch.setenv("CLIP_INVITE_CODE", КОД)
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_, raising=False)

    from backend.api import contests as contests_api, studio as studio_api
    from backend.main import app

    def _db():
        s = Session_()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[studio_api.get_db] = _db
    app.dependency_overrides[contests_api.get_db] = _db
    with TestClient(app) as c:
        c._session_factory = Session_
        yield c
    app.dependency_overrides.clear()


def _программа(client, subscriber_id=None) -> str:
    db = client._session_factory()
    try:
        row = ContestProgramRow(
            event="birthday",
            brief={"event": "birthday", "facts": ["мастер цеха"]},
            program={"event_summary": "Юбилей", "slots": []}, errors=[],
            subscriber_id=subscriber_id)
        db.add(row)
        db.commit()
        return str(row.id)
    finally:
        db.close()


def test_ручка_требует_доступа(client):
    """Платный вызов и ПДн вечера — только своим."""
    pid = _программа(client)
    assert client.post(f"/studio/contests/{pid}/toasts", json={}).status_code == 401


def test_поздравления_кладутся_к_тому_же_вечеру(client):
    """Бриф берётся от программы — второй раз факты вводить не надо."""
    pid = _программа(client)
    итог = {"block": json.loads(_блок().model_dump_json()), "errors": [],
            "attempts": 1}
    with patch("backend.api.contests.build_toasts_node",
               new=AsyncMock(return_value=итог)) as узел:
        r = client.post(f"/studio/contests/{pid}/toasts?invite={КОД}", json={})
    assert r.status_code == 200
    # Бриф уехал в агента от программы, а не пустой.
    assert узел.call_args.args[0]["facts"] == ["мастер цеха"]
    assert r.json()["toasts"]["event_summary"] == "Юбилей Михаила, 50 лет"


def test_чтение_программы_отдаёт_и_поздравления(client):
    """Ведущий открывает вечер целиком, а не двумя запросами."""
    pid = _программа(client)
    итог = {"block": json.loads(_блок().model_dump_json()), "errors": [],
            "attempts": 1}
    with patch("backend.api.contests.build_toasts_node",
               new=AsyncMock(return_value=итог)):
        client.post(f"/studio/contests/{pid}/toasts?invite={КОД}", json={})

    r = client.get(f"/studio/contests/{pid}?invite={КОД}")
    assert r.status_code == 200
    assert r.json()["toasts"]["event_summary"] == "Юбилей Михаила, 50 лет"


def test_чужой_вечер_не_даёт_заказать_поздравления(client):
    """Приватность та же, что у чтения программы."""
    from backend.core import access

    db = client._session_factory()
    try:
        подписчик, _ = access.grant_access(
            db, email="чужой@studio.local", name="Чужой", tariff="host",
            consents={"oferta": True, "pd": True, "cross_border": True})
        sid = подписчик.id
    finally:
        db.close()
    pid = _программа(client, subscriber_id=sid)
    r = client.post(f"/studio/contests/{pid}/toasts?invite={КОД}", json={})
    assert r.status_code == 404


def test_llm_недоступен_даёт_503(client):
    """Сбой цепочки — внятное «попробуйте позже»."""
    pid = _программа(client)
    with patch("backend.api.contests.build_toasts_node",
               new=AsyncMock(side_effect=LLMChainExhaustedError("content", "down"))):
        r = client.post(f"/studio/contests/{pid}/toasts?invite={КОД}", json={})
    assert r.status_code == 503


def test_перебор_числа_поздравлений_отбивается(client):
    """Больше двенадцати — правило ремесла, а не вкус."""
    pid = _программа(client)
    r = client.post(f"/studio/contests/{pid}/toasts?invite={КОД}",
                    json={"count": 50})
    assert r.status_code == 422


def test_бюджет_поздравлений_растёт_с_заказом():
    """Та же грабля, что у конкурсов: жёсткий потолок рвал большой заказ."""
    мало, _ = toast_nodes.budget_for(3)
    много, _ = toast_nodes.budget_for(12)
    assert мало < много
    assert много <= toast_nodes.MAX_TOKENS_CAP


def test_обрыв_поздравлений_не_переспрашивается():
    """Три платные попытки на одном и том же обрыве — деньги впустую."""
    роутер = _Роутер(['{"event_summary": "ок", "toasts": [{"speaker": "обрыв'])
    итог = asyncio.run(toast_nodes.build_toasts_node(
        {"event": "birthday"}, router=роутер, cfg=_конфиг(), count=12))
    assert len(роутер.запросы) == 1
    assert "не уместила" in итог["errors"][0]
