"""Эндпоинты клипа: согласие, валидация фото, идемпотентность, доступ."""
import io
import json
import threading
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import Base, ClipJob, SongDraft
from backend.main import app


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from backend.core.settings import settings
    # Секрет обязателен: без него подпись ссылок падает RuntimeError —
    # это поломка конфигурации, и API её намеренно не глушит.
    monkeypatch.setattr(settings, "audit_hmac_secret", "test-secret")
    # Загрузки — во временную папку. Без подмены каждый прогон тестов сыпал
    # фото в рабочее дерево (накопилось полсотни файлов, никто не убирал).
    # Именно подмена, а не уборка после: мусор не появится и если тест упал.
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


def _photo() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (10, 20, 30)).save(buf, format="JPEG")
    return buf.getvalue()


def _hero_role() -> str:
    """Роль единственного фото: герой. Форма шлёт роли рядом с файлами."""
    return json.dumps([{"role": "hero", "ord": 0}])


def _draft_id() -> str:
    from backend.db import session as sm
    s = sm.SessionLocal()
    d = SongDraft(event="юбилей", genre="pop", lyrics="[verse]\nстрока\n",
                  heroes=[], guests=[], track_path="/m/a.mp3")
    s.add(d)
    s.commit()
    return str(d.id)


def test_start_requires_consent(client):
    """Без отметки о правах на фото запуск запрещён."""
    did = _draft_id()
    r = client.post(f"/clip/{did}/start",
                    files={"photos": ("h.jpg", _photo(), "image/jpeg")},
                    data={"contact": "@m", "contact_kind": "telegram",
                          "consent": "false", "roles": _hero_role()})
    assert r.status_code == 400
    assert "согласие" in r.json()["detail"].lower()


def test_start_rejects_non_image(client):
    """Расширение .jpg не спасает: содержимое проверяется."""
    did = _draft_id()
    r = client.post(f"/clip/{did}/start",
                    files={"photos": ("h.jpg", b"MZ\x90\x00" * 100, "image/jpeg")},
                    data={"contact": "@m", "contact_kind": "telegram",
                          "consent": "true", "roles": _hero_role()})
    assert r.status_code == 400


def test_start_creates_job(client):
    """Валидный запрос создаёт задачу и возвращает её id."""
    did = _draft_id()
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        r = client.post(f"/clip/{did}/start",
                        files={"photos": ("h.jpg", _photo(), "image/jpeg")},
                        data={"contact": "@m", "contact_kind": "telegram",
                              "consent": "true", "roles": _hero_role()})
    assert r.status_code == 200
    assert "job_id" in r.json()


def test_start_is_idempotent(client):
    """Второй запуск не создаёт вторую генерацию — 450 кредитов не сгорают."""
    did = _draft_id()
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        a = client.post(f"/clip/{did}/start",
                        files={"photos": ("h.jpg", _photo(), "image/jpeg")},
                        data={"contact": "@m", "contact_kind": "telegram",
                              "consent": "true", "roles": _hero_role()}).json()
        b = client.post(f"/clip/{did}/start",
                        files={"photos": ("h.jpg", _photo(), "image/jpeg")},
                        data={"contact": "@m", "contact_kind": "telegram",
                              "consent": "true", "roles": _hero_role()}).json()
    assert a["job_id"] == b["job_id"]

    from backend.db import session as sm
    s = sm.SessionLocal()
    assert s.query(ClipJob).count() == 1


@pytest.mark.parametrize("fmt, name, ext", [
    ("JPEG", "h.png", ".jpg"),   # имя врёт — расширение берём по содержимому
    ("PNG", "h.jpg", ".png"),
    ("WEBP", "h.jpg", ".webp"),
])
def test_saved_photo_has_extension_by_content(client, tmp_path, fmt, name, ext):
    """Файл сохраняется с расширением по РЕАЛЬНОМУ содержимому.

    Без расширения KIE отвечает 500 «File type not supported» — тип он
    определяет по имени файла (инцидент 2026-07-21). Имя при этом остаётся
    своим (uuid): из пользовательского берётся ровно ничего.
    """
    did = _draft_id()
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (10, 20, 30)).save(buf, format=fmt)
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        r = client.post(f"/clip/{did}/start",
                        files={"photos": (name, buf.getvalue(), "image/jpeg")},
                        data={"contact": "@m", "contact_kind": "telegram",
                              "consent": "true", "roles": _hero_role()})
    assert r.status_code == 200

    saved = next((tmp_path / "upload").iterdir())
    assert saved.suffix == ext
    # Имя своё (uuid), из присланного не берётся ничего — защита от обхода
    # каталога остаётся в силе.
    assert saved.stem != Path(name).stem
    assert len(saved.stem) == 32


def test_file_requires_valid_signature(client):
    """Без подписи файл не отдаётся — перебор ID бесполезен."""
    r = client.get(f"/clip/{uuid.uuid4()}/file?exp=9999999999&sig=WRONG")
    assert r.status_code in (403, 404)


def test_unknown_draft_404(client):
    """Неизвестный черновик — 404, а не создание задачи в пустоту."""
    r = client.post(f"/clip/{uuid.uuid4()}/start",
                    files={"photos": ("h.jpg", _photo(), "image/jpeg")},
                    data={"contact": "@m", "contact_kind": "telegram",
                          "consent": "true", "roles": _hero_role()})
    assert r.status_code == 404


def test_concurrent_start_creates_one_job(client):
    """Два ОДНОВРЕМЕННЫХ запуска дают одну задачу, а не две.

    Прод 13.08.2026: клип запустился дважды и сжёг весь баланс (~1000 кр.)
    — в логах каждая строка продублирована, три фото загружены дважды,
    деньги кончились на 6-й сцене из 7. Заплатили за два клипа, не получили
    ни одного.

    Причина — проверка-до-вставки: между `select` живой задачи и созданием
    job код пишет фото на диск, и в это окно (сотни мс) оба запроса видят
    пустоту. Последовательный `test_start_is_idempotent` дефект не ловит:
    при втором запросе первая задача уже в БД.

    Гонка воспроизводится не потоками (TestClient гонит запросы через один
    портал и на двух сразу виснет), а тем, что делает её на проде: второй
    запрос успевает создать задачу, пока первый пишет фото. Барьер —
    вызов настоящего create_clip_job из подменённой записи фото: к моменту
    возврата первого запроса в БД уже лежит чужая живая задача.
    """
    did = _draft_id()
    from backend.api import clip as clip_api

    state = {"raced": False, "other": None}
    real_write = Path.write_bytes

    def racing_write(self, data):
        """Имитирует второй запрос, вклинившийся в окно записи фото."""
        out = real_write(self, data)
        if not state["raced"]:
            state["raced"] = True
            # Второй запрос дошёл до создания задачи первым.
            state["other"] = clip_api.create_clip_job(
                did, contact="@m", contact_kind="telegram",
                photos=[(str(self), "hero", 0)])
        return out

    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)), \
            patch.object(Path, "write_bytes", racing_write):
        r = client.post(f"/clip/{did}/start",
                        files={"photos": ("h.jpg", _photo(), "image/jpeg")},
                        data={"contact": "@m", "contact_kind": "telegram",
                              "consent": "true", "roles": _hero_role()})

    assert r.status_code == 200
    from backend.db import session as sm
    s = sm.SessionLocal()
    # Главное: платная генерация ровно одна. Запрос, проигравший гонку,
    # обязан подключиться к уже идущей сборке, а не создать вторую.
    assert s.query(ClipJob).count() == 1
    assert r.json()["job_id"] == state["other"]
