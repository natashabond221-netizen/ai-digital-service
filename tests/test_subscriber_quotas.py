"""Личные квоты подписчиков: период, расход, отказ до первой платной сцены."""
import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.core import quotas
from backend.db.models import Base, ClipJob, SongDraft, Subscriber
from backend.main import app


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from backend.core.settings import settings
    from backend.db import session as sm
    monkeypatch.setattr(settings, "audit_hmac_secret", "test-secret")
    monkeypatch.setenv("CLIP_INVITE_CODE", "letmein")
    from backend.api import clip as clip_api
    monkeypatch.setattr(clip_api, "UPLOAD_DIR", tmp_path / "upload")
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_)
    _сессии.clear()
    return TestClient(app)


def _photo() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (1, 2, 3)).save(buf, format="JPEG")
    return buf.getvalue()


def _draft() -> str:
    from backend.db import session as sm
    s = sm.SessionLocal()
    d = SongDraft(event="юбилей", genre="pop", lyrics="[verse]\nстрока\n",
                  heroes=[], guests=[], track_path="/m/a.mp3")
    s.add(d)
    s.commit()
    return str(d.id)


# Сессии подписчиков этого теста: код → (cookie, id подписчика). Вход в
# клип теперь только по сессии (или общему коду): персональные коды формы
# убраны 02.10.2026.
_сессии: dict[str, tuple[str, object]] = {}


def _sub(code="tamada-01", clips=2, **kw):
    """Заводит оплатившего с сессией; возвращает id подписчика."""
    from backend.core import access
    from backend.db import session as sm
    s = sm.SessionLocal()
    user, token = access.grant_access(
        s, email=f"{code}@studio.local", name="Тамада", tariff="bundle",
        consents={"oferta": True, "pd": True, "cross_border": True})
    sub = s.get(Subscriber, user.subscriber_id)
    sub.clips_limit = clips
    sub.songs_limit = 100
    sub.activated_at = kw.pop("activated_at", datetime.now(timezone.utc))
    for key, value in kw.items():
        setattr(sub, key, value)
    s.commit()
    _сессии[code] = (access.redeem_login_token(s, token), sub.id)
    return sub.id


def _post(client, did, code="tamada-01"):
    """Запускает клип от имени подписчика `code` либо по общему коду.

    Черновик записывается на запускающего — так он выглядит после
    генерации песни: чужой черновик клип не принимает.
    """
    from backend.db import session as sm
    client.cookies.clear()
    query = ""
    if code in _сессии:
        cookie, sid = _сессии[code]
        client.cookies.set("studio_session", cookie)
        s = sm.SessionLocal()
        s.get(SongDraft, uuid.UUID(did)).subscriber_id = sid
        s.commit()
        s.close()
    else:
        query = f"?invite={code}"
    return client.post(f"/clip/{did}/start{query}",
                       files={"photos": ("h.jpg", _photo(), "image/jpeg")},
                       data={"contact": "@m", "contact_kind": "telegram",
                             "consent": "true",
                             "roles": json.dumps([{"role": "hero", "ord": 0}])})


# ─── доступ ───

def test_session_grants_access(client):
    """Сессия оплатившего пускает — без неё подписчик заперт снаружи."""
    _sub()
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        assert _post(client, _draft()).status_code == 200


def test_disabled_subscriber_rejected(client):
    """Отключённый подписчик не пускается: отписался — генерировать не может."""
    _sub(is_active=False)
    assert _post(client, _draft()).status_code == 401


def test_shared_code_still_works(client):
    """Общий код остаётся для своих и демо — но без личной квоты."""
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        assert _post(client, _draft(), code="letmein").status_code == 200


# ─── квота ───

def test_quota_exhausted_returns_429(client):
    """Исчерпав месячную квоту, подписчик получает 429 ДО оплаты сцен."""
    _sub(clips=2)
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        assert _post(client, _draft()).status_code == 200
        assert _post(client, _draft()).status_code == 200
        r = _post(client, _draft())
    assert r.status_code == 429
    assert "закончились" in r.json()["detail"]


