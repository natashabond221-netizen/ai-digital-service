# Клип к песне — план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** По готовой песне Studio собрать вертикальный клип 720×1280 с лицом героя и доставить ссылку на него в Telegram/почту.

**Architecture:** Фоновый `ClipJob` (зеркалит существующий `SongJob`) запускает конвейер: текст песни → `Script` → раскадровка Режиссёром → старт-кадры с лицом героя (Nano Banana image→image) → видеофрагменты (Grok Imagine 720p 9:16) → сборка ffmpeg → подписанная ссылка. Три из пяти шагов переиспользуют контент-фабрику.

**Tech Stack:** Python 3.11, FastAPI, LangGraph, SQLAlchemy + Alembic, PostgreSQL, httpx, ffmpeg, pytest.

## Global Constraints

- Спека: `docs/superpowers/specs/2026-07-20-studio-clip-design.md`.
- **Ни один автотест не ходит в платное API.** Все вызовы KIE подменяются.
- Все публичные функции job принимают `session_factory=get_session` — иначе тесты потребуют живой Postgres.
- Docstrings в Google Style, type hints обязательны.
- Ветка: `feat/studio-clip`. Коммиты локальные; push/merge/deploy — стоп-точки, только Михаил.
- Контракт Grok (выверен пробами 2026-07-20): `model="grok-imagine/image-to-video"`, `input.duration` — **строка**, `resolution="720p"`, `aspect_ratio="9:16"`, `mode="normal"`, `image_urls` — массив, `nsfw_checker=true`.
- Цена: 18 кредитов за 6 сек в 720p. Полный клип ~450 кредитов — беречь.

---

## Файловая структура

| Файл | Ответственность |
|------|-----------------|
| `backend/agents/content/factory/clip_job.py` (создать) | Жизненный цикл ClipJob: создание, стадии, ошибки, sanation |
| `backend/agents/content/factory/clip_pipeline.py` (создать) | Конвейер: Script из песни, кадры, видео, сборка |
| `backend/agents/content/factory/media_clients.py` (изменить) | `generate_video_grok()` — новый клиент |
| `backend/agents/content/factory/media_config.py` (изменить) | Константы Grok |
| `backend/agents/content/factory/media_nodes.py:318-360` (изменить) | Лицо героя в немых сценах |
| `backend/core/clip_signing.py` (создать) | HMAC-подпись ссылок на клип |
| `backend/core/image_validation.py` (создать) | Проверка загружаемого фото |
| `backend/api/clip.py` (создать) | Эндпоинты: загрузка фото, запуск, статус, выдача |
| `backend/db/models.py` (изменить) | Модель `ClipJob` |
| `alembic/versions/*_clip_job.py` (создать) | Миграция |
| `backend/main.py:25-35` (изменить) | Sanation при старте |

Порядок задач: инфраструктура (1-4) → конвейер (5-9) → API (10-11) → приёмка (12).

---

### Task 1: Модель ClipJob и миграция

**Files:**
- Modify: `backend/db/models.py` (после `SongJob`, ~строка 905)
- Create: `alembic/versions/20260720_1200_clip_job.py`
- Test: `tests/test_clip_job.py`

**Interfaces:**
- Produces: модель `ClipJob` с полями `id, draft_id, status, stage, started_at, last_seen_at, finished_at, error_msg, clip_path, contact, contact_kind, consent_at, photo_path, scenes_done, scenes_total`

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_clip_job.py
"""Тесты жизненного цикла ClipJob."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import Base, ClipJob, SongDraft


def _factory():
    """SQLite in-memory: одно соединение на все сессии."""
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    from backend.db import session as sm
    return sm.sessionmaker(bind=engine, expire_on_commit=False)


def test_clip_job_model_fields():
    """Модель хранит связь с драфтом, согласие и прогресс по сценам."""
    Session_ = _factory()
    s = Session_()
    d = SongDraft(event="юбилей", genre="pop", lyrics="[verse] x",
                  heroes=[], guests=[])
    s.add(d)
    s.commit()

    job = ClipJob(id=uuid.uuid4(), draft_id=d.id, status="running",
                  stage="queued", contact="@mihail", contact_kind="telegram",
                  consent_at=datetime.now(timezone.utc),
                  scenes_total=12, scenes_done=0)
    s.add(job)
    s.commit()

    got = s.get(ClipJob, job.id)
    assert got.draft_id == d.id
    assert got.status == "running"
    assert got.consent_at is not None
    assert got.scenes_total == 12
    assert got.clip_path is None
```

- [ ] **Step 2: Убедиться, что тест падает**

Run: `.venv/bin/pytest tests/test_clip_job.py::test_clip_job_model_fields -v`
Expected: FAIL — `ImportError: cannot import name 'ClipJob'`

- [ ] **Step 3: Добавить модель**

```python
# backend/db/models.py, после класса SongJob
class ClipJob(Base):
    """Один запуск сборки клипа по готовой песне.

    Зеркалит SongJob: status/stage/heartbeat для SSE-прогресса, sanation
    на старте FastAPI закрывает задачи, не пережившие рестарт.
    """

    __tablename__ = "clip_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    draft_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("song_drafts.id", ondelete="SET NULL"),
        nullable=True)
    stage: Mapped[str | None] = mapped_column(String(32))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    error_msg: Mapped[str | None] = mapped_column(String(512))
    clip_path: Mapped[str | None] = mapped_column(String(512))
    contact: Mapped[str | None] = mapped_column(String(255))
    contact_kind: Mapped[str | None] = mapped_column(String(16))
    consent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    photo_path: Mapped[str | None] = mapped_column(String(512))
    scenes_total: Mapped[int] = mapped_column(Integer, nullable=False,
                                              server_default="0")
    scenes_done: Mapped[int] = mapped_column(Integer, nullable=False,
                                             server_default="0")
```

Проверить, что `Integer` есть в импортах вверху файла; если нет — добавить в существующую строку импорта из `sqlalchemy`.

- [ ] **Step 4: Тест проходит**

Run: `.venv/bin/pytest tests/test_clip_job.py::test_clip_job_model_fields -v`
Expected: PASS

- [ ] **Step 5: Миграция**

```python
# alembic/versions/20260720_1200_clip_job.py
"""clip_jobs

