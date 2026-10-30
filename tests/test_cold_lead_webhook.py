from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.db.models import Base, InboundLead, InboundStatus, Lead
from backend.main import app
from tests.conftest import register_sqlite_json_merge

# Живой посетитель: скрипт страницы шлёт ft — сколько мс форма была открыта.
HUMAN = {"ft": "5000"}


@pytest.fixture()
def db_factory():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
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
def _isolate():
    # MX всегда ок; rate-bucket сбрасывается между тестами (модульное состояние);
    # _notify_operator замокан (async), чтобы уведомления не дёргали реальную отправку.
    import backend.api.webhooks as wh
    wh._RATE_BUCKET.clear()
    async def _noop(*a, **k):
        return None
    with patch("backend.api.webhooks.has_mx_record", return_value=True), \
         patch("backend.api.webhooks._notify_operator", side_effect=_noop):
        yield
    wh._RATE_BUCKET.clear()


def test_branch_b_no_inn_creates_inbound(client, db_factory):
    r = client.post("/webhooks/cold-lead", data={**HUMAN, 
        "email": "cold@example.ru", "type": "assistant",
        "qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000",
        "utm_source": "yandex", "utm_campaign": "test",
    })
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "accepted_branch_b"
    assert body["computed_roi_rub"] is not None  # посчитан на бэке
    with db_factory() as s:
        rows = s.scalars(select(InboundLead)).all()
        assert len(rows) == 1
        assert rows[0].status == InboundStatus.NEW
        assert rows[0].utm.get("utm_source") == "yandex"
        leads = s.scalars(select(Lead)).all()
        assert leads == []  # в leads ничего


def test_branch_a_valid_inn_creates_lead_briefed_no_email(client, db_factory):
    async def _resolve(*a, **k): return ("assistant", "62.01")
    async def _audit(*a, **k): return {"status": "accepted", "new_stage": "briefed"}
    async def _pain(*a, **k): return None
    async def _notify(*a, **k): return None
    with patch("backend.api.webhooks.resolve_niche_by_inn", side_effect=_resolve), \
         patch("backend.api.webhooks.process_audit_async", side_effect=_audit), \
         patch("backend.api.webhooks.map_pain", side_effect=_pain) as p_pain, \
         patch("backend.api.webhooks._notify_branch_a", side_effect=_notify) as p_notify:
        r = client.post("/webhooks/cold-lead", data={**HUMAN, 
            "email": "ceo@firma.ru", "inn": "7700000000", "type": "assistant",
            "qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000",
        })
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "accepted_branch_a"
    assert body["computed_roi_rub"] is not None
    assert body["lead_inn"] == "7700000000"
    p_pain.assert_called_once()          # pitch сгенерён
    p_notify.assert_called_once()        # оператор уведомлён (Замечание 3б)
    with db_factory() as s:
        assert s.scalars(select(InboundLead)).all() == []  # в inbound пусто


def test_branch_a_map_pain_failure_still_returns_roi(client, db_factory):
    # Замечание 3а: падение map_pain не ломает показ ROI посетителю
    async def _resolve(*a, **k): return ("assistant", "62.01")
    async def _audit(*a, **k): return {"status": "accepted", "new_stage": "briefed"}
    async def _pain_boom(*a, **k): raise RuntimeError("LLM down")
    async def _notify(*a, **k): return None
    with patch("backend.api.webhooks.resolve_niche_by_inn", side_effect=_resolve), \
         patch("backend.api.webhooks.process_audit_async", side_effect=_audit), \
         patch("backend.api.webhooks.map_pain", side_effect=_pain_boom), \
         patch("backend.api.webhooks._notify_branch_a", side_effect=_notify):
        r = client.post("/webhooks/cold-lead", data={**HUMAN, 
            "email": "ceo@firma.ru", "inn": "7700000000", "type": "assistant",
            "qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000",
        })
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "accepted_branch_a"
    assert body["computed_roi_rub"] is not None  # ROI показан, несмотря на падение pitch


def test_invalid_inn_goes_branch_b_not_400(client, db_factory):
    r = client.post("/webhooks/cold-lead", data={**HUMAN, 
        "email": "x@example.ru", "inn": "123", "type": "legal",
        "qrl1_docs_per_month": "50", "qrl2_minutes_per_doc": "45", "qrl3_hourly_rate": "1500",
    })
    assert r.status_code == 200
    assert r.json()["status"] == "accepted_branch_b"


def test_no_mx_rejected(client, db_factory):
    with patch("backend.api.webhooks.has_mx_record", return_value=False):
        r = client.post("/webhooks/cold-lead", data={**HUMAN, "email": "x@bad.tld"})
    assert r.status_code == 200
    assert r.json()["status"] == "rejected_mx"
    with db_factory() as s:
        assert s.scalars(select(InboundLead)).all() == []