def test_quota_is_personal_not_shared(client):
    """Расход одного подписчика не съедает квоту другого — это и был дефект."""
    _sub(code="a-01", clips=1)
    _sub(code="b-02", clips=1)
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        assert _post(client, _draft(), code="a-01").status_code == 200
        # У второго своя квота, хотя общий счётчик уже единица.
        assert _post(client, _draft(), code="b-02").status_code == 200
        assert _post(client, _draft(), code="a-01").status_code == 429


def test_job_records_subscriber(client):
    """Задача помечается владельцем — иначе расход не посчитать."""
    from backend.db import session as sm
    sid = _sub()
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        _post(client, _draft())
    s = sm.SessionLocal()
    job = s.query(ClipJob).one()
    assert job.subscriber_id == sid


def test_failed_clip_still_counts(client):
    """Упавший клип расходует квоту: сцены уже оплачены.

    Иначе повторяющийся сбой давал бы бесконечные попытки за наши деньги.
    """
    from backend.db import session as sm
    _sub(clips=1)
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        assert _post(client, _draft()).status_code == 200
    s = sm.SessionLocal()
    job = s.query(ClipJob).one()
    job.status = "failed"
    s.commit()
    assert _post(client, _draft()).status_code == 429


def test_global_limit_still_guards(client, monkeypatch):
    """Глобальный потолок ловит залп подписчиков, которых квоты пропустили."""
    from backend.api import clip as clip_api
    monkeypatch.setattr(clip_api, "DAILY_LIMIT", 1)
    _sub(code="a-01", clips=50)
    _sub(code="b-02", clips=50)
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        assert _post(client, _draft(), code="a-01").status_code == 200
        # Личная квота у второго свободна, но общий баланс защищён.
        assert _post(client, _draft(), code="b-02").status_code == 429


# ─── период ───

def test_period_starts_at_activation():
    """Период считается от даты активации, а не с 1-го числа."""
    sub = Subscriber(invite_code="x", activated_at=datetime(2026, 1, 15, 10,
                                                            tzinfo=timezone.utc))
    got = quotas.period_start(sub, now=datetime(2026, 3, 20, tzinfo=timezone.utc))
    assert got == datetime(2026, 3, 15, 10, tzinfo=timezone.utc)


def test_period_before_next_renewal():
    """До даты продления период остаётся прежним."""
    sub = Subscriber(invite_code="x", activated_at=datetime(2026, 1, 15,
                                                            tzinfo=timezone.utc))
    got = quotas.period_start(sub, now=datetime(2026, 2, 14, tzinfo=timezone.utc))
    assert got == datetime(2026, 1, 15, tzinfo=timezone.utc)


def test_period_clamps_short_month():
    """Активация 31-го в феврале прижимается к последнему дню месяца."""
    sub = Subscriber(invite_code="x", activated_at=datetime(2026, 1, 31,
                                                            tzinfo=timezone.utc))
    got = quotas.period_start(sub, now=datetime(2026, 3, 1, tzinfo=timezone.utc))
    assert got == datetime(2026, 2, 28, tzinfo=timezone.utc)


def test_quota_resets_next_period(client):
    """В новом периоде квота обновляется — иначе подписка продавалась бы раз.

    Только у помесячного пакета ведущего: разовые покупки не обновляются
    (tests/test_tariff_one_off.py).
    """
    from backend.db import session as sm
    # Активирован два месяца назад: прошлые клипы лежат за границей периода.
    sid = _sub(clips=1, tariff="host",
               activated_at=datetime.now(timezone.utc) - timedelta(days=70))
    s = sm.SessionLocal()
    s.add(ClipJob(status="done", subscriber_id=sid,
                  started_at=datetime.now(timezone.utc) - timedelta(days=65)))
    s.commit()
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        assert _post(client, _draft()).status_code == 200
