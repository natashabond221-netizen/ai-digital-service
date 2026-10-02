"""API клипа на массиве фото: роли, валидация каждого, потолок числа."""
import io
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from backend.agents.content.factory import media_config as cfg
from backend.db.models import Base, ClipJob, ClipPhoto, SongDraft
from backend.main import app


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "audit_hmac_secret", "test-secret")
    # Загрузки — во временную папку: иначе прогон тестов сыпет фото в
    # рабочее дерево (накопилось полсотни файлов, никто не убирал).
    from backend.api import clip as clip_api
    monkeypatch.setattr(clip_api, "UPLOAD_DIR", tmp_path / "upload")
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


def _img(fmt="JPEG") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (10, 20, 30)).save(buf, format=fmt)
    return buf.getvalue()


def _draft_id() -> str:
    from backend.db import session as sm
    s = sm.SessionLocal()
    d = SongDraft(event="день рождения", genre="pop",
                  lyrics="[verse]\nстрока\n", heroes=[], guests=[],
                  track_path="/m/a.mp3")
    s.add(d)
    s.commit()
    return str(d.id)


def _files(n=3, blobs=None):
    """n фото под одним ключом photos — так их шлёт форма."""
    blobs = blobs or [_img() for _ in range(n)]
    return [("photos", (f"p{i}.jpg", b, "image/jpeg"))
            for i, b in enumerate(blobs)]


def _roles(n=3, extra=None):
    """Роли по индексу фото: первое — герой, остальные гости."""
    out = [{"role": "hero", "ord": 0}]
    out += [{"role": "guest", "ord": i} for i in range(n - 1)]
    return json.dumps(extra if extra is not None else out)


def _post(client, did, *, files, roles, consent="true"):
    return client.post(f"/clip/{did}/start", files=files,
                       data={"contact": "@m", "contact_kind": "telegram",
                             "consent": consent, "roles": roles})


def test_accepts_hero_and_guests(client):
    """Три фото с ролями → задача и три строки clip_photos."""
    did = _draft_id()
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        r = _post(client, did, files=_files(3), roles=_roles(3))
    assert r.status_code == 200, r.text

    from backend.db import session as sm
    s = sm.SessionLocal()
    rows = s.execute(select(ClipPhoto)).scalars().all()
    assert len(rows) == 3
    assert sorted(x.role for x in rows) == ["guest", "guest", "hero"]


def test_every_photo_validated_by_content(client, tmp_path):
    """Одно битое фото → 400, задача НЕ создана, файлы не осели на диске.

    Проверять только первое было бы дырой: за кадр с битым фото seedream
    всё равно возьмёт деньги, а клип развалится посреди прогона.
    """
    did = _draft_id()
    blobs = [_img(), b"MZ\x90\x00" * 100, _img()]
    r = _post(client, did, files=_files(3, blobs), roles=_roles(3))

    assert r.status_code == 400
    from backend.db import session as sm
    assert sm.SessionLocal().query(ClipJob).count() == 0
    upload = tmp_path / "upload"
    assert not upload.exists() or list(upload.iterdir()) == [], \
        "при отказе на диск не пишем ничего"


def test_hero_is_required(client):
    """Без героя клип не собрать — 400."""
    did = _draft_id()
    roles = json.dumps([{"role": "guest", "ord": 0},
                        {"role": "guest", "ord": 1}])
    r = _post(client, did, files=_files(2), roles=roles)
    assert r.status_code == 400
    assert "геро" in r.json()["detail"].lower()


def test_two_heroes_rejected(client):
    """Два героя — противоречие: клип поздравляет одного."""
    did = _draft_id()
    roles = json.dumps([{"role": "hero", "ord": 0},
                        {"role": "hero", "ord": 0}])
    r = _post(client, did, files=_files(2), roles=roles)
    assert r.status_code == 400


def test_too_many_photos_rejected(client):
    """Больше потолка — 400: каждое лишнее лицо портит кадр и стоит денег."""
    did = _draft_id()
    n = cfg.CLIP_MAX_PHOTOS + 1
    roles = json.dumps([{"role": "hero", "ord": 0}]
                       + [{"role": "guest", "ord": i} for i in range(n - 1)])
    r = _post(client, did, files=_files(n), roles=roles)
    assert r.status_code == 400


def test_max_photos_allowed(client):
    """Ровно потолок гостей (герой + 3 гостя) проходит — решение Михаила."""
    did = _draft_id()
    n = 1 + cfg.CLIP_MAX_GUESTS
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        r = _post(client, did, files=_files(n), roles=_roles(n))
    assert r.status_code == 200, r.text


