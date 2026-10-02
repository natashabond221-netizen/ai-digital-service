"""Разовые тарифы разовые: квота не обновляется каждый месяц, повторная
покупка прибавляется к остатку, а пакет ведущего не понижается.

Аудит 02.10.2026: `period_start` считал помесячный период для ВСЕХ
тарифов — купивший песню за 490 ₽ получал новую песню каждый месяц, а
повторная покупка перезаписывала лимиты и сгорала неиспользованная.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core import access, quotas
from backend.db.models import Base, ClipJob, SongDraft, Subscriber

CONSENTS = {"oferta": True, "pd": True, "cross_border": True}
NOW = datetime(2026, 10, 2, 12, tzinfo=timezone.utc)


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


def _buy(db, tariff: str, email: str = "a@b.ru") -> Subscriber:
    user, _ = access.grant_access(db, email=email, name="А", tariff=tariff,
                                  consents=CONSENTS)
    return db.get(Subscriber, user.subscriber_id)


# ─── задача 1: период ───

@pytest.mark.parametrize("tariff", ["song", "bundle", "clip"])
def test_разовый_тариф_не_обновляется_через_месяц(tariff):
    """Период разового тарифа — вся жизнь покупки, сдвига нет."""
    act = datetime(2026, 1, 15, 10, tzinfo=timezone.utc)
    sub = Subscriber(invite_code="x", tariff=tariff, activated_at=act)
    assert quotas.period_start(sub, now=datetime(2026, 9, 20,
                                                 tzinfo=timezone.utc)) == act


def test_пакет_ведущего_обновляется_помесячно():
    act = datetime(2026, 1, 15, 10, tzinfo=timezone.utc)
    sub = Subscriber(invite_code="x", tariff="host", activated_at=act)
    assert quotas.period_start(sub, now=datetime(2026, 3, 20,
                                                 tzinfo=timezone.utc)) \
        == datetime(2026, 3, 15, 10, tzinfo=timezone.utc)


def test_песня_купленная_полгода_назад_израсходована(db):
    """Расход песни 490 ₽ считается с покупки, а не с начала месяца."""
    sub = _buy(db, "song")
    sub.activated_at = datetime.now(timezone.utc) - timedelta(days=200)
    db.add(SongDraft(event="юбилей", genre="pop", subscriber_id=sub.id,
                     created_at=datetime.now(timezone.utc) - timedelta(days=190)))
    db.commit()
    assert quotas.songs_used(db, sub) == 1


# ─── задача 2: повторная покупка ───

def test_повторная_разовая_покупка_прибавляет_к_остатку(db):
    sub = _buy(db, "song")
    first = sub.activated_at
    db.add(SongDraft(event="юбилей", genre="pop", subscriber_id=sub.id))
    db.commit()

    sub = _buy(db, "bundle")
    assert (sub.songs_limit, sub.clips_limit) == (2, 1), "лимит накопительный"
    assert sub.activated_at == first, "расход — с первой покупки"
    assert sub.songs_limit - quotas.songs_used(db, sub) == 1, \
        "одна песня потрачена, одна осталась"


def test_разовая_покупка_не_понижает_пакет_ведущего(db):
    sub = _buy(db, "host")
    expires = sub.expires_at
    sub = _buy(db, "song")
    assert sub.tariff == "host"
    assert (sub.songs_limit, sub.clips_limit) == (8, 8), \
        "помесячный лимит не раздут вечной прибавкой"
    assert sub.expires_at == expires
    assert "song" in sub.note, "покупка видна в заметке для ручного разбора"


def test_покупка_владельцем_ничего_не_ломает(db):
    sub = _buy(db, "owner")
    sub = _buy(db, "clip")
    assert sub.tariff == "owner" and sub.expires_at is None


def test_продление_пакета_ведущего_от_текущего_срока(db):
    sub = _buy(db, "host")
    act, expires = sub.activated_at, access._aware(sub.expires_at)
    sub = _buy(db, "host")
    assert access._aware(sub.expires_at) == expires + timedelta(days=31), \
        "оплаченные дни не сгорают"
    assert sub.activated_at == act, "помесячный цикл не сбит"


def test_продление_истёкшего_пакета_ведущего_от_сейчас(db):
    sub = _buy(db, "host")
    sub.expires_at = datetime.now(timezone.utc) - timedelta(days=10)
    db.commit()
    sub = _buy(db, "host")
    left = access._aware(sub.expires_at) - datetime.now(timezone.utc)
    assert timedelta(days=30) < left <= timedelta(days=31)


def test_истёкший_ведущий_покупает_песню_становится_разовым(db):
    sub = _buy(db, "host")
    sub.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    db.commit()
    sub = _buy(db, "song")
    assert sub.tariff == "song" and sub.expires_at is None
    assert (sub.songs_limit, sub.clips_limit) == (1, 0)


def test_разовый_переходит_на_пакет_ведущего(db):
    sub = _buy(db, "song")
    sub = _buy(db, "host")
    assert sub.tariff == "host"
    assert (sub.songs_limit, sub.clips_limit) == (8, 8)
    assert sub.expires_at is not None


# ─── задача 1: честный текст отказа ───

def test_текст_429_клипа_для_разовой_покупки_не_обещает_обновления(db):
    from fastapi import HTTPException
    from backend.api.clip import _check_quota
    sub = _buy(db, "song")  # клипов 0
    with pytest.raises(HTTPException) as e:
        _check_quota(db, sub)
    assert e.value.status_code == 429
    assert "обновится" not in e.value.detail
    assert "куп" in e.value.detail.lower()


def test_текст_429_песни_для_разовой_покупки_не_про_период(db):
    from fastapi import HTTPException
    from backend.api.studio import _проверить_квоту_песен
    sub = _buy(db, "clip")  # песен 0
    with pytest.raises(HTTPException) as e:
        _проверить_квоту_песен(db, sub)
    assert "период" not in e.value.detail
    assert "куп" in e.value.detail.lower()


def test_текст_429_ведущего_говорит_про_следующий_месяц(db):
    from fastapi import HTTPException
    from backend.api.clip import _check_quota
    sub = _buy(db, "host")
    sub.clips_limit = 0
    with pytest.raises(HTTPException) as e:
        _check_quota(db, sub)
    assert "обновится" in e.value.detail