Revision ID: 20260720_1200
Revises: 20260717_1700
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "20260720_1200"
down_revision = "20260717_1700"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "clip_jobs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False, index=True),
        sa.Column("draft_id", UUID(as_uuid=True),
                  sa.ForeignKey("song_drafts.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("stage", sa.String(32)),
        sa.Column("started_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_msg", sa.String(512)),
        sa.Column("clip_path", sa.String(512)),
        sa.Column("contact", sa.String(255)),
        sa.Column("contact_kind", sa.String(16)),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("photo_path", sa.String(512)),
        sa.Column("scenes_total", sa.Integer, nullable=False,
                  server_default="0"),
        sa.Column("scenes_done", sa.Integer, nullable=False,
                  server_default="0"),
    )


def downgrade() -> None:
    op.drop_table("clip_jobs")
```

Сверить `down_revision` с фактической головой: `.venv/bin/alembic heads`. Если голова не `20260717_1700` — подставить актуальную.

Проверить миграцию в обе стороны на локальной БД, прежде чем считать задачу готовой:

```bash
.venv/bin/alembic upgrade head && .venv/bin/alembic downgrade -1 && .venv/bin/alembic upgrade head
```

Expected: три команды без ошибок. Неоткатываемая миграция на проде означает, что при неудачном выкате назад дороги нет.

**Порядок при деплое (стоп-точка Михаила):** сборка образа → `alembic upgrade head` → рестарт. Именно в этом порядке — обратный ловился на прошлом выкате Studio.

- [ ] **Step 6: Коммит**

```bash
git add backend/db/models.py alembic/versions/20260720_1200_clip_job.py tests/test_clip_job.py
git commit -m "feat(clip): модель ClipJob и миграция"
```

---

### Task 2: Проверка загружаемого фото

**Files:**
- Create: `backend/core/image_validation.py`
- Test: `tests/test_image_validation.py`

**Interfaces:**
- Produces: `validate_photo(data: bytes) -> tuple[str, int, int]` — возвращает `(формат, ширина, высота)`, бросает `PhotoRejected` при отказе.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_image_validation.py
"""Тесты приёма фото героя: тип по содержимому, размер, габариты."""
import io

import pytest
from PIL import Image

from backend.core.image_validation import PhotoRejected, validate_photo


def _png(w: int = 512, h: int = 512) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (120, 90, 60)).save(buf, format="PNG")
    return buf.getvalue()


def test_valid_png_accepted():
    fmt, w, h = validate_photo(_png())
    assert fmt == "PNG"
    assert (w, h) == (512, 512)


def test_disguised_executable_rejected():
    """Файл с расширением .jpg, но не картинка — отвергается."""
    with pytest.raises(PhotoRejected, match="не изображение"):
        validate_photo(b"MZ\x90\x00" + b"\x00" * 2048)


def test_oversize_rejected():
    """Больше 10 МБ — отказ до всякой распаковки."""
    with pytest.raises(PhotoRejected, match="слишком большой"):
        validate_photo(b"\x89PNG\r\n\x1a\n" + b"\x00" * (10 * 1024 * 1024 + 1))


def test_too_small_rejected():
    """KIE требует минимум 256x256."""
    with pytest.raises(PhotoRejected, match="слишком маленькое"):
        validate_photo(_png(100, 100))


def test_decompression_bomb_rejected():
    """Огромные габариты при малом весе — отказ, а не попытка распаковки."""
    buf = io.BytesIO()
    Image.new("RGB", (20000, 20000), (0, 0, 0)).save(buf, format="PNG")
    with pytest.raises(PhotoRejected):
        validate_photo(buf.getvalue())
```

- [ ] **Step 2: Убедиться, что падает**

Run: `.venv/bin/pytest tests/test_image_validation.py -v`
Expected: FAIL — `ModuleNotFoundError: backend.core.image_validation`

- [ ] **Step 3: Реализация**

```python
# backend/core/image_validation.py
"""Проверка фото героя перед отправкой в генерацию.

Тип определяется по содержимому файла, не по расширению и не по
заголовку Content-Type: оба задаются клиентом и подделываются.
"""
from __future__ import annotations

import io

from PIL import Image

MAX_BYTES = 10 * 1024 * 1024
MIN_SIDE = 256
MAX_SIDE = 8192
ALLOWED = {"JPEG", "PNG", "WEBP"}


class PhotoRejected(ValueError):
    """Фото не принято: причина в тексте исключения (показывается пользователю)."""


def validate_photo(data: bytes) -> tuple[str, int, int]:
    """Проверяет фото героя.

    Args:
        data: сырые байты загруженного файла.

    Returns:
        Кортеж (формат, ширина, высота).

    Raises:
        PhotoRejected: размер, формат или габариты не подходят.
    """
    if len(data) > MAX_BYTES:
        raise PhotoRejected("файл слишком большой (максимум 10 МБ)")
    try:
        img = Image.open(io.BytesIO(data))
        img.verify()
        img = Image.open(io.BytesIO(data))
    except Exception as exc:
        raise PhotoRejected("файл не изображение") from exc

    fmt = (img.format or "").upper()
    if fmt not in ALLOWED:
        raise PhotoRejected("не изображение поддерживаемого формата "
                            "(нужен JPEG, PNG или WebP)")
    w, h = img.size
    if w > MAX_SIDE or h > MAX_SIDE:
        raise PhotoRejected("изображение слишком большое по размеру кадра")
    if w < MIN_SIDE or h < MIN_SIDE:
        raise PhotoRejected(f"изображение слишком маленькое "
                            f"(минимум {MIN_SIDE}×{MIN_SIDE})")
    return fmt, w, h
```

- [ ] **Step 4: Тесты проходят**

Run: `.venv/bin/pytest tests/test_image_validation.py -v`
Expected: 5 passed

- [ ] **Step 5: Коммит**

```bash
git add backend/core/image_validation.py tests/test_image_validation.py
git commit -m "feat(clip): проверка фото по содержимому, размеру и габаритам"
```

---

### Task 3: Подписанные ссылки на клип

**Files:**
- Create: `backend/core/clip_signing.py`
- Test: `tests/test_clip_signing.py`

**Interfaces:**
- Consumes: образец — `backend/core/audit_signing.py`
- Produces: `sign_clip_url(clip_id: str, ttl_hours: int = 72) -> str`, `verify_clip_sig(clip_id: str, exp: int, sig: str) -> bool` — последняя бросает `RuntimeError`, если секрет не задан

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_clip_signing.py
"""Тесты подписи ссылок на клип: перебор ID не даёт доступа."""
import time

import pytest

from backend.core import clip_signing as cs


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setattr(cs.settings, "audit_hmac_secret", "test-secret-value")


def test_sign_and_verify_roundtrip():
    url = cs.sign_clip_url("abc-123")
    assert "exp=" in url and "sig=" in url
    exp = int(url.split("exp=")[1].split("&")[0])
    sig = url.split("sig=")[1]
    assert cs.verify_clip_sig("abc-123", exp, sig) is True


def test_other_clip_id_rejected():
    """Подпись от одного клипа не открывает другой — защита от перебора."""
    url = cs.sign_clip_url("abc-123")
    exp = int(url.split("exp=")[1].split("&")[0])
    sig = url.split("sig=")[1]
    assert cs.verify_clip_sig("other-999", exp, sig) is False


def test_expired_rejected():
    assert cs.verify_clip_sig("abc-123", int(time.time()) - 10, "x") is False


def test_tampered_sig_rejected():
    url = cs.sign_clip_url("abc-123")
    exp = int(url.split("exp=")[1].split("&")[0])
    assert cs.verify_clip_sig("abc-123", exp, "AAAA") is False


def test_missing_secret_raises_on_sign(monkeypatch):
    """Без секрета подписать нельзя — падаем, а не отдаём без защиты."""
    monkeypatch.setattr(cs.settings, "audit_hmac_secret", "")
    with pytest.raises(RuntimeError):
        cs.sign_clip_url("abc-123")


def test_missing_secret_raises_on_verify(monkeypatch):
    """Отсутствие секрета — ошибка конфигурации, а не «неверная подпись».

    Молчаливый False на проде выглядел бы как «все ссылки битые» без
    единой подсказки о причине.
    """
    monkeypatch.setattr(cs.settings, "audit_hmac_secret", "")
    with pytest.raises(RuntimeError):
        cs.verify_clip_sig("abc-123", int(time.time()) + 60, "whatever")


def test_default_ttl_is_short():
    """Ссылку нельзя отозвать, поэтому срок жизни держим коротким."""
    url = cs.sign_clip_url("abc-123")
    exp = int(url.split("exp=")[1].split("&")[0])
    assert exp - int(time.time()) <= 72 * 3600
```

- [ ] **Step 2: Убедиться, что падает**

Run: `.venv/bin/pytest tests/test_clip_signing.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализация**

Сначала прочитать `backend/core/audit_signing.py` целиком и повторить его стиль (импорт `settings`, `hmac.compare_digest`, base64url).

```python
# backend/core/clip_signing.py
"""HMAC-подпись ссылок на готовый клип.

Без подписи идентификатор клипа перебираем, а клип содержит лицо
человека — доступ обязан быть подтверждён секретом, известным только
backend. Секрет берётся из того же `audit_hmac_secret`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time

from backend.core.config import settings


def _canonical(clip_id: str, exp: int) -> bytes:
    """Строит подписываемую строку."""
    return f"clip:{clip_id}:{exp}".encode("utf-8")


def _mac(clip_id: str, exp: int) -> str:
    secret = (settings.audit_hmac_secret or "").encode("utf-8")
    if not secret:
        raise RuntimeError("audit_hmac_secret не задан — нельзя подписать "
                           "ссылку на клип")
    digest = hmac.new(secret, _canonical(clip_id, exp), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def sign_clip_url(clip_id: str, ttl_hours: int = 72) -> str:
    """Возвращает путь со сроком годности и подписью.

    Срок трое суток, а не неделя: отозвать выданную ссылку нельзя иначе
    как сменой общего секрета (что убьёт все остальные), поэтому окно
    утечки держим узким. Пользователь скачивает клип сразу, а за новой
    ссылкой возвращается в Studio.

    Args:
        clip_id: идентификатор ClipJob.
        ttl_hours: срок жизни ссылки в часах.

    Returns:
        Строка вида `/clip/<id>/file?exp=<ts>&sig=<base64url>`.

    Raises:
        RuntimeError: секрет не задан.
    """
    exp = int(time.time()) + ttl_hours * 3600
    return f"/clip/{clip_id}/file?exp={exp}&sig={_mac(clip_id, exp)}"


def verify_clip_sig(clip_id: str, exp: int, sig: str) -> bool:
    """Проверяет подпись и срок.

    Отсутствие секрета НЕ маскируется под неверную подпись: иначе на
    проде без секрета все ссылки молча перестанут работать, а причина
    останется невидимой. Такой случай — падение с RuntimeError.

    Args:
        clip_id: идентификатор из пути.
        exp: метка истечения из query.
        sig: подпись из query.

    Returns:
        True, если подпись верна и срок не истёк.

    Raises:
        RuntimeError: секрет не задан (ошибка конфигурации, не доступа).
    """
    if exp < int(time.time()):
        return False
    return hmac.compare_digest(_mac(clip_id, exp), sig)
```

- [ ] **Step 4: Тесты проходят**

Run: `.venv/bin/pytest tests/test_clip_signing.py -v`
Expected: 7 passed

- [ ] **Step 5: Коммит**

```bash
git add backend/core/clip_signing.py tests/test_clip_signing.py
git commit -m "feat(clip): HMAC-подпись ссылок на клип"
```

---

### Task 4: Клиент Grok Imagine

**Files:**
- Modify: `backend/agents/content/factory/media_config.py` (после строки 24)
- Modify: `backend/agents/content/factory/media_clients.py` (после `generate_video_veo`)
- Test: `tests/test_grok_client.py`

**Interfaces:**
- Produces: `generate_video_grok(prompt: str, *, image_url: str, duration: int = 6, max_wait: int = 600, poll_interval: int = 5) -> str` — возвращает URL готового mp4.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_grok_client.py
"""Тесты клиента Grok Imagine. Сеть не используется."""
import asyncio
from unittest.mock import patch

import pytest

from backend.agents.content.factory import media_clients as mc


class _Resp:
    def __init__(self, payload):
        self._p = payload
        self.status_code = 200
        self.text = str(payload)

    def json(self):
        return self._p

    def raise_for_status(self):
        return None


def _fake_client(create_payload, record_payloads, captured):
    """Фейковый httpx-клиент: пишет тело запроса в captured."""
    seq = list(record_payloads)

    class _C:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, **kw):
            captured["body"] = json
            return _Resp(create_payload)

        async def get(self, url, params=None, **kw):
            return _Resp(seq.pop(0) if len(seq) > 1 else seq[0])

    return _C()