def test_max_form_with_together_is_accepted(client):
    """Форма по максимуму проходит: герой + 3 гостя + совместное фото.

    Потолок считался как 1+гости и совместное фото не учитывал, поэтому
    полностью заполненная форма отбивалась 400 — причём текст ошибки врал
    про «до 3 гостей», хотя лишним оказывалось именно совместное фото.
    """
    n = 1 + cfg.CLIP_MAX_GUESTS + 1
    did = _draft_id()
    roles = json.dumps(
        [{"role": "hero", "ord": 0}]
        + [{"role": "guest", "ord": i} for i in range(cfg.CLIP_MAX_GUESTS)]
        + [{"role": "together", "ord": 0}])
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        r = _post(client, did, files=_files(n), roles=roles)
    assert r.status_code == 200, r.text

    from backend.db import session as sm
    rows = sm.SessionLocal().execute(select(ClipPhoto)).scalars().all()
    assert len(rows) == n
    assert sorted(x.role for x in rows) == ["guest"] * cfg.CLIP_MAX_GUESTS + [
        "hero", "together"]


def test_photo_ceiling_counts_together(client):
    """Потолок считает ВСЕ роли: героя, гостей, совместное и места.

    Раньше здесь стояло 4 числом, совместное фото в потолок не попало, и
    заполненная форма отбивалась 400. С фичей «клип из мест» (23.08) в
    состав добавились фото без людей — формула снова расширена.
    """
    assert cfg.CLIP_MAX_PHOTOS == (
        1 + cfg.CLIP_MAX_GUESTS + 1 + cfg.CLIP_MAX_PLACES)


def test_roles_count_must_match_photos(client):
    """Ролей меньше, чем фото — форма собрана неверно, а не «как-нибудь»."""
    did = _draft_id()
    r = _post(client, did, files=_files(3), roles=_roles(2))
    assert r.status_code == 400


def test_duplicate_role_and_ord_rejected(client):
    """Два гостя с одним ord — 400: иначе тихо теряется фото и лицо.

    На одних таких входных ломаются сразу три вещи: копии обоих гостей
    получают имя photo_guest_0 и вторая затирает первую; словарь фото
    схлопывает их в ключ guest:0, и гостей считается один вместо двух;
    уборка идёт по значениям словаря, поэтому файл-копия чужого лица
    ОСТАЁТСЯ на диске при обнулённой строке в БД. Фронт нумерует верно,
    так что валидация на бэке — единственная защита от кривого запроса.
    """
    did = _draft_id()
    roles = json.dumps([{"role": "hero", "ord": 0},
                        {"role": "guest", "ord": 0},
                        {"role": "guest", "ord": 0}])
    r = _post(client, did, files=_files(3), roles=roles)

    assert r.status_code == 400
    from backend.db import session as sm
    assert sm.SessionLocal().query(ClipJob).count() == 0


def test_distinct_ords_still_accepted(client):
    """Разные ord у гостей — норма, отбивать нельзя."""
    did = _draft_id()
    roles = json.dumps([{"role": "hero", "ord": 0},
                        {"role": "guest", "ord": 0},
                        {"role": "guest", "ord": 1}])
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        r = _post(client, did, files=_files(3), roles=roles)
    assert r.status_code == 200, r.text


def test_unknown_role_rejected(client):
    """Роль вне словаря — 400, а не молчаливое приведение к гостю."""
    did = _draft_id()
    roles = json.dumps([{"role": "hero", "ord": 0},
                        {"role": "stranger", "ord": 0}])
    r = _post(client, did, files=_files(2), roles=roles)
    assert r.status_code == 400


@pytest.mark.parametrize("fmt, ext", [("JPEG", ".jpg"), ("PNG", ".png"),
                                      ("WEBP", ".webp")])
def test_each_file_gets_extension_by_content(client, tmp_path, fmt, ext):
    """Расширение КАЖДОГО файла — из формата по содержимому.

    Регресс на фикс 1102839: без расширения файловый хост KIE отвечает 500
    «File type not supported», тип он определяет по имени.
    """
    did = _draft_id()
    blobs = [_img(fmt), _img(fmt)]
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        r = _post(client, did, files=_files(2, blobs), roles=_roles(2))
    assert r.status_code == 200, r.text

    saved = sorted((tmp_path / "upload").iterdir())
    assert len(saved) == 2
    assert all(p.suffix == ext for p in saved)


def test_filenames_come_from_uuid_not_browser(client, tmp_path):
    """Имя файла своё (uuid): присланное браузером в путь не попадает.

    Защита от обхода каталога — имя приходит снаружи и доверять ему нельзя.
    """
    did = _draft_id()
    files = [("photos", ("../../../etc/passwd.jpg", _img(), "image/jpeg")),
             ("photos", ("..\\evil.jpg", _img(), "image/jpeg"))]
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        r = _post(client, did, files=files, roles=_roles(2))
    assert r.status_code == 200, r.text

    upload = tmp_path / "upload"
    saved = list(upload.iterdir())
    assert len(saved) == 2
    for p in saved:
        assert len(p.stem) == 32, "имя — голый uuid"
        assert p.parent == upload, "файл не должен уехать из папки загрузок"
        assert "passwd" not in p.name and "evil" not in p.name


def test_consent_still_required(client):
    """Согласие на права обязательно — теперь на ВСЕ фото."""
    did = _draft_id()
    r = _post(client, did, files=_files(2), roles=_roles(2), consent="false")
    assert r.status_code == 400
    assert "согласие" in r.json()["detail"].lower()


