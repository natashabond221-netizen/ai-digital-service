"""Песня считается по квоте вошедшего: защита кредитов от бесплатной траты.

До этой правки POST /studio/song/{id}/generate не проверял ничего: ни
кода, ни подписчика, ни квоты. Единственной защитой был общий пароль
nginx — то есть любой, кто его знает, жёг кредиты без счёта.
"""
import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.core import access
from backend.db.models import Base, SongDraft, Subscriber


@pytest.fixture()
def client(monkeypatch):
    from backend.db import session as sm
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_, raising=False)
    monkeypatch.setattr(sm, "get_session", Session_, raising=False)
    from backend.main import app
    from backend.api import leads as leads_api, studio as studio_api

    def _db():
        s = Session_()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[leads_api.get_db] = _db
    app.dependency_overrides[studio_api.get_db] = _db
    with TestClient(app) as c:
        c._session_factory = Session_
        yield c
    app.dependency_overrides.clear()


CONSENTS = {"oferta": True, "pd": True, "cross_border": True}


def _войти(client, tariff="song", email="a@b.ru"):
    """Заводит оплаченного человека и возвращает cookie сессии."""
    db = client._session_factory()
    try:
        _, token = access.grant_access(db, email=email, name="Иван",
                                       tariff=tariff, consents=CONSENTS)
    finally:
        db.close()
    r = client.get(f"/auth/enter?token={token}", follow_redirects=False)
    return r.cookies["studio_session"]


def _черновик(client) -> str:
    db = client._session_factory()
    try:
        d = SongDraft(event="день рождения", genre="поп")
        db.add(d)
        db.commit()
        return str(d.id)
    finally:
        db.close()


def test_без_сессии_и_без_кода_генерация_не_запускается(client, monkeypatch):
    """Кредиты не жгутся тем, кто просто знает адрес."""
    monkeypatch.setenv("CLIP_INVITE_CODE", "letmein")
    draft_id = _черновик(client)
    r = client.post(f"/studio/song/{draft_id}/generate", json={})
    assert r.status_code == 401


def test_общий_код_пускает_без_квоты(client, monkeypatch):
    """Свои и демо входят прежним общим кодом — их держит суточный потолок.

    Тот же двойной путь, что у клипов (требуется_доступ в backend/api/studio.py):
    ломать существующий вход Михаила ради новой модели незачем.
    """
    monkeypatch.setenv("CLIP_INVITE_CODE", "letmein")
    draft_id = _черновик(client)
    with patch("backend.api.studio.create_song_job", return_value="job-0"), \
         patch("backend.api.studio.run_song_job"):
        r = client.post(f"/studio/song/{draft_id}/generate?invite=letmein",
                        json={})
    assert r.status_code == 200


def test_с_сессией_генерация_идёт_и_песня_привязана(client):
    """Вошедший получает песню, и она записывается на его квоту."""
    cookie = _войти(client)
    draft_id = _черновик(client)

    with patch("backend.api.studio.create_song_job", return_value="job-1"), \
         patch("backend.api.studio.run_song_job"):
        r = client.post(f"/studio/song/{draft_id}/generate", json={},
                        cookies={"studio_session": cookie})

    assert r.status_code == 200
    db = client._session_factory()
    try:
        draft = db.get(SongDraft, uuid.UUID(draft_id))
        assert draft.subscriber_id is not None, "песня записана на подписчика"
    finally:
        db.close()


def test_сверх_квоты_не_пускает(client):
    """Купил одну песню — вторую бесплатно не получит."""
    cookie = _войти(client)
    db = client._session_factory()
    try:
        sub = db.query(Subscriber).one()
        # Первая песня уже сделана — квота тарифа «song» исчерпана.
        db.add(SongDraft(event="юбилей", genre="поп", subscriber_id=sub.id))
        db.commit()
    finally:
        db.close()

    draft_id = _черновик(client)
    with patch("backend.api.studio.create_song_job", return_value="job-2"), \
         patch("backend.api.studio.run_song_job"):
        r = client.post(f"/studio/song/{draft_id}/generate", json={},
                        cookies={"studio_session": cookie})

    assert r.status_code == 429, "квота исчерпана"
    assert "песн" in r.json()["detail"].lower()


def test_повторный_запуск_той_же_песни_квоту_не_тратит(client):
    """Нажал «сгенерировать» дважды — платим один раз.

    Идемпотентность уже была в ручке; проверяем, что проверка квоты её
    не сломала: иначе человек терял бы квоту на повторном нажатии.

    `create_song_job` здесь пишет в ТУ ЖЕ базу, что и ручка: он берёт
    `get_session` значением по умолчанию на момент импорта, и подмена в
    фикстуре на него не действует — job ушёл бы в другую базу, а
    идемпотентность держится именно на записи в `song_jobs`.
    """
    cookie = _войти(client, tariff="bundle")
    draft_id = _черновик(client)
    фабрика = client._session_factory

    def _job(draft_id, *, session_factory=None):
        from backend.agents.content.factory.song_job import create_song_job
        return create_song_job(draft_id, session_factory=фабрика)

    with patch("backend.api.studio.run_song_job"), \
         patch("backend.api.studio.create_song_job", side_effect=_job):
        r1 = client.post(f"/studio/song/{draft_id}/generate", json={},
                         cookies={"studio_session": cookie})
        r2 = client.post(f"/studio/song/{draft_id}/generate", json={},
                         cookies={"studio_session": cookie})

    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["job_id"] == r2.json()["job_id"], "тот же job"