def test_grok_request_body_matches_contract():
    """Контракт выверен пробами: duration строкой, 720p, 9:16, nsfw_checker."""
    captured = {}
    create = {"code": 200, "data": {"taskId": "t1"}}
    record = {"code": 200, "data": {"state": "success",
                                    "resultJson": '{"resultUrls":["http://x/v.mp4"]}'}}
    with patch.object(mc, "_client", lambda: _fake_client(create, [record], captured)):
        url = asyncio.run(mc.generate_video_grok(
            "тёплый свет", image_url="http://x/frame.png", poll_interval=0))

    assert url == "http://x/v.mp4"
    body = captured["body"]
    assert body["model"] == "grok-imagine/image-to-video"
    assert body["input"]["duration"] == "6", "duration должен быть строкой"
    assert body["input"]["resolution"] == "720p"
    assert body["input"]["aspect_ratio"] == "9:16"
    assert body["input"]["image_urls"] == ["http://x/frame.png"]
    assert body["input"]["nsfw_checker"] is True


def test_grok_fail_state_raises():
    """state=fail → MediaClientError с текстом причины."""
    captured = {}
    create = {"code": 200, "data": {"taskId": "t1"}}
    record = {"code": 200, "data": {"state": "fail",
                                    "failMsg": "upstream timed out"}}
    with patch.object(mc, "_client", lambda: _fake_client(create, [record], captured)):
        with pytest.raises(mc.MediaClientError, match="upstream timed out"):
            asyncio.run(mc.generate_video_grok(
                "x", image_url="http://x/f.png", poll_interval=0))


def test_grok_timeout_raises(monkeypatch):
    """Вечный waiting → таймаут после нескольких опросов, не зависание.

    Время подменяется, а не выставляется max_wait=0: иначе проверка
    срабатывала бы на первой итерации и цикл опроса не тестировался бы
    вообще.
    """
    captured = {}
    create = {"code": 200, "data": {"taskId": "t1"}}
    record = {"code": 200, "data": {"state": "waiting"}}

    ticks = iter([0, 10, 20, 30, 700])
    monkeypatch.setattr(mc.time, "monotonic", lambda: next(ticks))

    polls = {"n": 0}
    orig = _fake_client

    def counting_client(*a, **kw):
        c = orig(create, [record], captured)
        real_get = c.get

        async def get(*args, **kwargs):
            polls["n"] += 1
            return await real_get(*args, **kwargs)

        c.get = get
        return c

    with patch.object(mc, "_client", counting_client):
        with pytest.raises(mc.MediaClientError, match="timeout"):
            asyncio.run(mc.generate_video_grok(
                "x", image_url="http://x/f.png", max_wait=600,
                poll_interval=0))

    assert polls["n"] >= 3, "цикл опроса должен был отработать несколько раз"
```

- [ ] **Step 2: Убедиться, что падает**

Run: `.venv/bin/pytest tests/test_grok_client.py -v`
Expected: FAIL — `AttributeError: generate_video_grok`

- [ ] **Step 3: Константы**

```python
# backend/agents/content/factory/media_config.py, после строки 24
# Grok Imagine image→video — выбран для клипа к песне: 18 кредитов за 6 сек
# в 720p против 40 у Kling (проба 2026-07-20). duration — СТРОКА, иначе 500.
# 30 сек доступны только в 480p (720p+30s = таймаут upstream), поэтому режем
# клип на куски по 6 секунд.
GROK_VIDEO_MODEL = "grok-imagine/image-to-video"
GROK_RESOLUTION = "720p"
GROK_ASPECT = "9:16"
GROK_MODE = "normal"
CLIP_SCENE_SEC = 6
```

- [ ] **Step 4: Клиент**

```python
# backend/agents/content/factory/media_clients.py, после generate_video_veo
async def generate_video_grok(
    prompt: str, *, image_url: str, duration: int = 6,
    max_wait: int = 600, poll_interval: int = 5,
) -> str:
    """Оживляет старт-кадр через Grok Imagine (jobs/createTask).

    Контракт выверен пробами к KIE 2026-07-20: `duration` передаётся
    строкой (иначе HTTP 500), разрешение 720p, вертикальный кадр.

    Args:
        prompt: описание движения камеры и настроения.
        image_url: публичный URL старт-кадра.
        duration: длительность в секундах.
        max_wait: предельное ожидание готовности, секунды.
        poll_interval: пауза между опросами, секунды.

    Returns:
        URL готового mp4.

    Raises:
        MediaClientError: задача упала, истёк таймаут или сеть недоступна.
    """
    body = {
        "model": cfg.GROK_VIDEO_MODEL,
        "input": {
            "prompt": prompt,
            "image_urls": [image_url],
            "duration": str(duration),
            "resolution": cfg.GROK_RESOLUTION,
            "aspect_ratio": cfg.GROK_ASPECT,
            "mode": cfg.GROK_MODE,
            "nsfw_checker": True,
        },
    }
    try:
        async with _client() as c:
            r = await c.post(f"{cfg.KIE_BASE_URL}/api/v1/jobs/createTask",
                             json=body)
            r.raise_for_status()
            task_id = ((r.json() or {}).get("data") or {}).get("taskId")
            if not task_id:
                raise MediaClientError(f"grok no taskId: {r.text[:200]}")

            start = time.monotonic()
            while True:
                if time.monotonic() - start > max_wait:
                    raise MediaClientError(f"grok {task_id} timeout {max_wait}s")
                rr = await c.get(f"{cfg.KIE_BASE_URL}/api/v1/jobs/recordInfo",
                                 params={"taskId": task_id})
                rr.raise_for_status()
                data = (rr.json() or {}).get("data") or {}
                state = data.get("state")
                if state == "success":
                    raw = data.get("resultJson") or "{}"
                    urls = (json.loads(raw) or {}).get("resultUrls") or []
                    if not urls:
                        raise MediaClientError(
                            f"grok {task_id}: пустой resultUrls")
                    return urls[0]
                if state == "fail":
                    raise MediaClientError(
                        f"grok {task_id}: {data.get('failMsg') or 'fail'}")
                await asyncio.sleep(poll_interval)
    except httpx.HTTPError as exc:
        raise MediaClientError(f"grok HTTP: {exc}") from exc
```

Проверить, что вверху файла есть импорты `json`, `asyncio`, `time`, `httpx` и `media_config as cfg`; добавить недостающие.

- [ ] **Step 5: Тесты проходят**

Run: `.venv/bin/pytest tests/test_grok_client.py -v`
Expected: 3 passed

- [ ] **Step 6: Коммит**

```bash
git add backend/agents/content/factory/media_clients.py backend/agents/content/factory/media_config.py tests/test_grok_client.py
git commit -m "feat(clip): клиент Grok Imagine (720p, 9:16, duration строкой)"
```

---

### Task 5: Лицо героя в немых сценах

Разведка показала: `_silent_start_frame` генерит кадр text→image без референса, поэтому в немых сценах лицо героя теряется. Для клипа это критично — почти все сцены немые.

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py:318-360`
- Test: `tests/test_silent_frame_face.py`

**Interfaces:**
- Consumes: `cfg.KIE_SCENE_FRAME_MODEL`
- Produces: `_silent_start_frame(client, prompt, niche, index, *, frame_host="redpanda", image_provider="kie", ref_path: str | None = None) -> str` — новый параметр `ref_path`.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_silent_frame_face.py
"""Немая сцена должна сохранять лицо героя: image→image с референсом."""
import asyncio
from unittest.mock import AsyncMock, patch

from backend.agents.content.factory import media_nodes as mn
from backend.agents.content.factory import media_config as cfg


class _Client:
    def __init__(self):
        self.calls = []

    async def create_and_wait(self, *, model, input, **kw):
        self.calls.append({"model": model, "input": input})
        return "http://x/frame.png", "task-1"


def test_silent_frame_uses_reference_when_given():
    """С ref_path кадр идёт через image→image модель и несёт image_url."""
    c = _Client()
    with patch.object(mn, "upload_file",
                      new=AsyncMock(return_value="http://x/ref.png")), \
         patch.object(mn, "_download", new=AsyncMock(return_value="/m/f.png")):
        asyncio.run(mn._silent_start_frame(
            c, "герой у окна", "music_clip", 3, ref_path="/m/ref_hero.png"))

    assert c.calls[0]["model"] == cfg.KIE_SCENE_FRAME_MODEL
    assert c.calls[0]["input"]["image_url"] == "http://x/ref.png"


def test_silent_frame_without_reference_is_text_to_image():
    """Без ref_path поведение прежнее — не ломаем существующие ролики."""
    c = _Client()
    with patch.object(mn, "_download", new=AsyncMock(return_value="/m/f.png")):
        asyncio.run(mn._silent_start_frame(c, "закат", "sales_reels", 1))

    assert "image_url" not in c.calls[0]["input"]
    assert c.calls[0]["model"] == cfg.KIE_REF_MODEL
```

- [ ] **Step 2: Убедиться, что падает**

Run: `.venv/bin/pytest tests/test_silent_frame_face.py -v`
Expected: FAIL — `_silent_start_frame() got an unexpected keyword argument 'ref_path'`

- [ ] **Step 3: Реализация**

Прочитать `media_nodes.py:318-360` целиком. Добавить параметр `ref_path: str | None = None` в сигнатуру и развилку перед вызовом `create_and_wait`:

```python
    # Референс есть → image→image, лицо героя сохраняется. Без него —
    # прежнее поведение text→image (не ломаем существующие ролики).
    if ref_path:
        model = cfg.KIE_SCENE_FRAME_MODEL
        payload = {
            "prompt": (f"Тот же самый человек с референс-фото, сохрани лицо "
                       f"и внешность без изменений. {prompt}"),
            "image_url": await upload_file(ref_path),
            "aspect_ratio": "9:16",
            "output_format": "png",
        }
    else:
        model = cfg.KIE_REF_MODEL
        payload = {"prompt": prompt, "aspect_ratio": "9:16",
                   "output_format": "png"}
    url, _ = await client.create_and_wait(
        model=model, input=payload,
        max_wait=cfg.FRAME_MAX_WAIT, poll_interval=cfg.FRAME_POLL)
