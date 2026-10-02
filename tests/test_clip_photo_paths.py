"""Фото с этапа песни едут в клип путями, а не файлами.

Второй раз человек фото не грузит: карточка героя уже отправила снимок в
`/studio/photo` и держит путь с подписью. Здесь проверяется приём таких
путей, защита от подстановки чужого файла и объединение проверок состава.
"""
import io
import json
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from backend.agents.content.factory import media_config as cfg
from backend.db.models import Base, ClipPhoto, SongDraft
from backend.main import app


@pytest.fixture()
def client(monkeypatch, tmp_path):
    """Клиент с временными папками загрузок и секретом подписи."""
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "audit_hmac_secret", "test-secret")
    from backend.api import clip as clip_api
    from backend.api import studio as studio_api
    monkeypatch.setattr(clip_api, "UPLOAD_DIR", tmp_path / "upload")
    monkeypatch.setattr(clip_api, "SONG_PHOTO_DIR", tmp_path / "song_photo")
    monkeypatch.setattr(studio_api, "SONG_PHOTO_DIR", tmp_path / "song_photo")
    from backend.db import session as sm
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_)
    # Вход по общему коду в каждом запросе: здесь проверяется сама ручка,
    # а не допуск (его держат test_clip_access и test_subscriber_quotas).
    monkeypatch.setenv("CLIP_INVITE_CODE", "letmein")
    client = TestClient(app)
    client.params = {"invite": "letmein"}
    return client


def _photo() -> bytes:
    """Валидный JPEG 512×512."""
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (10, 20, 30)).save(buf, format="JPEG")
    return buf.getvalue()


def _upload(client) -> dict:
    """Грузит фото на этапе песни, отдаёт {photo_path, photo_sig}."""
    r = client.post("/studio/photo",
                    files={"file": ("h.jpg", _photo(), "image/jpeg")})
    assert r.status_code == 200, r.text
    return r.json()


def _draft_id(heroes: list | None = None, guests: list | None = None) -> str:
    """Черновик песни с карточками героев и гостей."""
    from backend.db import session as sm
    s = sm.SessionLocal()
    d = SongDraft(event="юбилей", genre="pop", lyrics="[verse]\nстрока\n",
                  heroes=heroes or [], guests=guests or [],
                  track_path="/m/a.mp3")
    s.add(d)
    s.commit()
    return str(d.id)


def _start(client, did: str, *, photo_paths: list[dict] | None = None,
           files: list | None = None, roles: list[dict] | None = None):
    """Дёргает запуск клипа со смесью файлов и путей."""
    data = {"contact": "@m", "contact_kind": "telegram", "consent": "true"}
    if roles is not None:
        data["roles"] = json.dumps(roles)
    if photo_paths is not None:
        data["photo_paths"] = json.dumps(photo_paths)
    kwargs = {"data": data}
    if files:
        kwargs["files"] = files
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        return client.post(f"/clip/{did}/start", **kwargs)


def test_start_accepts_photo_paths_only(client):
    """Клип запускается вообще без файлов — все фото уже на сервере."""
    up = _upload(client)
    did = _draft_id(heroes=[{"card_id": "h-1", "name": "Сергей"}])
    r = _start(client, did, photo_paths=[
        {**up, "role": "hero", "ord": 0, "card_id": "h-1"}])
    assert r.status_code == 200, r.text
    assert "job_id" in r.json()


def test_foreign_path_rejected(client, tmp_path):
    """Чужой путь без подписи → 400: своё лицо в чужой клип не вставить."""
    outsider = tmp_path / "song_photo" / "victim.jpg"
    outsider.parent.mkdir(parents=True, exist_ok=True)
    outsider.write_bytes(_photo())
    did = _draft_id(heroes=[{"card_id": "h-1", "name": "Сергей"}])
    r = _start(client, did, photo_paths=[
        {"photo_path": str(outsider), "photo_sig": "AAAA",
         "role": "hero", "ord": 0, "card_id": "h-1"}])
    assert r.status_code == 400
    assert "фото" in r.json()["detail"].lower()


def test_path_outside_song_photo_rejected(client, tmp_path):
    """Обход каталога закрыт даже при верной подписи чужого файла."""
    secret = tmp_path / "secret.jpg"
    secret.write_bytes(_photo())
    from backend.core import clip_signing as cs
    did = _draft_id(heroes=[{"card_id": "h-1", "name": "Сергей"}])
    r = _start(client, did, photo_paths=[
        {"photo_path": str(secret), "photo_sig": cs.sign_song_photo(str(secret)),
         "role": "hero", "ord": 0, "card_id": "h-1"}])
    assert r.status_code == 400