def test_dedup_same_email_updates_not_creates(client, db_factory):
    payload = {**HUMAN, "email": "dup@example.ru", "type": "assistant",
               "qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000"}
    client.post("/webhooks/cold-lead", data=payload)
    payload["qra1_hours_per_day"] = "5"
    r2 = client.post("/webhooks/cold-lead", data=payload)
    assert r2.json()["status"] == "duplicate"
    with db_factory() as s:
        assert len(s.scalars(select(InboundLead)).all()) == 1


# ─── аудит 02.10.2026: общий суточный потолок DaData/LLM ───

def test_за_суточным_потолком_инн_не_уходит_в_dadata_и_llm(client, db_factory, monkeypatch):
    """Лимит по IP бесполезен (адрес nginx, счётчик в памяти воркера) —
    платные вызовы ветки A держит общий потолок в БД. Заявка не теряется:
    уходит в inbound, как без ИНН."""
    import backend.api.webhooks as wh
    monkeypatch.setattr(wh, "WEBHOOK_PAID_DAILY_LIMIT", 1)
    async def _resolve(*a, **k): return ("assistant", "62.01")
    async def _audit(*a, **k): return {"status": "accepted", "new_stage": "briefed"}
    async def _none(*a, **k): return None
    form = {**HUMAN, "email": "ceo@firma.ru", "inn": "7700000000", "type": "assistant"}
    with patch("backend.api.webhooks.resolve_niche_by_inn", side_effect=_resolve) as res, \
         patch("backend.api.webhooks.process_audit_async", side_effect=_audit), \
         patch("backend.api.webhooks.map_pain", side_effect=_none) as pain, \
         patch("backend.api.webhooks._notify_branch_a", side_effect=_none):
        first = client.post("/webhooks/cold-lead", data=form).json()
        second = client.post("/webhooks/cold-lead",
                             data={**form, "email": "b@firma.ru"}).json()
    assert first["status"] == "accepted_branch_a"
    assert second["status"] == "accepted_branch_b"
    assert res.call_count == 1 and pain.call_count == 1
    with db_factory() as s:
        assert len(s.scalars(select(InboundLead)).all()) == 1


def test_uvicorn_за_nginx_видит_настоящий_адрес_клиента():
    """Dockerfile: proxy-headers с доверием к адресу nginx в докер-сети.

    nginx дописывает адрес клиента в КОНЕЦ X-Forwarded-For
    ($proxy_add_x_forwarded_for), начало строки подделывается клиентом —
    поэтому '*' нельзя (uvicorn тогда берёт самый левый адрес)."""
    import re
    from pathlib import Path
    from uvicorn.middleware.proxy_headers import _TrustedHosts
    cmd = (Path(__file__).parents[1] / "Dockerfile").read_text()
    m = re.search(r'"--forwarded-allow-ips=([^"]+)"', cmd)
    assert m and "--proxy-headers" in cmd
    assert m.group(1) != "*"
    trusted = _TrustedHosts(m.group(1))
    # Соединение приходит от шлюза докер-сети (docker-proxy).
    assert "172.18.0.1" in trusted
    assert trusted.get_trusted_client_address("6.6.6.6, 5.5.5.5")[0] \
        == "5.5.5.5"


# ─── 30.10.2026: спам-бот слал форму главной напрямую, минуя страницу ───

# Заявка, пришедшая 29.10: POST прямо на адрес формы (есть agree и submit,
# которые скрипт страницы не шлёт), текст на гавайском «хочу узнать цену».
BOT_29_10 = {"email": "aveyekoha655@gmail.com", "agree": "on", "submit": "",
             "comment": "Aloha, makemake wau eʻike i kāu kumukūʻai."}


def _notify_calls():
    import backend.api.webhooks as wh
    return wh._notify_operator.call_args_list


@pytest.mark.parametrize("payload", [
    BOT_29_10,                                                       # без метки времени
    {**BOT_29_10, "ft": "800"},                                      # заполнил быстрее 3 с
    {**HUMAN, "email": "a@b.ru", "name": "Иван", "website": "x.ru"},  # заполнил ловушку
])
def test_подозрительная_заявка_в_спам_без_telegram(client, db_factory, payload):
    """30.10: живая заявка со старой страницы из кэша браузера (без ft) была
    выброшена молча. Теперь подозрительное не теряется — лежит со статусом spam."""
    r = client.post("/webhooks/cold-lead", data=payload)
    assert r.status_code == 200
    assert r.json()["status"] == "accepted_branch_b"  # боту не подсказываем
    with db_factory() as s:
        row = s.scalars(select(InboundLead)).one()
        assert row.status == InboundStatus.SPAM
        assert row.roi_answers["spam_reason"] in ("no_fill_time", "too_fast", "honeypot")
        assert row.email == payload["email"]
    assert _notify_calls() == []