```

Существующее тело, формирующее payload без референса, заменяется этой развилкой — не добавляется рядом.

- [ ] **Step 4: Тесты проходят**

Run: `.venv/bin/pytest tests/test_silent_frame_face.py -v`
Expected: 2 passed

- [ ] **Step 5: Регрессия фабрики**

Run: `.venv/bin/pytest tests/ -k "media or factory or produce" -q`
Expected: без новых падений — существующие ролики не сломаны

- [ ] **Step 6: Коммит**

```bash
git add backend/agents/content/factory/media_nodes.py tests/test_silent_frame_face.py
git commit -m "fix(factory): лицо героя в немых сценах через image→image"
```

---

### Task 6: Раскадровка песни в Script

**Files:**
- Create: `backend/agents/content/factory/clip_pipeline.py`
- Test: `tests/test_clip_storyboard.py`

**Interfaces:**
- Consumes: `Script`, `Beat` из `script_schemas.py`
- Produces: `song_to_script(lyrics: str, *, title: str, event: str, scene_sec: int = 6, limit: int | None = None) -> Script`

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_clip_storyboard.py
"""Текст песни → Script для Режиссёра. LLM не вызывается."""
from backend.agents.content.factory.clip_pipeline import song_to_script

LYRICS = """[verse]
Дед выходил на рассвете к реке
Лодка качалась на серой воде

[chorus]
Годы летели быстрее чем дым
Ты для нас навсегда молодым
"""


def test_beats_follow_lyric_lines():
    """Каждая строка песни даёт бит — картинка совпадает со словами."""
    sc = song_to_script(LYRICS, title="Деду", event="юбилей")
    lines = [b.line for b in sc.beats]
    assert "Дед выходил на рассвете к реке" in lines
    assert "Ты для нас навсегда молодым" in lines
    assert sc.aspect_ratio == "9:16"
    assert sc.mode == "music_clip"


def test_service_markers_dropped():
    """Разметка Suno [verse]/[chorus] в кадр не попадает."""
    sc = song_to_script(LYRICS, title="Деду", event="юбилей")
    assert all("[" not in (b.line or "") for b in sc.beats)


def test_limit_for_debug_mode():
    """Отладочный режим: 2 сцены вместо всех — прогон за копейки."""
    sc = song_to_script(LYRICS, title="Деду", event="юбилей", limit=2)
    assert len(sc.beats) == 2


def test_empty_lyrics_raises():
    import pytest
    with pytest.raises(ValueError, match="пустой текст"):
        song_to_script("   ", title="x", event="y")


def test_duration_matches_scene_count():
    sc = song_to_script(LYRICS, title="Деду", event="юбилей", scene_sec=6)
    assert sc.target_duration_sec == len(sc.beats) * 6
```

- [ ] **Step 2: Убедиться, что падает**

Run: `.venv/bin/pytest tests/test_clip_storyboard.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализация**

```python
# backend/agents/content/factory/clip_pipeline.py
"""Конвейер сборки клипа по готовой песне.

Раскадровка строится из текста песни напрямую, без Сценариста: слова уже
написаны, выдумывать три варианта не нужно. Готовый Script уходит в
production_graph.run(script=...).
"""
from __future__ import annotations

import re

from .script_schemas import Beat, Script

_MARKER = re.compile(r"^\s*\[[^\]]*\]\s*$")


def _lyric_lines(lyrics: str) -> list[str]:
    """Отбрасывает служебную разметку Suno и пустые строки."""
    out: list[str] = []
    for raw in lyrics.splitlines():
        line = raw.strip()
        if not line or _MARKER.match(line):
            continue
        out.append(re.sub(r"\[[^\]]*\]", "", line).strip())
    return [x for x in out if x]


def song_to_script(lyrics: str, *, title: str, event: str,
                   scene_sec: int = 6, limit: int | None = None) -> Script:
    """Собирает Script из текста песни: одна строка — один кадр.

    Args:
        lyrics: текст песни, возможно с разметкой Suno.
        title: название песни.
        event: повод (юбилей, свадьба) — задаёт тон.
        scene_sec: длительность одной сцены в секундах.
        limit: ограничение числа сцен для отладочного режима.

    Returns:
        Script с битами по строкам песни.

    Raises:
        ValueError: текст пуст после очистки разметки.
    """
    lines = _lyric_lines(lyrics)
    if not lines:
        raise ValueError("пустой текст песни — нечего раскадровывать")
    if limit is not None:
        lines = lines[:limit]

    beats = [
        Beat(index=i, purpose="verse", action=line, who=["hero"],
             line=line, sung_on_screen=False)
        for i, line in enumerate(lines)
    ]
    return Script(
        mode="music_clip",
        topic=f"{title} — {event}",
        logline=f"Клип-поздравление «{title}» на {event}",
        tone="тёплый, personal, кинематографичный",
        beats=beats,
        message=f"Поздравление с {event}",
        target_duration_sec=float(len(beats) * scene_sec),
        aspect_ratio="9:16",
    )
```

- [ ] **Step 4: Тесты проходят**

Run: `.venv/bin/pytest tests/test_clip_storyboard.py -v`
Expected: 5 passed

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/content/factory/clip_pipeline.py tests/test_clip_storyboard.py
git commit -m "feat(clip): раскадровка песни в Script по строчкам"
```

---

### Task 7: Параллельная генерация сцен — повторы, заглушка, кэш прогона

Три требования спеки в одной задаче: ограниченный параллелизм, устойчивость к падению отдельной сцены и переиспользование готовых фрагментов. Кэш пишется здесь же, а не отдельной задачей: он меняет тело `render_scenes`, и разделение заставило бы переписывать функцию дважды.

**Files:**
- Modify: `backend/agents/content/factory/clip_pipeline.py`
- Test: `tests/test_clip_scenes.py`

**Interfaces:**
- Consumes: `generate_video_grok` (Task 4)
- Produces: `render_scenes(scenes: list[dict], *, video_fn, concurrency: int = 4, retries: int = 2, backoff_sec: float = 5.0, cache_dir: str | None = None, on_progress=None) -> list[dict]` — каждый элемент `{"index": int, "path": str, "status": "done"|"still"}`. При `"still"` в `path` лежит PNG старт-кадра, не видео: сборка обязана превратить его в статичный фрагмент.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_clip_scenes.py
"""Генерация сцен: параллельность, повторы, заглушка, кэш прогона."""
import asyncio
import json
from unittest.mock import patch

from backend.agents.content.factory.clip_pipeline import render_scenes

SCENES = [{"index": i, "prompt": f"кадр {i}", "frame_url": f"http://x/{i}.png"}
          for i in range(5)]


def test_all_scenes_rendered():
    async def ok(prompt, *, image_url, **kw):
        return f"http://v/{image_url[-5]}.mp4"

    res = asyncio.run(render_scenes(SCENES, video_fn=ok))
    assert len(res) == 5
    assert all(r["status"] == "done" for r in res)