def test_card_id_stored_and_read_back(client):
    """card_id доезжает до ClipPhoto и читается обратно."""
    hero, guest = _upload(client), _upload(client)
    did = _draft_id(heroes=[{"card_id": "h-1", "name": "Сергей"}],
                    guests=[{"card_id": "g-7", "name": "Дмитрий"}])
    r = _start(client, did, photo_paths=[
        {**hero, "role": "hero", "ord": 0, "card_id": "h-1"},
        {**guest, "role": "guest", "ord": 0, "card_id": "g-7"}])
    assert r.status_code == 200, r.text

    from backend.db import session as sm
    s = sm.SessionLocal()
    rows = s.execute(select(ClipPhoto)).scalars().all()
    assert {r_.card_id for r_ in rows} == {"h-1", "g-7"}


def test_mixed_files_and_paths_keep_duplicate_check(client):
    """Дубль (role, ord) отбивается и когда источники разные.

    Проверки состава выверены прод-инцидентами: дубль затирал файл на
    диске и оставлял чужое лицо. Объединение списков не должно их ослабить.
    """
    up = _upload(client)
    did = _draft_id(heroes=[{"card_id": "h-1", "name": "Сергей"}])
    r = _start(client, did,
               files=[("photos", ("g.jpg", _photo(), "image/jpeg"))],
               roles=[{"role": "guest", "ord": 0}],
               photo_paths=[{**up, "role": "guest", "ord": 0,
                             "card_id": "g-1"}])
    assert r.status_code == 400
    assert "один раз" in r.json()["detail"]


def test_mixed_sources_keep_single_hero_rule(client):
    """Второй герой отбивается, даже если пришёл из другого источника."""
    up = _upload(client)
    did = _draft_id(heroes=[{"card_id": "h-1", "name": "Сергей"}])
    r = _start(client, did,
               files=[("photos", ("h.jpg", _photo(), "image/jpeg"))],
               roles=[{"role": "hero", "ord": 0}],
               photo_paths=[{**up, "role": "hero", "ord": 1,
                             "card_id": "h-2"}])
    assert r.status_code == 400
    assert "герой" in r.json()["detail"].lower()


def test_mixed_sources_keep_guest_cap(client):
    """Потолок гостей считается по ОБЪЕДИНЁННОМУ списку.

    Герой в составе есть намеренно: без него отказ пришёл бы про героя, а
    проверяем мы здесь именно потолок гостей.
    """
    # Гостей ровно на одного больше потолка, и они РАЗДЕЛЕНЫ между двумя
    # полями формы: половина файлами, половина путями. Число берётся из
    # конфига — потолок рос уже дважды, и тест не должен краснеть на
    # каждом пересмотре состава.
    half = cfg.CLIP_MAX_GUESTS // 2
    rest = cfg.CLIP_MAX_GUESTS + 1 - half
    hero = _upload(client)
    ups = [_upload(client) for _ in range(rest)]
    did = _draft_id(heroes=[{"card_id": "h-1", "name": "Сергей"}])
    r = _start(
        client, did,
        files=[("photos", (f"g{i}.jpg", _photo(), "image/jpeg"))
               for i in range(half)],
        roles=[{"role": "guest", "ord": i} for i in range(half)],
        photo_paths=[{**hero, "role": "hero", "ord": 0, "card_id": "h-1"}]
        + [{**u, "role": "guest", "ord": half + i, "card_id": f"g-{i}"}
           for i, u in enumerate(ups)])
    assert r.status_code == 400
    assert "Гостей не больше" in r.json()["detail"]


def test_hero_required_still_enforced_for_paths(client):
    """Клип-поздравление без героя не запускается и на путях."""
    up = _upload(client)
    did = _draft_id(guests=[{"card_id": "g-1", "name": "Дмитрий"}])
    r = _start(client, did, photo_paths=[
        {**up, "role": "guest", "ord": 0, "card_id": "g-1"}])
    assert r.status_code == 400
    assert "геро" in r.json()["detail"].lower()


def test_song_photo_original_survives_start(client, tmp_path):
    """Оригинал на этапе песни не стирается запуском: повтор возможен.

    Уборка папки — по возрасту, отдельной санацией; конвейер удаляет
    только СВОИ копии внутри папки прогона.
    """
    up = _upload(client)
    did = _draft_id(heroes=[{"card_id": "h-1", "name": "Сергей"}])
    r = _start(client, did, photo_paths=[
        {**up, "role": "hero", "ord": 0, "card_id": "h-1"}])
    assert r.status_code == 200, r.text
    assert Path(up["photo_path"]).exists()
