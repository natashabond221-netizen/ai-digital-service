"""Вебхук Продамуса: подпись, идемпотентность, начисление квоты.

Главная опасность этого места — открыть доступ по чужому уведомлению.
Единственная преграда между «оплатил» и «получил даром» — подпись
секретным ключом, поэтому проверок здесь больше, чем логики.

Алгоритм подписи взят из работающей реализации `prodamuspy` и сверен с
официальной инструкцией Продамуса: form-поля с квадратными скобками
разворачиваются во вложенные структуры, затем
`json.dumps(ensure_ascii=False, separators=(',', ':'), sort_keys=True)`
и HMAC-SHA256 hex. Само поле подписи в данных не участвует — она
приходит заголовком `Sign`.
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import Base, Payment, Subscriber, User
from backend.services import prodamus

КЛЮЧ = "секретный-ключ-для-тестов"


@pytest.fixture()
def client(monkeypatch):
    from backend.db import session as sm
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "prodamus_secret_key", КЛЮЧ, raising=False)
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_, raising=False)
    monkeypatch.setattr(sm, "get_session", Session_, raising=False)
    from backend.main import app
    from backend.api import leads as leads_api

    def _db():
        s = Session_()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[leads_api.get_db] = _db
    with TestClient(app) as c:
        c._session_factory = Session_
        yield c
    app.dependency_overrides.clear()


def поля(sum_="3490", status="success", order_id="zakaz-1",
         email="ivan@mail.ru"):
    """Уведомление в том виде, в каком его шлёт Продамус (плоские поля)."""
    return {
        "date": "2026-09-21T12:00:00+03:00",
        "order_id": order_id,
        "order_num": "1",
        "domain": "studiodigital.payform.ru",
        "sum": sum_,
        "currency": "rub",
        "customer_email": email,
        "customer_phone": "+79000000000",
        "payment_type": "Банковская карта",
        "payment_status": status,
        "products[0][name]": "Песня и клип",
        "products[0][price]": sum_,
        "products[0][quantity]": "1",
        "products[0][sum]": sum_,
    }


def отправить(client, data, sign=None):
    """Шлёт уведомление, подписав его тем же алгоритмом, что и Продамус."""
    if sign is None:
        sign = prodamus.sign(prodamus.распаковать(data), КЛЮЧ)
    return client.post("/payments/prodamus/result", data=data,
                       headers={"Sign": sign})


# --- подпись ---

def test_подпись_совпадает_с_эталоном():
    """Алгоритм должен давать ровно то же, что реализация prodamuspy."""
    data = {"b": "2", "a": "1"}
    # Эталон: json.dumps(sort_keys=True, separators=(',',':')) = {"a":"1","b":"2"}
    import hashlib, hmac, json
    ожидание = hmac.new(
        КЛЮЧ.encode(),
        json.dumps({"a": "1", "b": "2"}, ensure_ascii=False,
                   separators=(',', ':'), sort_keys=True).encode(),
        hashlib.sha256).hexdigest()
    assert prodamus.sign(data, КЛЮЧ) == ожидание


def test_квадратные_скобки_разворачиваются_в_массив():
    """products[0][name] — это вложенная структура, а не плоский ключ.

    Без разворота подпись не сойдётся: Продамус считает её от вложенного
    JSON, и плоские ключи дали бы другую строку.
    """
    out = prodamus.распаковать({"products[0][name]": "Песня",
                                "products[0][price]": "490",
                                "sum": "490"})
    assert out["products"] == [{"name": "Песня", "price": "490"}]
    assert out["sum"] == "490"


def test_чужая_подпись_не_пускает(client):
    """Единственная преграда между «оплатил» и «получил даром»."""
    r = отправить(client, поля(), sign="0" * 64)
    assert r.status_code == 403
    db = client._session_factory()
    try:
        assert db.query(User).count() == 0, "доступ не выдан"
    finally:
        db.close()


def test_без_заголовка_подписи_не_пускает(client):
    r = client.post("/payments/prodamus/result", data=поля())
    assert r.status_code == 403


def test_подмена_суммы_ломает_подпись(client):
    """Платил 490, в уведомлении 7900 — подпись не сойдётся."""
    честные = поля(sum_="490")
    sign = prodamus.sign(prodamus.распаковать(честные), КЛЮЧ)
    подделка = dict(честные, sum="7900")
    r = отправить(client, подделка, sign=sign)
    assert r.status_code == 403


# --- начисление ---

def test_успешная_оплата_открывает_доступ(client):
    """Главное: заплатил — получил доступ и письмо."""
    from unittest.mock import AsyncMock, patch
    with patch("backend.api.payments.send_access_email",
               new=AsyncMock(return_value=True)) as письмо:
        r = отправить(client, поля(sum_="3490"))

    assert r.status_code == 200
    db = client._session_factory()
    try:
        user = db.query(User).one()
        assert user.email == "ivan@mail.ru"
        sub = db.get(Subscriber, user.subscriber_id)
        assert (sub.songs_limit, sub.clips_limit) == (1, 1), "связка 3490"
        assert db.query(Payment).one().status == "paid"
    finally:
        db.close()
    письмо.assert_awaited_once()


@pytest.mark.parametrize("сумма,песен,клипов", [
    ("490", 1, 0),     # песня
    ("1490", 0, 1),    # клип к готовой песне
    ("3490", 1, 1),    # связка
    ("7900", 8, 8),    # пакет ведущего
])
def test_тариф_определяется_по_сумме(client, сумма, песен, клипов):
    """Цены с лендинга: 490 / 1490 / 3490 / 7900."""
    from unittest.mock import AsyncMock, patch
    with patch("backend.api.payments.send_access_email",
               new=AsyncMock(return_value=True)):
        r = отправить(client, поля(sum_=сумма, order_id=f"z-{сумма}"))

    assert r.status_code == 200
    db = client._session_factory()
    try:
        sub = db.query(Subscriber).one()
        assert (sub.songs_limit, sub.clips_limit) == (песен, клипов)
    finally:
        db.close()


def test_повтор_уведомления_не_начисляет_дважды(client):
    """Продамус повторяет уведомление, пока не получит 200.

    Политику повторов они не раскрывают, поэтому идемпотентность
    обязательна независимо от их поведения.
    """
    from unittest.mock import AsyncMock, patch
    with patch("backend.api.payments.send_access_email",
               new=AsyncMock(return_value=True)) as письмо:
        r1 = отправить(client, поля())
        r2 = отправить(client, поля())

    assert r1.status_code == 200 and r2.status_code == 200
    db = client._session_factory()
    try:
        assert db.query(User).count() == 1, "человек один"
        assert db.query(Payment).count() == 1, "платёж один"
        sub = db.query(Subscriber).one()
        assert sub.songs_limit == 1, "квота не удвоилась"
    finally:
        db.close()
    assert письмо.await_count == 1, "второго письма не шлём"


def test_отменённый_платёж_доступа_не_даёт(client):
    """order_canceled — это не оплата."""
    r = отправить(client, поля(status="order_canceled"))
    assert r.status_code == 200, "приняли, чтобы не повторяли"
    db = client._session_factory()
    try:
        assert db.query(User).count() == 0, "доступ не выдан"
        assert db.query(Payment).one().status == "failed"
    finally:
        db.close()


def test_неизвестная_сумма_доступа_не_даёт(client):
    """Оплата на сумму, которой нет в тарифах, — разбираем руками.

    Молча начислить «что-то похожее» нельзя: цена ошибки — деньги.
    """
    from unittest.mock import AsyncMock, patch
    with patch("backend.api.payments.send_access_email",
               new=AsyncMock(return_value=True)):
        r = отправить(client, поля(sum_="777"))

    assert r.status_code == 200, "приняли, чтобы не повторяли"
    db = client._session_factory()
    try:
        assert db.query(User).count() == 0, "доступ не выдан"
        платёж = db.query(Payment).one()
        assert платёж.status == "manual", "помечен для разбора руками"
    finally:
        db.close()


def test_сбой_письма_не_отменяет_доступ(client):
    """Деньги списаны — доступ обязан остаться, даже если письмо не ушло."""
    from unittest.mock import AsyncMock, patch
    with patch("backend.api.payments.send_access_email",
               new=AsyncMock(return_value=False)):
        r = отправить(client, поля())

    assert r.status_code == 200, "Продамусу отвечаем успехом: деньги приняты"
    db = client._session_factory()
    try:
        assert db.query(User).count() == 1, "доступ выдан"
    finally:
        db.close()


def test_без_ключа_сервис_отказывает(client, monkeypatch):
    """Ненастроенный сервис обязан отказать, а не принимать всё подряд."""
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "prodamus_secret_key", None, raising=False)
    r = отправить(client, поля(), sign="0" * 64)
    assert r.status_code == 503


def test_редакция_документов_записывается(client):
    """В базу пишется редакция оферты, а не дата платежа.

    Без версии невозможно доказать, ЧТО именно человек принял: тексты
    оферты и политики со временем меняются, а согласие на трансграничную
    передачу взято ИМЕННО текстом оферты (пункт 8.2) — своей галочки
    Продамус добавить не позволяет.
    """
    from unittest.mock import AsyncMock, patch
    from backend.api.payments import DOCS_VERSION

    with patch("backend.api.payments.send_access_email",
               new=AsyncMock(return_value=True)):
        отправить(client, поля())

    db = client._session_factory()
    try:
        user = db.query(User).one()
        assert user.consent_docs_version == DOCS_VERSION
        assert user.consent_cross_border_at is not None, "согласие на США"
        assert user.consent_oferta_at is not None, "согласие с офертой"
    finally:
        db.close()
