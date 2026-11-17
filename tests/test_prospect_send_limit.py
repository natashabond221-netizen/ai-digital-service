"""Дневной лимит писем заказчикам (18.11): считаются только письма почтой и только с полуночи МСК.

Было: окно «последние 24 часа» и в счёт шли отметки «отправил в WhatsApp/Telegram» — Михаил
отправил 2 письма за день и упёрся в daily_limit_10.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.prospects import _sent_today
from backend.db.models import Base, Prospect, ProspectStatus
from tests.conftest import register_sqlite_json_merge

MSK = timezone(timedelta(hours=3))
NOW = datetime(2026, 11, 18, 10, 0, tzinfo=MSK)


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as s:
        yield s


def _p(db, letters):
    db.add(Prospect(source="2gis", source_id=uuid.uuid4().hex, name="Х", status=ProspectStatus.SENT,
                    razbor={}, letters=letters))
    db.commit()


def _at(dt):
    return dt.astimezone(timezone.utc).isoformat()


def test_считаются_только_письма_почтой_с_полуночи_мск(db):
    _p(db, {"sent": {"at": _at(NOW - timedelta(hours=1)), "to": "a@b.ru"}})                  # сегодня, почта
    _p(db, {"sent": {"at": _at(NOW - timedelta(hours=11)), "to": "c@b.ru"}})                 # вчера 23:00 МСК
    _p(db, {"sent": {"at": _at(NOW - timedelta(hours=2)), "channel": "whatsapp"}})           # мессенджер
    _p(db, {"sent": {"at": _at(NOW - timedelta(days=3)), "to": "d@b.ru"},
            "followup": {"sent": {"at": _at(NOW - timedelta(minutes=5))}}})                   # дожим сегодня
    assert _sent_today(db, NOW) == 2