def test_retries_then_succeeds():
    """Первая попытка падает, вторая проходит — сцена спасена."""
    calls = {"n": 0}

    async def flaky(prompt, *, image_url, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("upstream timed out")
        return "http://v/ok.mp4"

    res = asyncio.run(render_scenes(SCENES[:1], video_fn=flaky,
                                    backoff_sec=0))
    assert res[0]["status"] == "done"
    assert calls["n"] == 2


def test_falls_back_to_still_after_retries():
    """Исчерпав повторы, сцена становится статичным кадром, а не дырой."""
    async def always_fail(prompt, *, image_url, **kw):
        raise RuntimeError("boom")

    res = asyncio.run(render_scenes(SCENES[:1], video_fn=always_fail,
                                    retries=2, backoff_sec=0))
    assert res[0]["status"] == "still"
    assert res[0]["path"] == "http://x/0.png"


def test_slot_released_between_retries():
    """Зависшая сцена не держит слот на повторе — иначе конвейер встаёт.

    Две сцены, лимит 1. Первая падает и уходит на повтор; вторая обязана
    успеть проскочить, а не ждать окончания всех попыток первой.
    """
    order = []

    async def fail_first(prompt, *, image_url, **kw):
        if image_url.endswith("0.png"):
            order.append("first-try")
            raise RuntimeError("boom")
        order.append("second-scene")
        return "http://v/ok.mp4"

    asyncio.run(render_scenes(SCENES[:2], video_fn=fail_first,
                              concurrency=1, retries=2, backoff_sec=0))
    assert order.index("second-scene") < len(order) - 1, \
        "вторая сцена должна пройти до последней попытки первой"


def test_backoff_waits_between_attempts():
    """Между попытками есть пауза — мгновенный повтор отобьётся так же."""
    slept = []

    async def always_fail(prompt, *, image_url, **kw):
        raise RuntimeError("429")

    async def fake_sleep(sec):
        slept.append(sec)

    with patch.object(asyncio, "sleep", new=fake_sleep):
        asyncio.run(render_scenes(SCENES[:1], video_fn=always_fail,
                                  retries=3, backoff_sec=5))
    assert slept == [5, 10], "пауза растёт линейно, после последней не спим"


def test_concurrency_is_bounded():
    """Одновременных задач не больше лимита — иначе KIE отобьёт по лимитам."""
    peak = {"now": 0, "max": 0}

    async def slow(prompt, *, image_url, **kw):
        peak["now"] += 1
        peak["max"] = max(peak["max"], peak["now"])
        await asyncio.sleep(0.01)
        peak["now"] -= 1
        return "http://v/x.mp4"

    asyncio.run(render_scenes(SCENES, video_fn=slow, concurrency=2))
    assert peak["max"] <= 2


def test_progress_callback_fires():
    """Прогресс сообщается по мере готовности — для SSE."""
    seen = []

    async def ok(prompt, *, image_url, **kw):
        return "http://v/x.mp4"

    asyncio.run(render_scenes(SCENES, video_fn=ok,
                              on_progress=lambda d, t: seen.append((d, t))))
    assert seen[-1] == (5, 5)


def test_order_preserved():
    """Результат отсортирован по index, несмотря на параллельность."""
    async def jittery(prompt, *, image_url, **kw):
        await asyncio.sleep(0.01 if "0" in image_url else 0)
        return "http://v/x.mp4"

    res = asyncio.run(render_scenes(SCENES, video_fn=jittery))
    assert [r["index"] for r in res] == [0, 1, 2, 3, 4]


def test_cached_scene_is_not_regenerated(tmp_path):
    """Готовая сцена берётся из кэша — повтор прогона за неё не платит."""
    cache = tmp_path / "job-1"
    cache.mkdir()
    (cache / "scene_0.json").write_text(
        json.dumps({"path": "http://v/cached0.mp4", "status": "done"}),
        encoding="utf-8")
    calls = []

    async def video(prompt, *, image_url, **kw):
        calls.append(image_url)
        return "http://v/fresh.mp4"

    res = asyncio.run(render_scenes(SCENES, video_fn=video,
                                    cache_dir=str(cache)))
    assert res[0]["path"] == "http://v/cached0.mp4"
    assert len(calls) == 4, "нулевая сцена из кэша, остальные четыре платные"


def test_successful_scene_is_cached(tmp_path):
    """Успешная сцена ложится в кэш — переживёт падение соседней."""
    cache = tmp_path / "job-2"

    async def video(prompt, *, image_url, **kw):
        return "http://v/x.mp4"

    asyncio.run(render_scenes(SCENES[:1], video_fn=video,
                              cache_dir=str(cache)))
    saved = json.loads((cache / "scene_0.json").read_text(encoding="utf-8"))
    assert saved["path"] == "http://v/x.mp4"


def test_still_fallback_is_not_cached(tmp_path):
    """Заглушку не кэшируем: при повторе стоит попробовать снова."""
    cache = tmp_path / "job-3"
    cache.mkdir()

    async def always_fail(prompt, *, image_url, **kw):
        raise RuntimeError("boom")

    asyncio.run(render_scenes(SCENES[:1], video_fn=always_fail,
                              retries=1, backoff_sec=0, cache_dir=str(cache)))
    assert not (cache / "scene_0.json").exists()


def test_corrupt_cache_falls_back_to_generation(tmp_path):
    """Битый файл кэша не роняет прогон, сцена генерится заново."""
    cache = tmp_path / "job-4"
    cache.mkdir()
    (cache / "scene_0.json").write_text("{не json", encoding="utf-8")

    async def video(prompt, *, image_url, **kw):
        return "http://v/fresh.mp4"

    res = asyncio.run(render_scenes(SCENES[:1], video_fn=video,
                                    cache_dir=str(cache)))
    assert res[0]["path"] == "http://v/fresh.mp4"
```

- [ ] **Step 2: Убедиться, что падает**

Run: `.venv/bin/pytest tests/test_clip_scenes.py -v`
Expected: FAIL — `ImportError: render_scenes`

- [ ] **Step 3: Реализация**

```python
# backend/agents/content/factory/clip_pipeline.py, дополнить
import asyncio
import json
from pathlib import Path
from typing import Any, Callable

from loguru import logger


def _cache_get(cache_dir: str | None, index: int) -> dict | None:
    """Читает готовую сцену из кэша прогона.

    Args:
        cache_dir: папка кэша задачи или None.
        index: номер сцены.

    Returns:
        Словарь `{"path", "status"}` или None, если сцены в кэше нет.
    """
    if not cache_dir:
        return None
    f = Path(cache_dir) / f"scene_{index}.json"
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("битый кэш сцены {}, генерю заново", index)
        return None


def _cache_put(cache_dir: str | None, index: int, result: dict) -> None:
    """Сохраняет готовую сцену, чтобы повтор прогона за неё не платил."""
    if not cache_dir or result.get("status") != "done":
        return
    try:
        d = Path(cache_dir)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"scene_{index}.json").write_text(
            json.dumps({"path": result["path"], "status": "done"}),
            encoding="utf-8")
    except OSError as exc:
        logger.warning("не удалось закэшировать сцену {}: {}", index, exc)


async def render_scenes(
    scenes: list[dict], *, video_fn: Callable, concurrency: int = 4,
    retries: int = 2, backoff_sec: float = 5.0,
    cache_dir: str | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[dict]:
    """Оживляет старт-кадры сцен, ограничивая число одновременных задач.

    Упавшая сцена повторяется `retries` раз с нарастающей паузой; исчерпав
    попытки, отдаётся как статичный кадр (`status="still"`) — клип
    собирается целым, оплаченные соседние сцены не пропадают.

    Готовые сцены кэшируются в `cache_dir`: повторный запуск после падения
    не платит за то, что уже сгенерировано. Заглушки не кэшируются — при
    повторе имеет смысл попробовать сгенерировать их заново.

    Args:
        scenes: элементы `{"index", "prompt", "frame_url"}`.
        video_fn: корутина генерации, сигнатура `(prompt, *, image_url)`.
        concurrency: предел одновременных задач.
        retries: число попыток на сцену.
        backoff_sec: базовая пауза между попытками, растёт линейно.
        cache_dir: папка кэша прогона; None отключает кэш.
        on_progress: вызывается как `(готово, всего)` по мере завершения.

    Returns:
        Список `{"index", "path", "status"}`, отсортированный по index.
        `status` — `"done"` (видео) или `"still"` (кадр-заглушка).
    """
    sem = asyncio.Semaphore(concurrency)
    total = len(scenes)
    done_count = 0
    lock = asyncio.Lock()

    async def one(sc: dict[str, Any]) -> dict:
        nonlocal done_count
        cached = _cache_get(cache_dir, sc["index"])
        if cached is not None:
            out = {"index": sc["index"], **cached}
        else:
            out = {"index": sc["index"], "path": sc["frame_url"],
                   "status": "still"}
            for attempt in range(1, retries + 1):
                # Слот семафора берётся на КАЖДУЮ попытку отдельно: иначе
                # сцена, висящая в таймауте, держит слот и на повторе —
                # четыре таких останавливают весь конвейер.
                async with sem:
                    try:
                        url = await video_fn(sc["prompt"],
                                             image_url=sc["frame_url"])
                        out = {"index": sc["index"], "path": url,
                               "status": "done"}
                        _cache_put(cache_dir, sc["index"], out)
                        break
                    except Exception as exc:
                        logger.warning("сцена {} попытка {}/{}: {}",
                                       sc["index"], attempt, retries, exc)
                if attempt < retries:
                    # Пауза вне семафора: KIE отбивает по перегрузке, и
                    # мгновенный повтор отобьётся так же.
                    await asyncio.sleep(backoff_sec * attempt)
        async with lock:
            done_count += 1
            if on_progress:
                on_progress(done_count, total)
        return out

    results = await asyncio.gather(*(one(s) for s in scenes))
    return sorted(results, key=lambda r: r["index"])
```

- [ ] **Step 4: Тесты проходят**

Run: `.venv/bin/pytest tests/test_clip_scenes.py -v`
Expected: 11 passed

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/content/factory/clip_pipeline.py tests/test_clip_scenes.py
git commit -m "feat(clip): генерация сцен — параллелизм, повторы, кэш прогона"
```

---

### Task 8: Жизненный цикл ClipJob

**Files:**
- Create: `backend/agents/content/factory/clip_job.py`
- Modify: `backend/main.py:25-35`
- Test: `tests/test_clip_job.py` (дополнить)

**Interfaces:**
- Consumes: `song_to_script`, `render_scenes`, `ClipJob`
- Produces: `create_clip_job(draft_id, *, contact, contact_kind, photo_path, session_factory=get_session) -> str`; `async run_clip_job(job_id, draft_id, *, debug_scenes=None, session_factory=get_session) -> None`; `sanate_stale_clip_jobs(stale_after_minutes=90, *, session_factory=get_session) -> int`

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_clip_job.py — дополнить
import asyncio
import uuid as _uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch


def _draft(fac):
    s = fac()
    d = SongDraft(event="юбилей", genre="pop",
                  lyrics="[verse]\nДед у реки\nЛодка на воде\n",
                  heroes=[], guests=[], track_path="/media/song/a.mp3",
                  title="Деду")
    s.add(d)
    s.commit()
    return str(d.id)


def test_clip_job_lifecycle_done(tmp_path):
    """Счастливый путь: клип собран, путь записан, файл фото стёрт с диска.

    Фото кладётся настоящим файлом и проверяется его отсутствие: подмена
    _drop_photo моком проверяла бы только запись в БД, а требование спеки
    «фото не хранится» осталось бы недоказанным.
    """
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    photo = tmp_path / "hero.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photo_path=str(photo), session_factory=fac)

    with patch.object(cj, "build_frames",
                      new=AsyncMock(return_value=[
                          {"index": 0, "prompt": "p", "frame_url": "http://x/0.png"}])), \
         patch.object(cj, "render_scenes",
                      new=AsyncMock(return_value=[
                          {"index": 0, "path": "http://v/0.mp4", "status": "done"}])), \
         patch.object(cj, "assemble_clip",
                      new=AsyncMock(return_value="/media/clip/final.mp4")), \
         patch.object(cj, "deliver_clip", new=AsyncMock(return_value=None)):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    job = fac().get(ClipJob, _uuid.UUID(jid))
    assert job.status == "done"
    assert job.clip_path == "/media/clip/final.mp4"
    assert job.photo_path is None, "ссылка на фото должна быть очищена"
    assert not photo.exists(), "сам файл фото должен быть удалён с диска"


def test_photo_deleted_even_when_job_fails(tmp_path):
    """Фото стирается и при провале — иначе чужое лицо остаётся на диске."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    photo = tmp_path / "hero2.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photo_path=str(photo), session_factory=fac)

    async def _boom(*a, **k):
        raise RuntimeError("kie down")

    with patch.object(cj, "build_frames", side_effect=_boom):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert not photo.exists(), "фото должно быть удалено и при падении"


def test_clip_job_failure_keeps_song():
    """Сборка упала → failed, но песня пользователя цела."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photo_path="/media/clip/photo.jpg",
                             session_factory=fac)

    async def _boom(*a, **k):
        raise RuntimeError("kie down")

    with patch.object(cj, "build_frames", side_effect=_boom):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    job = fac().get(ClipJob, _uuid.UUID(jid))
    assert job.status == "failed"
    assert job.error_msg
    draft = fac().get(SongDraft, _uuid.UUID(draft_id))
    assert draft.track_path == "/media/song/a.mp3"


