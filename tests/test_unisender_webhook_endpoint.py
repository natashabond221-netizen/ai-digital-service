"""Существующий /webhooks/unisender теперь пишет в email_events.

Эти тесты проверяют только новый поведенческий слой (запись в email_events
+ маппинг event_name). Существующая авторизация X-Auth-Token и stage-логика
из Sprint 4 покрываются отдельным test-suite — мы не дублируем.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.core.settings import settings
from backend.db.models import Base, EmailEvent, Lead, LeadStage
from backend.main import app
from tests.conftest import register_sqlite_json_merge


TOKEN = "test_unisender_token_abc123"


@pytest.fixture()
def db_session_factory():
    # StaticPool keeps a single connection alive for the lifetime of the engine,
    # so all sessions (both fixture setup and the endpoint under test) share the
    # same in-memory SQLite database.
    # register_sqlite_json_merge patches the SQLite `||` operator → `_json_merge`
    # so the existing `Lead.enrichment.op("||")(payload_jsonb)` in the webhook
    # endpoint produces valid merged JSON instead of invalid string concatenation.
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    with SessionLocal() as s:
        s.add_all([
            Lead(inn="1111111111", name="Жив-ООО", stage=LeadStage.SENT,
                 email="alive@example.ru"),
            Lead(inn="2222222222", name="Горячий", stage=LeadStage.REPLIED_HOT,
                 email="hot@example.ru"),
        ])
        s.commit()
    yield SessionLocal


@pytest.fixture()
def client(db_session_factory, monkeypatch) -> TestClient:
    monkeypatch.setattr(settings, "unisender_webhook_secret", TOKEN)

    def _get_db():
        with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _build_payload(event_id: str | None, event_name: str, inn: str) -> dict:
    """UniSender Go batch формат. event_id может быть None для legacy-событий."""
    ev: dict = {
        "event_name": event_name,
        "event_data": {
            "metadata": {"inn": inn, "lead_name": "Тест"},
            "job_id": "job_xyz",
            "email": "test@example.ru",
            "delivery_info": {
                "delivery_subevent_timestamp": int(
                    datetime(2026, 5, 25, 12, 0, tzinfo=timezone.utc).timestamp()
                ),
            },
        },
    }
    if event_id is not None:
        ev["event_id"] = event_id
    return {"events_by_user": [{"events": [ev]}]}


def _headers() -> dict:
    return {"X-Auth-Token": TOKEN, "Content-Type": "application/json"}


def test_opened_event_inserts_to_email_events(client, db_session_factory) -> None:
    payload = _build_payload("e_001", "opened", "1111111111")
    resp = client.post("/webhooks/unisender", content=json.dumps(payload).encode(), headers=_headers())
    assert resp.status_code == 200

    with db_session_factory() as s:
        row = s.get(EmailEvent, "e_001")
        assert row is not None
        assert row.event_type == "opened"
        assert row.inn == "1111111111"


def test_duplicate_event_id_no_second_insert(client, db_session_factory) -> None:
    payload = _build_payload("e_002", "opened", "1111111111")
    body = json.dumps(payload).encode()
    r1 = client.post("/webhooks/unisender", content=body, headers=_headers())
    r2 = client.post("/webhooks/unisender", content=body, headers=_headers())
    assert r1.status_code == 200 and r2.status_code == 200

    with db_session_factory() as s:
        rows = s.scalars(select(EmailEvent).where(EmailEvent.event_id == "e_002")).all()
        assert len(rows) == 1


def test_hard_bounce_maps_to_hard_bounced_event_type(client, db_session_factory) -> None:
    """UniSender Sprint-4-style имя `hard_bounce` → email_events.event_type='hard_bounced'."""
    payload = _build_payload("e_003", "hard_bounce", "1111111111")
    resp = client.post("/webhooks/unisender", content=json.dumps(payload).encode(), headers=_headers())
    assert resp.status_code == 200

    with db_session_factory() as s:
        row = s.get(EmailEvent, "e_003")
        assert row is not None
        assert row.event_type == "hard_bounced"


def test_spam_maps_to_spam_complaint(client, db_session_factory) -> None:
    payload = _build_payload("e_004", "spam", "1111111111")
    resp = client.post("/webhooks/unisender", content=json.dumps(payload).encode(), headers=_headers())
    assert resp.status_code == 200

    with db_session_factory() as s:
        row = s.get(EmailEvent, "e_004")
        assert row is not None
        assert row.event_type == "spam_complaint"


def test_generic_bounce_maps_to_bounced(client, db_session_factory) -> None:
    """Generic `bounce` без hard/soft уточнения → email_events.event_type='bounced'.

    Защита от того, что UniSender где-то отдаст просто `bounce`, и событие
    попадёт в немаппинг → молча выпадет из email_events → domain-health
    недосчитает bounce'ы.
    """
    payload = _build_payload("e_bounce_generic", "bounce", "1111111111")
    resp = client.post("/webhooks/unisender", content=json.dumps(payload).encode(), headers=_headers())
    assert resp.status_code == 200

    with db_session_factory() as s:
        row = s.get(EmailEvent, "e_bounce_generic")
        assert row is not None
        assert row.event_type == "bounced"


def test_event_without_event_id_falls_back_to_surrogate(client, db_session_factory) -> None:
    """Legacy-событие без event_id всё равно пишется (суррогат на основе ИНН+job_id+name+ts)."""
    payload = _build_payload(None, "opened", "1111111111")
    resp = client.post("/webhooks/unisender", content=json.dumps(payload).encode(), headers=_headers())
    assert resp.status_code == 200

    with db_session_factory() as s:
        rows = s.scalars(select(EmailEvent).where(EmailEvent.inn == "1111111111")).all()
        assert len(rows) == 1
        assert rows[0].event_id  # суррогатный, но не пустой


def test_unknown_event_name_skips_email_events(client, db_session_factory) -> None:
    """Сегодня UniSender может добавить что-то новое (например 'queued') — email_events его не примет."""
    payload = _build_payload("e_005", "queued", "1111111111")
    resp = client.post("/webhooks/unisender", content=json.dumps(payload).encode(), headers=_headers())
    # Endpoint всё равно 200 (старая логика не валит). Но в email_events ничего нет.
    assert resp.status_code == 200

    with db_session_factory() as s:
        assert s.get(EmailEvent, "e_005") is None


def test_existing_x_auth_token_rejected_if_wrong(client, db_session_factory) -> None:
    """Регрессионный тест: существующая X-Auth-Token защита продолжает работать."""
    payload = _build_payload("e_006", "opened", "1111111111")
    resp = client.post(
        "/webhooks/unisender",
        content=json.dumps(payload).encode(),
        headers={"X-Auth-Token": "wrong", "Content-Type": "application/json"},
    )
    assert resp.status_code == 401

    with db_session_factory() as s:
        assert s.get(EmailEvent, "e_006") is None  # ничего не записано


def test_token_via_query_param_accepted(client, db_session_factory) -> None:
    """UniSender Go в проде шлёт токен в ?token=... (поле в UI отсутствует).

    Endpoint должен принимать токен из query-параметра, не только из header.
    """
    payload = _build_payload("e_query_token", "opened", "1111111111")
    resp = client.post(
        f"/webhooks/unisender?token={TOKEN}",
        content=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},  # NB: без X-Auth-Token
    )
    assert resp.status_code == 200

    with db_session_factory() as s:
        row = s.get(EmailEvent, "e_query_token")
        assert row is not None


def test_unisender_go_real_format_status_in_event_data(client, db_session_factory) -> None:
    """UniSender Go реально шлёт event_name='transactional_email_status',
    а конкретный статус — в event_data['status'].

    Тест зафиксирован после прод-наблюдения 2026-05-25 (smoke на лидe
    9999999999): все 4 события (accepted/delivered/sent/opened) пришли
    с event_name='transactional_email_status'. Endpoint должен извлечь
    подсобытие из event_data['status'] и корректно сохранить opened.
    """
    payload = {
        "events_by_user": [{
            "events": [{
                "event_name": "transactional_email_status",
                "event_data": {
                    "metadata": {"inn": "1111111111"},
                    "job_id": "job_real_uns",
                    "email": "alive@example.ru",
                    "event_time": "2026-05-25 17:57:00",
                    "status": "opened",  # ← вот где UniSender кладёт подсобытие
                },
            }]
        }]
    }
    resp = client.post(
        f"/webhooks/unisender?token={TOKEN}",
        content=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 200

    with db_session_factory() as s:
        # event_id отсутствовал → суррогат, ищем по inn+тип
        rows = s.scalars(
            select(EmailEvent).where(EmailEvent.inn == "1111111111", EmailEvent.event_type == "opened")
        ).all()
        assert len(rows) == 1
        assert rows[0].event_at.year == 2026   # event_time распарсился


def test_token_query_param_wrong_returns_401(client, db_session_factory) -> None:
    """Регрессия: невалидный query-токен тоже даёт 401, не пропускает."""
    payload = _build_payload("e_query_wrong", "opened", "1111111111")
    resp = client.post(
        "/webhooks/unisender?token=wrong_secret",
        content=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 401

    with db_session_factory() as s:
        assert s.get(EmailEvent, "e_query_wrong") is None


def test_existing_stage_demote_still_works(client, db_session_factory) -> None:
    """Регрессионный тест: hard_bounce для лида в SENT всё ещё переводит в LOST.

    (Это поведение Sprint 4 — не должно сломаться от нашего добавления.)
    """
    payload = _build_payload("e_007", "hard_bounce", "1111111111")
    resp = client.post("/webhooks/unisender", content=json.dumps(payload).encode(), headers=_headers())
    assert resp.status_code == 200

    with db_session_factory() as s:
        lead = s.get(Lead, "1111111111")
        assert lead.stage == LeadStage.LOST


def test_surrogate_is_deterministic_deduplicates(client, db_session_factory) -> None:
    """Без явного event_id суррогат должен быть стабильным,
    чтобы UniSender retry того же события не плодил дубли в email_events."""
    payload = _build_payload(None, "opened", "1111111111")
    body = json.dumps(payload).encode()
    client.post("/webhooks/unisender", content=body, headers=_headers())
    client.post("/webhooks/unisender", content=body, headers=_headers())

    with db_session_factory() as s:
        rows = s.scalars(select(EmailEvent).where(EmailEvent.inn == "1111111111")).all()
        # Второй POST должен попасть на тот же суррогат event_id и упасть с IntegrityError
        # → email_events содержит ровно одну строку
        assert len(rows) == 1


def test_stage_demote_survives_duplicate_email_event(client, db_session_factory) -> None:
    """Если email_event — дубль (IntegrityError на SAVEPOINT), stage-demote всё равно должен сработать.

    Контракт: запись в email_events идёт в савепойнте, его откат не сносит
    основную транзакцию. Lead → LOST должен примениться.
    """
    # Первый POST: email_event вставляется, lead → LOST (hard_bounce)
    payload1 = _build_payload("e_dup_bounce", "hard_bounce", "1111111111")
    body1 = json.dumps(payload1).encode()
    client.post("/webhooks/unisender", content=body1, headers=_headers())

    # Возвращаем стадию обратно в SENT, чтобы проверить второй вызов на чистой стадии
    with db_session_factory() as s:
        lead = s.get(Lead, "1111111111")
        lead.stage = LeadStage.SENT
        # Также сбрасываем delivery_events, чтобы не сработал content-dedup
        lead.enrichment = {}
        s.commit()

    # Второй POST с тем же event_id — email_events INSERT падает на IntegrityError,
    # SAVEPOINT откатывается, но Lead update должен примениться:
    client.post("/webhooks/unisender", content=body1, headers=_headers())

    with db_session_factory() as s:
        lead = s.get(Lead, "1111111111")
        assert lead.stage == LeadStage.LOST  # демоут отработал поверх дубля email_event


# ---- Admin-probe от UniSender Go при сохранении webhook'а в кабинете ----


def test_get_probe_returns_200(client) -> None:
    """UniSender Go дёргает GET перед сохранением webhook'а — без 200 не сохранит.

    Без авторизации: probe идёт без X-Auth-Token, мы должны ответить ok.
    """
    resp = client.get("/webhooks/unisender")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_head_probe_returns_200(client) -> None:
    """Некоторые провайдеры используют HEAD вместо GET — страховка."""
    resp = client.head("/webhooks/unisender")
    assert resp.status_code == 200