def test_спам_не_мешает_живой_заявке_с_той_же_почтой(client, db_factory):
    client.post("/webhooks/cold-lead", data={"email": "ivan@firma.ru", "comment": "старая страница"})
    r = client.post("/webhooks/cold-lead", data={**HUMAN, "email": "ivan@firma.ru", "name": "Иван"})
    assert r.json()["status"] == "accepted_branch_b" and r.json()["inbound_id"]
    assert len(_notify_calls()) == 1


def test_заявка_главной_уведомление_с_именем_телефоном_и_комментарием(client, db_factory):
    r = client.post("/webhooks/cold-lead", data={
        **HUMAN, "name": "Иван", "email": "ivan@firma.ru", "phone": "@ivan_tg",
        "need": "AI-бот, amoCRM / Битрикс24", "comment": "Нужен бот для записи",
        "utm_source": "site_home",
    })
    assert r.json()["status"] == "accepted_branch_b"
    with db_factory() as s:
        row = s.scalars(select(InboundLead)).one()
        assert row.name == "Иван" and row.phone == "@ivan_tg"
        assert "ft" not in row.roi_answers  # служебное поле не в анкете
    (subject, body), _ = _notify_calls()[0]
    assert subject == "Новая заявка с сайта"
    for part in ("Иван", "ivan@firma.ru", "@ivan_tg", "AI-бот", "Нужен бот для записи", "site_home"):
        assert part in body
    assert "None" not in body and "ИНН" not in body


def test_спам_виден_в_панели_отдельно(client):
    client.post("/webhooks/cold-lead", data=BOT_29_10)
    assert client.get("/inbound").json()["items"] == []
    spam = client.get("/inbound?status=spam").json()["items"]
    assert [i["email"] for i in spam] == ["aveyekoha655@gmail.com"]


def test_повторная_заявка_шлёт_telegram_и_поднимается_наверх(client, db_factory):
    """30.10: заявка Михаила на почту с июльской заявкой ушла в duplicate —
    без Telegram и с датой 06.07 внизу списка."""
    client.post("/webhooks/cold-lead", data={**HUMAN, "email": "old@firma.ru", "name": "Старый"})
    client.post("/webhooks/cold-lead", data={**HUMAN, "email": "other@firma.ru", "name": "Другой"})
    r = client.post("/webhooks/cold-lead", data={**HUMAN, "email": "old@firma.ru", "name": "Иван",
                                                  "phone": "@ivan", "comment": "хочу сайт с ботом"})
    assert r.json()["status"] == "duplicate"
    (subject, body), _ = _notify_calls()[-1]
    assert subject == "Повторная заявка с сайта"
    assert "Первая заявка:" in body and "хочу сайт с ботом" in body and "@ivan" in body
    old = [i for i in client.get("/inbound").json()["items"] if i["email"] == "old@firma.ru"]
    assert old[0]["name"] == "Иван" and old[0]["phone"] == "@ivan"


def test_список_входящих_по_последней_активности(client, db_factory):
    from datetime import datetime, timezone
    client.post("/webhooks/cold-lead", data={**HUMAN, "email": "a@firma.ru"})
    client.post("/webhooks/cold-lead", data={**HUMAN, "email": "b@firma.ru"})
    with db_factory() as s:
        a = s.scalars(select(InboundLead).where(InboundLead.email == "a@firma.ru")).one()
        a.last_activity_at = datetime(2030, 1, 1, tzinfo=timezone.utc)
        s.commit()
    assert [i["email"] for i in client.get("/inbound").json()["items"]] == ["a@firma.ru", "b@firma.ru"]


def test_во_входящих_видна_переписка_из_чата(client, db_factory):
    """30.10: в карточке заявки из чата было «{}» — переписку искать в другой вкладке."""
    from backend.db.models import ChatMessage, ChatSession
    with db_factory() as s:
        lead = InboundLead(email="chat@firma.ru", name="Анна", roi_answers={}, utm={"utm_source": "chat_widget"})
        s.add(lead); s.flush()
        chat = ChatSession(lead_id=lead.id); s.add(chat); s.flush()
        # Как в /chat/message: вопрос и ответ одной транзакцией, время одинаковое;
        # ответ добавлен первым — порядок не должен зависеть от вставки.
        from datetime import datetime, timezone
        same = datetime(2026, 10, 30, 10, 0, tzinfo=timezone.utc)
        s.add_all([ChatMessage(session_id=chat.id, role="assistant", content="Расскажите про поток заявок", created_at=same),
                   ChatMessage(session_id=chat.id, role="user", content="Нужен бот для записи", created_at=same)])
        s.commit()
    item = client.get("/inbound").json()["items"][0]
    assert [m["content"] for m in item["chat"]] == ["Нужен бот для записи", "Расскажите про поток заявок"]
    assert item["chat"][0]["role"] == "user"