def test_clip_sanation_closes_stale():
    """Не переживший рестарт job закрывается, свежий не трогается."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    s = fac()
    old = ClipJob(id=_uuid.uuid4(), status="running", stage="video",
                  last_seen_at=datetime.now(timezone.utc) - timedelta(hours=3))
    fresh = ClipJob(id=_uuid.uuid4(), status="running", stage="video",
                    last_seen_at=datetime.now(timezone.utc))
    s.add_all([old, fresh])
    s.commit()

    n = cj.sanate_stale_clip_jobs(stale_after_minutes=90, session_factory=Session_)
    assert n == 1
    s2 = fac()
    assert s2.get(ClipJob, old.id).status == "failed"
    assert s2.get(ClipJob, fresh.id).status == "running"
```

- [ ] **Step 2: Убедиться, что падает**

Run: `.venv/bin/pytest tests/test_clip_job.py -v`
Expected: FAIL — модуль `clip_job` не найден

- [ ] **Step 3: Реализация**

Прочитать `song_job.py` целиком и повторить его структуру. Ключевые правила: сессия не держится через сетевые вызовы; `_set_stage` открывает свою короткую сессию; внешний `except` пишет `failed` и не трогает `SongDraft`.

```python
# backend/agents/content/factory/clip_job.py
"""Жизненный цикл сборки клипа. Зеркалит song_job."""
from __future__ import annotations

import os
import uuid as _uuid
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import select, update

from backend.db.models import ClipJob, SongDraft
from backend.db.session import get_session

from .clip_pipeline import (assemble_clip, build_frames, deliver_clip,
                            render_scenes, song_to_script)


def _drop_photo(path: str | None) -> None:
    """Удаляет фото героя: дольше сборки оно не хранится."""
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        logger.warning("не удалось удалить фото {}", path)


def create_clip_job(draft_id: str, *, contact: str, contact_kind: str,
                    photo_path: str, session_factory=get_session) -> str:
    """Создаёт запись задачи в статусе running.

    Args:
        draft_id: идентификатор SongDraft.
        contact: куда доставить ссылку.
        contact_kind: telegram или email.
        photo_path: локальный путь к фото героя.
        session_factory: фабрика сессий (подменяется в тестах).

    Returns:
        Идентификатор созданного ClipJob строкой.
    """
    jid = _uuid.uuid4()
    with session_factory() as s:
        s.add(ClipJob(id=jid, status="running", stage="queued",
                      draft_id=_uuid.UUID(draft_id), contact=contact,
                      contact_kind=contact_kind, photo_path=photo_path,
                      consent_at=datetime.now(timezone.utc)))
        s.commit()
    return str(jid)


def _set_stage(session_factory, jid: _uuid.UUID, stage: str,
               *, done: int | None = None, total: int | None = None) -> None:
    """Обновляет стадию и heartbeat короткоживущей сессией."""
    values: dict = {"stage": stage,
                    "last_seen_at": datetime.now(timezone.utc)}
    if done is not None:
        values["scenes_done"] = done
    if total is not None:
        values["scenes_total"] = total
    with session_factory() as s:
        s.execute(update(ClipJob).where(ClipJob.id == jid).values(**values))
        s.commit()


async def run_clip_job(job_id: str, draft_id: str, *,
                       debug_scenes: int | None = None,
                       session_factory=get_session) -> None:
    """Собирает клип и доставляет ссылку.

    Args:
        job_id: идентификатор ClipJob.
        draft_id: идентификатор SongDraft.
        debug_scenes: ограничение числа сцен для отладки.
        session_factory: фабрика сессий.
    """
    jid = _uuid.UUID(job_id)
    did = _uuid.UUID(draft_id)
    photo_path = None
    try:
        with session_factory() as s:
            draft = s.get(SongDraft, did)
            job = s.get(ClipJob, jid)
            lyrics = draft.lyrics or ""
            title = draft.title or "Песня"
            event = draft.event
            track = draft.track_path
            photo_path = job.photo_path
            contact = job.contact
            contact_kind = job.contact_kind

        _set_stage(session_factory, jid, "storyboard")
        script = song_to_script(lyrics, title=title, event=event,
                                limit=debug_scenes)
        _set_stage(session_factory, jid, "frames",
                   total=len(script.beats), done=0)

        frames = await build_frames(script, photo_path=photo_path)

        _set_stage(session_factory, jid, "video")

        def _progress(done: int, total: int) -> None:
            _set_stage(session_factory, jid, "video", done=done, total=total)

        videos = await render_scenes(frames, on_progress=_progress)

        _set_stage(session_factory, jid, "assembly")
        path = await assemble_clip(videos, music_path=track, script=script)

        _drop_photo(photo_path)
        with session_factory() as s:
            s.execute(update(ClipJob).where(ClipJob.id == jid).values(
                status="done", stage="done", clip_path=path, photo_path=None,
                finished_at=datetime.now(timezone.utc)))
            s.commit()

        _set_stage(session_factory, jid, "delivery")
        await deliver_clip(job_id, contact=contact, kind=contact_kind)
    except Exception as exc:
        logger.exception("clip job {} упал", job_id)
        _drop_photo(photo_path)
        with session_factory() as s:
            s.execute(update(ClipJob).where(ClipJob.id == jid).values(
                status="failed", stage="failed", photo_path=None,
                error_msg=str(exc)[:512],
                finished_at=datetime.now(timezone.utc)))
            s.commit()


def sanate_stale_clip_jobs(stale_after_minutes: int = 90, *,
                           session_factory=get_session) -> int:
    """Закрывает задачи, не пережившие рестарт сервиса.

    Args:
        stale_after_minutes: порог молчания heartbeat.
        session_factory: фабрика сессий.

    Returns:
        Число закрытых задач.
    """
    threshold = datetime.now(timezone.utc) - timedelta(minutes=stale_after_minutes)
    with session_factory() as s:
        result = s.execute(
            update(ClipJob)
            .where(ClipJob.status == "running")
            .where(ClipJob.last_seen_at < threshold)
            .values(status="failed", stage="failed",
                    finished_at=datetime.now(timezone.utc),
                    error_msg="сервер перезапущен, задача не пережила рестарт"))
        s.commit()
        count = result.rowcount or 0
    if count:
        logger.warning("Clip sanation: {} зависших задач → failed", count)
    return count
```

- [ ] **Step 4: Подключить sanation**

В `backend/main.py:25-35` добавить в существующий блок:

```python
        sanate_stale_clip_jobs()
```

и импорт рядом с импортом `sanate_stale_song_jobs`.

- [ ] **Step 5: Тесты проходят**

Run: `.venv/bin/pytest tests/test_clip_job.py -v`
Expected: 5 passed

- [ ] **Step 6: Коммит**

```bash
git add backend/agents/content/factory/clip_job.py backend/main.py tests/test_clip_job.py
git commit -m "feat(clip): жизненный цикл ClipJob и sanation"
```

---

### Task 9: Кадры, сборка и доставка

**Files:**
- Modify: `backend/agents/content/factory/clip_pipeline.py`
- Test: `tests/test_clip_assembly.py`

**Interfaces:**
- Produces: `async build_frames(script, *, photo_path) -> list[dict]`; `async assemble_clip(videos, *, music_path, script) -> str`; `async deliver_clip(job_id, *, contact, kind) -> None`

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_clip_assembly.py
"""Сборка клипа и доставка ссылки. ffmpeg и сеть не вызываются."""
import asyncio
from unittest.mock import AsyncMock, patch

from backend.agents.content.factory import clip_pipeline as cp
from backend.agents.content.factory.clip_pipeline import song_to_script

SCRIPT = song_to_script("[verse]\nСтрока раз\nСтрока два\n",
                        title="Тест", event="юбилей")


def test_build_frames_passes_hero_photo():
    """Фото героя уходит в каждый кадр — иначе лицо потеряется."""
    seen = []

    async def fake_frame(client, prompt, niche, index, *, ref_path=None, **kw):
        seen.append(ref_path)
        return f"/media/clip/frame_{index}.png"

    with patch.object(cp, "_silent_start_frame", new=fake_frame), \
         patch.object(cp, "upload_file",
                      new=AsyncMock(side_effect=lambda p: f"http://x/{p[-5:]}")), \
         patch.object(cp, "KieClient", lambda: object()):
        frames = asyncio.run(cp.build_frames(SCRIPT, photo_path="/m/hero.jpg"))

    assert len(frames) == 2
    assert seen == ["/m/hero.jpg", "/m/hero.jpg"]
    assert frames[0]["frame_url"].startswith("http://")


def test_assemble_clip_runs_ffmpeg_and_returns_path():
    ran = []
    videos = [{"index": 0, "path": "http://v/0.mp4", "status": "done"},
              {"index": 1, "path": "http://v/1.mp4", "status": "done"}]

    with patch.object(cp, "_run_ffmpeg", new=lambda cmd: ran.append(cmd)), \
         patch.object(cp, "_download",
                      new=AsyncMock(side_effect=lambda u, d: d)):
        path = asyncio.run(cp.assemble_clip(videos, music_path="/m/song.mp3",
                                            script=SCRIPT))

    assert path.endswith(".mp4")
    assert ran, "ffmpeg должен быть вызван"


def test_assemble_refuses_when_nothing_survived():
    import pytest
    with pytest.raises(ValueError, match="ни одной сцены"):
        asyncio.run(cp.assemble_clip([], music_path="/m/song.mp3",
                                     script=SCRIPT))


def test_still_scene_converted_to_video():
    """Заглушка-PNG превращается в видеофрагмент, а не идёт в склейку как есть.

    Без этого ffmpeg получит картинку там, где ждёт видео, и клип
    развалится именно в тот момент, когда одна сцена не сгенерилась.
    """
    ran = []
    videos = [{"index": 0, "path": "http://v/0.mp4", "status": "done"},
              {"index": 1, "path": "/m/frame_1.png", "status": "still"}]

    with patch.object(cp, "_run_ffmpeg", new=lambda cmd: ran.append(cmd)), \
         patch.object(cp, "_download",
                      new=AsyncMock(side_effect=lambda u, d: d)):
        asyncio.run(cp.assemble_clip(videos, music_path="/m/song.mp3",
                                     script=SCRIPT))

    flat = [" ".join(c) for c in ran]
    assert any("zoompan" in c and "frame_1.png" in c for c in flat), \
        "статичная сцена должна пройти через zoompan"


def test_deliver_sends_signed_link():
    """Доставляется подписанная ссылка, не голый идентификатор."""
    sent = {}

    async def fake_tg(text, **kw):
        sent["text"] = text

    with patch.object(cp, "send_telegram", new=fake_tg), \
         patch.object(cp.clip_signing, "sign_clip_url",
                      new=lambda cid, **kw: f"/clip/{cid}/file?exp=1&sig=Z"):
        asyncio.run(cp.deliver_clip("job-1", contact="@m", kind="telegram"))

    assert "sig=Z" in sent["text"]
```

- [ ] **Step 2: Убедиться, что падает**

Run: `.venv/bin/pytest tests/test_clip_assembly.py -v`
Expected: FAIL — `build_frames` не найдена

- [ ] **Step 3: Реализация**

Дополнить `clip_pipeline.py`. Сборка переиспользует билдеры `assembler.py` (`build_norm_cmd`, `build_concat_cmd`, `build_music_overlay_cmd`, `build_ass`, `build_subtitles_cmd`, `build_outro_cmd`) — читать их сигнатуры перед написанием. Для аудио клипа берётся именно `build_music_overlay_cmd` (полная громкость, без ducking).

Ключевые требования к коду:
- `build_frames` вызывает `_silent_start_frame(..., ref_path=photo_path)` для каждого бита и загружает результат через `upload_file` — Grok принимает только публичные URL;
- **сцены со `status == "still"` содержат PNG, а не видео.** Перед склейкой каждая такая сцена превращается в видеофрагмент из статичного кадра с медленным наездом:

```python
def build_still_scene_cmd(png: str, dur: float, dest: str) -> list[str]:
    """Делает видеофрагмент из одного кадра с медленным наездом.

    Нужен там, где генерация сцены не удалась: клип должен остаться
    целым, а не получить дыру или битый фрагмент.

    Args:
        png: путь к старт-кадру.
        dur: длительность фрагмента, секунды.
        dest: путь результата.

    Returns:
        Команда ffmpeg списком аргументов.
    """
    zoom = f"zoompan=z='min(zoom+0.0006,1.10)':d={int(dur * 25)}:s=720x1280:fps=25"
    return ["ffmpeg", "-y", "-loop", "1", "-i", png, "-t", f"{dur}",
            "-vf", zoom, "-c:v", "libx264", "-pix_fmt", "yuv420p", dest]
```

- `assemble_clip` бросает `ValueError("ни одной сцены не собралось")` на пустом входе;
- субтитры строятся из `script.beats` (`line`) с равномерными таймингами по `CLIP_SCENE_SEC`;
- аутро добавляется последней немой сценой (как в `assembly_nodes.py:93-101`), не пост-проходом;
- `deliver_clip` формирует ссылку через `clip_signing.sign_clip_url` и шлёт её в Telegram или почтой в зависимости от `kind`.

Итоговый файл клипа: `MEDIA_DIR / "clip" / f"{job_id}.mp4"` — по идентификатору задачи, чтобы прогоны не затирали друг друга (в фабрике папка = ниша, там это известная проблема).

- [ ] **Step 4: Тесты проходят**

Run: `.venv/bin/pytest tests/test_clip_assembly.py -v`
Expected: 5 passed

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/content/factory/clip_pipeline.py tests/test_clip_assembly.py
git commit -m "feat(clip): кадры с лицом героя, сборка и доставка ссылки"
```

---

### Task 10: API — загрузка фото и запуск

**Files:**
- Create: `backend/api/clip.py`
- Modify: `backend/main.py` (подключение роутера)
- Test: `tests/test_clip_api.py`

**Interfaces:**
- Consumes: `validate_photo`, `create_clip_job`, `run_clip_job`
- Produces: `POST /clip/{draft_id}/start`, `GET /clip/{job_id}`, `GET /clip/{job_id}/events`, `GET /clip/{job_id}/file`

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_clip_api.py
"""Эндпоинты клипа: согласие, валидация фото, идемпотентность, доступ."""
import io
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import Base, ClipJob, SongDraft
from backend.main import app


@pytest.fixture()
def client(monkeypatch):
    from backend.db import session as sm
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_)
    return TestClient(app)


def _photo() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (10, 20, 30)).save(buf, format="JPEG")
    return buf.getvalue()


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
                    files={"photo": ("h.jpg", _photo(), "image/jpeg")},
                    data={"contact": "@m", "contact_kind": "telegram",
                          "consent": "false"})
    assert r.status_code == 400
    assert "согласие" in r.json()["detail"].lower()


def test_start_rejects_non_image(client):
    """Расширение .jpg не спасает: содержимое проверяется."""
    did = _draft_id()
    r = client.post(f"/clip/{did}/start",
                    files={"photo": ("h.jpg", b"MZ\x90\x00" * 100, "image/jpeg")},
                    data={"contact": "@m", "contact_kind": "telegram",
                          "consent": "true"})
    assert r.status_code == 400


def test_start_creates_job(client):
    did = _draft_id()
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        r = client.post(f"/clip/{did}/start",
                        files={"photo": ("h.jpg", _photo(), "image/jpeg")},
                        data={"contact": "@m", "contact_kind": "telegram",
                              "consent": "true"})
    assert r.status_code == 200
    assert "job_id" in r.json()


def test_start_is_idempotent(client):
    """Второй запуск не создаёт вторую генерацию — 450 кредитов не сгорают."""
    did = _draft_id()
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        a = client.post(f"/clip/{did}/start",
                        files={"photo": ("h.jpg", _photo(), "image/jpeg")},
                        data={"contact": "@m", "contact_kind": "telegram",
                              "consent": "true"}).json()
        b = client.post(f"/clip/{did}/start",
                        files={"photo": ("h.jpg", _photo(), "image/jpeg")},
                        data={"contact": "@m", "contact_kind": "telegram",
                              "consent": "true"}).json()
    assert a["job_id"] == b["job_id"]

    from backend.db import session as sm
    s = sm.SessionLocal()
    assert s.query(ClipJob).count() == 1


def test_file_requires_valid_signature(client):
    """Без подписи файл не отдаётся — перебор ID бесполезен."""
    r = client.get(f"/clip/{uuid.uuid4()}/file?exp=9999999999&sig=WRONG")
    assert r.status_code in (403, 404)


def test_unknown_draft_404(client):
    r = client.post(f"/clip/{uuid.uuid4()}/start",
                    files={"photo": ("h.jpg", _photo(), "image/jpeg")},
                    data={"contact": "@m", "contact_kind": "telegram",
                          "consent": "true"})
    assert r.status_code == 404
```

- [ ] **Step 2: Убедиться, что падает**

Run: `.venv/bin/pytest tests/test_clip_api.py -v`
Expected: FAIL — маршрут не найден (404 на всех)

- [ ] **Step 3: Реализация**

Прочитать `backend/api/studio.py:135-284` как образец: порядок проверок в POST, идемпотентность через `select(...).where(status.in_(("running","done")))`, SSE с обязательным `db.expire_all()`.

Требования к `backend/api/clip.py`:
- `POST /clip/{draft_id}/start` — `UploadFile` + форма `contact`, `contact_kind`, `consent`; порядок: невалидный UUID → 404, драфт не найден → 404, `consent != "true"` → 400 с текстом про согласие, `validate_photo` → 400 с причиной из `PhotoRejected`, идемпотентность → вернуть существующий `job_id`, иначе `create_clip_job` + `bg.add_task(run_clip_job, ...)`;
- фото сохраняется под именем `uuid4().hex` в `MEDIA_DIR/"clip"/"upload"`, оригинальное имя пользователя в путь не попадает;
- `GET /clip/{job_id}` — `status`, `stage`, `scenes_done`, `scenes_total`, а также подписанная ссылка при `status == "done"`;
- `GET /clip/{job_id}/events` — SSE по образцу `song_events`, обязательно `db.expire_all()` в начале каждой итерации, потолок итераций 3600 (клип дольше песни);
- `GET /clip/{job_id}/file` — проверка `verify_clip_sig(job_id, exp, sig)`, при неверной или просроченной подписи 403; `RuntimeError` (секрет не задан) не глушить — пусть станет 500, это поломка конфигурации, а не отказ в доступе. Файл отдаётся `FileResponse` только при `status == "done"`; путь берётся из `clip_path` в БД, а не собирается из `job_id`, пришедшего в URL.

Подключить роутер в `backend/main.py` рядом с `studio.router`.

- [ ] **Step 4: Тесты проходят**

Run: `.venv/bin/pytest tests/test_clip_api.py -v`
Expected: 6 passed

- [ ] **Step 5: Коммит**

```bash
git add backend/api/clip.py backend/main.py tests/test_clip_api.py
git commit -m "feat(clip): API запуска, статуса и защищённой выдачи клипа"
```

---

### Task 11: Ограничение запусков и инвайт-код

**Files:**
- Modify: `backend/api/clip.py`
- Test: `tests/test_clip_limits.py`

**Interfaces:**
- Consumes: `POST /clip/{draft_id}/start`
- Produces: проверка `CLIP_INVITE_CODE` и суточного лимита по адресу.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_clip_limits.py
"""Защита баланса: инвайт-код и суточный лимит запусков."""
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from unittest.mock import AsyncMock, patch

from backend.db.models import Base, SongDraft
from backend.main import app


@pytest.fixture()
def client(monkeypatch):
    from backend.db import session as sm
    monkeypatch.setenv("CLIP_INVITE_CODE", "letmein")
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_)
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


def _post(client, did, code="letmein"):
    return client.post(f"/clip/{did}/start",
                       files={"photo": ("h.jpg", _photo(), "image/jpeg")},
                       data={"contact": "@m", "contact_kind": "telegram",
                             "consent": "true", "invite": code})


def test_wrong_invite_rejected(client):
    """Публичная кнопка без кода сожгла бы баланс."""
    assert _post(client, _draft(), code="nope").status_code == 403


def test_daily_limit_enforced(client, monkeypatch):
    """Исчерпав суточный лимит генераций, сервис отвечает 429."""
    from backend.api import clip as clip_api
    monkeypatch.setattr(clip_api, "DAILY_LIMIT", 2)
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        assert _post(client, _draft()).status_code == 200
        assert _post(client, _draft()).status_code == 200
        assert _post(client, _draft()).status_code == 429


def test_limit_survives_restart(client, monkeypatch):
    """Счётчик живёт в БД: перезапуск процесса не обнуляет потолок трат."""
    from backend.api import clip as clip_api
    monkeypatch.setattr(clip_api, "DAILY_LIMIT", 1)
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        assert _post(client, _draft()).status_code == 200

    # Новый TestClient = новый процесс приложения; БД та же.
    fresh = TestClient(app)
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        assert _post(fresh, _draft()).status_code == 429
```

- [ ] **Step 2: Убедиться, что падает**

Run: `.venv/bin/pytest tests/test_clip_limits.py -v`
Expected: FAIL — код не проверяется, приходит 200

- [ ] **Step 3: Реализация**

В `backend/api/clip.py` добавить до создания задачи:

```python
DAILY_LIMIT = int(os.environ.get("CLIP_DAILY_LIMIT", "5"))


def _check_rate(db: Session) -> None:
    """Ограничивает число запусков клипа за сутки по всему сервису.

    Считает по БД, а не по словарю в памяти и не по IP: словарь умирает
    при рестарте, IP подделывается заголовком и склеивается за NAT. Один
    клип стоит ~450 кредитов реальных денег, поэтому счётчик обязан
    переживать перезапуск.

    Args:
        db: сессия БД.

    Raises:
        HTTPException: суточный лимит исчерпан (429).
    """
    since = datetime.now(timezone.utc) - timedelta(days=1)
    started = db.execute(
        select(func.count()).select_from(ClipJob)
        .where(ClipJob.started_at >= since)).scalar_one()
    if started >= DAILY_LIMIT:
        raise HTTPException(429, "лимит генераций на сегодня исчерпан")
```

Глобальный счётчик, а не по пользователю: пока фича закрыта инвайт-кодом, задача лимита — не справедливость, а потолок трат.

Проверка кода — сразу после разбора формы:

```python
    expected = os.environ.get("CLIP_INVITE_CODE", "")
    if expected and invite != expected:
        raise HTTPException(403, "нужен код доступа")
```

Порядок в хендлере: инвайт-код → лимит → UUID → драфт → согласие → фото → идемпотентность → запуск.

Добавить `CLIP_INVITE_CODE` и `CLIP_DAILY_LIMIT` в `.env.example` с комментарием.

- [ ] **Step 4: Тесты проходят**

Run: `.venv/bin/pytest tests/test_clip_limits.py -v`
Expected: 3 passed

- [ ] **Step 5: Коммит**

```bash
git add backend/api/clip.py .env.example tests/test_clip_limits.py
git commit -m "feat(clip): инвайт-код и суточный лимит запусков"
```

---

### Task 12: Приёмка — отладочный прогон на реальном API

Первая и единственная задача, которая тратит кредиты. Выполняется вручную, после зелёных тестов.

**Files:**
- Create: `scripts/probe_clip.py`

- [ ] **Step 1: Весь набор тестов зелёный**

Run: `.venv/bin/pytest tests/ -q`
Expected: без падений. Если что-то красное — чинить до перехода дальше.

- [ ] **Step 2: Убедиться, что тесты не ходили в платное API**

Run: `.venv/bin/pytest tests/ -q -k clip -p no:randomly 2>&1 | grep -ci "api.kie.ai" || echo "чисто"`
Expected: `чисто` — ни одного обращения к KIE в логах

- [ ] **Step 3: Скрипт отладочного прогона**

```python
# scripts/probe_clip.py
"""Отладочный прогон клипа на РЕАЛЬНОМ API: 2 сцены вместо всех.