def test_start_is_idempotent(client):
    """Второй запуск не создаёт вторую генерацию — кредиты не сгорают."""
    did = _draft_id()
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        a = _post(client, did, files=_files(2), roles=_roles(2)).json()
        b = _post(client, did, files=_files(2), roles=_roles(2)).json()
    assert a["job_id"] == b["job_id"]

    from backend.db import session as sm
    assert sm.SessionLocal().query(ClipJob).count() == 1


def test_invite_checked_before_form_is_parsed(client):
    """Инвайт и лимит проверяются ДО разбора формы — защита баланса.

    Отказ не должен зависеть от валидности остальной формы: иначе неверный
    код с битым фото давал бы 400 вместо 401.
    """
    did = _draft_id()
    r = TestClient(app).post(f"/clip/{did}/start?invite=wrong",
                             files=_files(2, [b"MZ\x90\x00" * 50, b"nope"]),
                             data={"contact": "@m", "contact_kind": "telegram",
                                   "consent": "true", "roles": "не json"})
    assert r.status_code == 401


def test_together_role_accepted(client):
    """Совместное фото принимается: оно идёт в кадр минуя seedream."""
    did = _draft_id()
    roles = json.dumps([{"role": "hero", "ord": 0},
                        {"role": "together", "ord": 0}])
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        r = _post(client, did, files=_files(2), roles=roles)
    assert r.status_code == 200, r.text

    from backend.db import session as sm
    roles_saved = {x.role for x in
                   sm.SessionLocal().execute(select(ClipPhoto)).scalars().all()}
    assert roles_saved == {"hero", "together"}


def test_too_many_guests_rejected(client):
    """Гостей больше потолка — 400 даже если общее число фото в пределах."""
    did = _draft_id()
    n = cfg.CLIP_MAX_GUESTS + 1
    roles = json.dumps([{"role": "guest", "ord": i} for i in range(n)]
                       + [{"role": "hero", "ord": 0}])
    r = _post(client, did, files=_files(n + 1), roles=roles)
    assert r.status_code == 400


# --- «Мои клипы»: список по черновикам ---


def _done_clip(draft_id: str, path: str = "/m/clip.mp4") -> str:
    """Кладёт в БД готовый клип на указанный черновик."""
    from backend.db import session as sm
    import uuid as _uuid
    s = sm.SessionLocal()
    j = ClipJob(status="done", stage="delivery", draft_id=_uuid.UUID(draft_id),
                clip_path=path)
    s.add(j)
    s.commit()
    return str(j.id)


def test_clips_by_drafts_returns_signed_link(client):
    """Готовый клип находится по черновику песни и несёт подписанную ссылку.

    Прод 03.09.2026: клип собрался, 791 кр. списан, а найти его было негде —
    история существовала только для песен, ссылка живёт 72 часа.
    """
    did = _draft_id()
    jid = _done_clip(did)
    r = client.get("/clip/by-drafts", params={"ids": did})
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) == 1
    assert rows[0]["job_id"] == jid
    assert rows[0]["draft_id"] == did
    # Ссылка подписана — иначе файл не отдастся (403 в get_clip_file).
    assert "sig=" in rows[0]["url"] and "exp=" in rows[0]["url"]


def test_clips_by_drafts_hides_foreign_clips(client):
    """Чужие клипы НЕ отдаются: только по черновикам, что принёс сам клиент.

    Граница приватности та же, что у /studio/songs: сервер не показывает
    список всех клипов, ID песен лежат в браузере пользователя.
    """
    mine, foreign = _draft_id(), _draft_id()
    _done_clip(mine)
    _done_clip(foreign)
    rows = client.get("/clip/by-drafts", params={"ids": mine}).json()
    assert [r["draft_id"] for r in rows] == [mine]


def test_clips_by_drafts_skips_unfinished(client):
    """Незавершённый клип в историю не попадает — отдавать нечего."""
    from backend.db import session as sm
    import uuid as _uuid
    did = _draft_id()
    s = sm.SessionLocal()
    s.add(ClipJob(status="running", stage="video",
                  draft_id=_uuid.UUID(did)))
    s.commit()
    assert client.get("/clip/by-drafts", params={"ids": did}).json() == []


def test_clips_by_drafts_tolerates_garbage_ids(client):
    """Битый ID не роняет ответ — как в /studio/songs, молча отбрасывается."""
    did = _draft_id()
    _done_clip(did)
    rows = client.get("/clip/by-drafts",
                      params={"ids": f"не-uuid,{did},,,мусор"}).json()
    assert len(rows) == 1


def test_clips_by_drafts_caps_id_count(client):
    """Больше 50 ID — 400: защита от выкачивания базы одним запросом."""
    ids = ",".join(str(__import__("uuid").uuid4()) for _ in range(51))
    assert client.get("/clip/by-drafts", params={"ids": ids}).status_code == 400


def test_clips_route_not_shadowed_by_job_id(client):
    """`by-drafts` не перехватывается маршрутом `/{job_id}`.

    Оба висят на GET /clip/…; объяви by-drafts позже — FastAPI примет его за
    UUID задачи и вернёт 404 «Задача не найдена».
    """
    r = client.get("/clip/by-drafts", params={"ids": ""})
    assert r.status_code == 200 and r.json() == []