Тратит ~50 кредитов вместо ~450. Запускать только по готовности,
с подтверждения владельца ключа.

Использование:
    .venv/bin/python scripts/probe_clip.py <draft_id> <путь_к_фото>
"""
from __future__ import annotations

import asyncio
import os
import sys

from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv()

from backend.agents.content.factory.clip_job import (  # noqa: E402
    create_clip_job, run_clip_job)


async def main() -> None:
    """Гоняет конвейер на двух сценах и печатает итог."""
    draft_id, photo = sys.argv[1], sys.argv[2]
    job_id = create_clip_job(draft_id, contact="@probe",
                             contact_kind="telegram", photo_path=photo)
    print(f"job: {job_id}")
    await run_clip_job(job_id, draft_id, debug_scenes=2)
    print("готово — проверь clip_path в БД и сам файл")


if __name__ == "__main__":
    asyncio.run(main())
```

- [ ] **Step 4: Прогон**

```bash
.venv/bin/python scripts/probe_clip.py <draft_id> ~/Desktop/hero.jpg
```

Проверить глазами: лицо героя узнаваемо в обоих кадрах; видео вертикальное 720×1280; звук песни на месте; субтитры совпадают со словами; аутро в конце.

- [ ] **Step 5: Проверить критерии готовности спеки**

Пройти по списку из раздела «Критерии готовности» спеки, пункты 1-13. Каждый — отдельная проверка. Расхождения записать в отчёт советнику, не замалчивать.

- [ ] **Step 6: Коммит и запись в доску**

```bash
git add scripts/probe_clip.py
git commit -m "chore(clip): скрипт отладочного прогона на 2 сценах"
```

Обновить свою строку в `docs/agent-board.md`: ветка, SHA, статус «готово к merge».

**Стоп-точка.** Полный прогон на всех сценах (~450 кредитов), merge, push и деплой — только с подтверждения Михаила.

---

## Итог

12 задач. Порядок: инфраструктура (1-4) → конвейер (5-9) → API (10-11) → приёмка (12).

Задачи 1-4 независимы и могут выполняться параллельно. Задачи 5-9 зависят от 4 (клиент Grok) и 1 (модель). Задачи 10-11 зависят от 8. Задача 12 — последняя, после всех.

Тесты: ~50 штук, ни один не обращается к платному API. Единственный платный шаг — задача 12, и та в отладочном режиме на двух сценах (~50 кредитов вместо ~450).

**Разбор граблей, заложенных в этот план сознательно** (вскрыты аудитом 2026-07-20, каждая закрыта тестом):
- слот параллелизма освобождается между попытками — иначе зависшие сцены останавливают конвейер;
- сцена-заглушка проходит через `zoompan` — PNG нельзя скармливать склейке как видео;
- таймаут проверяется подменой часов, а не `max_wait=0` — иначе тест не трогает цикл опроса;
- удаление фото проверяется на настоящем файле — мок `_drop_photo` доказывал только запись в БД;
- лимит трат считается в БД — счётчик в памяти обнулялся рестартом, а IP подделывается;
- отсутствие HMAC-секрета падает, а не маскируется под «неверную подпись».

**Что осталось за рамками плана** (сознательно, отдельными циклами): упаковка/лендинг, приём платежей, реклама. Клип первой версии отдаётся по инвайт-коду — публичная кнопка без оплаты сжигает баланс.
