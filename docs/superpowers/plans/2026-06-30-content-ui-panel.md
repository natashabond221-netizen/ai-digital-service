# UI-панель агента-контентщика (Этап 1) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Визуальная панель в Streamlit-админке для пошаговой генерации Instagram-контента (текст/картинка/видео) с выбором формата (9:16/16:9/1:1), без терминала.

**Architecture:** 3 слоя — Streamlit-вкладка `render_content()` → FastAPI-роутер `content.py` (3 эндпоинта) → готовые узлы агента-контентщика (зовём напрямую, граф не трогаем). Медиа отдаётся в браузер через StaticFiles. `aspect_ratio` становится параметром узлов с дефолтом 9:16 (обратная совместимость для CLI/графа).

**Tech Stack:** Python 3.11, FastAPI (APIRouter, Depends, Pydantic), SQLAlchemy 2.0 (sync Session), Streamlit, httpx, pytest + FastAPI TestClient.

## Global Constraints

- Тонкий UI, толстый API: Streamlit только рендерит, логика в FastAPI. Никакого SQL/LLM в UI-слое.
- Тесты СИНХРОННЫЕ (FastAPI TestClient синхронный; узлы async гоняет сам FastAPI). НЕ `@pytest.mark.asyncio` — в проекте нет pytest-asyncio.
- API-сессия БД: `db: Session = Depends(get_db)` (get_db из `backend/api/leads.py`), НЕ get_session.
- Узлы агента НЕ трогают БД — работают со state. Запись/UPDATE content_drafts делает эндпоинт через свой `db`.
- `aspect_ratio` узлов: дефолт `"9:16"` — граф `run()`/CLI/cron, которые НЕ передают формат, работают как прежде.
- Деградация KIE (картинка/видео) → HTTP 200 `{"ok": false}`, НЕ 500. Текст/черновик не теряются.
- Валидные форматы: `{"9:16", "16:9", "1:1"}`. Прочее → HTTP 422.
- Роутер по образцу `backend/api/chat.py`: `APIRouter(prefix=..., tags=[...])`, async def, Pydantic BaseModel, HTTPException, Google docstrings, типизация.
- Локально: backend на порту 8001, Streamlit ходит на `API_BASE=http://127.0.0.1:8001`.

---

## File Structure

| Файл | Ответственность |
|------|-----------------|
| `backend/agents/content/nodes.py` | EDIT: `aspect_ratio` параметр в generate_image_node/generate_video_node |
| `backend/api/content.py` | NEW: роутер /content — 3 эндпоинта |
| `backend/main.py` | EDIT: include_router(content_router) + StaticFiles mount /media |
| `frontend/streamlit_app.py` | EDIT: render_content() + 6-я вкладка |
| `tests/test_content_nodes.py` | EDIT: тесты aspect_ratio (дефолт + кастом) |
| `tests/test_content_api.py` | NEW: тесты 3 эндпоинтов под моками |

---

## Task 1: aspect_ratio как параметр узлов

**Files:**
- Modify: `backend/agents/content/nodes.py` (generate_image_node ~54, generate_video_node ~75)
- Test: `tests/test_content_nodes.py`

**Interfaces:**
- Consumes: существующие узлы (Task 7 прошлого плана).
- Produces:
  - `async def generate_image_node(state, *, client, aspect_ratio: str = "9:16") -> dict`
  - `async def generate_video_node(state, *, client, aspect_ratio: str = "9:16") -> dict`
  - input для KIE использует переданный `aspect_ratio` вместо захардкоженного "9:16".

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_content_nodes.py — добавить
def test_generate_image_default_aspect_ratio_is_9_16():
    client = AsyncMock()
    client.create_and_wait.return_value = ("https://cdn/x.png", "tid")
    import asyncio
    from unittest.mock import patch
    with patch.object(nodes, "_download", AsyncMock()):
        asyncio.run(nodes.generate_image_node(_base_state(), client=client))
    # без aspect_ratio → дефолт 9:16 в input
    called_input = client.create_and_wait.call_args.kwargs["input"]
    assert called_input["aspect_ratio"] == "9:16"


def test_generate_image_custom_aspect_ratio():
    client = AsyncMock()
    client.create_and_wait.return_value = ("https://cdn/x.png", "tid")
    import asyncio
    from unittest.mock import patch
    with patch.object(nodes, "_download", AsyncMock()):
        asyncio.run(nodes.generate_image_node(
            _base_state(), client=client, aspect_ratio="16:9"))
    called_input = client.create_and_wait.call_args.kwargs["input"]
    assert called_input["aspect_ratio"] == "16:9"


def test_generate_video_custom_aspect_ratio():
    client = AsyncMock()
    client.create_and_wait.return_value = ("https://cdn/x.mp4", "tid")
    import asyncio
    from unittest.mock import patch
    with patch.object(nodes, "_download", AsyncMock()):
        asyncio.run(nodes.generate_video_node(
            _base_state(), client=client, aspect_ratio="1:1"))
    called_input = client.create_and_wait.call_args.kwargs["input"]
    assert called_input["aspect_ratio"] == "1:1"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m pytest tests/test_content_nodes.py -k aspect_ratio -v`
Expected: FAIL — `generate_image_node() got an unexpected keyword argument 'aspect_ratio'`

- [ ] **Step 3: Modify the nodes**

В `backend/agents/content/nodes.py` изменить сигнатуры и input. Было:
```python
async def generate_image_node(state: ContentState, *, client) -> dict:
    """Генерит обложку через KIE. Graceful: сбой → image_path=None."""
    errors = list(state["errors"])
    task_ids = dict(state["kie_task_ids"])
    try:
        url, task_id = await client.create_and_wait(
            model=config.KIE_IMAGE_MODEL,
            input={"prompt": _visual_prompt(state), "aspect_ratio": "9:16",
                   "output_format": "png"},
```
Стало:
```python
async def generate_image_node(
    state: ContentState, *, client, aspect_ratio: str = "9:16",
) -> dict:
    """Генерит обложку через KIE. Graceful: сбой → image_path=None.

    Args:
        state: состояние контентщика.
        client: KieClient.
        aspect_ratio: формат картинки (9:16 | 16:9 | 1:1). Дефолт 9:16 —
            обратная совместимость с графом/CLI.
    """
    errors = list(state["errors"])
    task_ids = dict(state["kie_task_ids"])
    try:
        url, task_id = await client.create_and_wait(
            model=config.KIE_IMAGE_MODEL,
            input={"prompt": _visual_prompt(state), "aspect_ratio": aspect_ratio,
                   "output_format": "png"},
```

Аналогично для `generate_video_node` (было `"aspect_ratio": "9:16", "resolution": "720p"`):
```python
async def generate_video_node(
    state: ContentState, *, client, aspect_ratio: str = "9:16",
) -> dict:
    """Генерит Reels через KIE. Graceful: сбой → video_status=failed.

    Args:
        state: состояние контентщика.
        client: KieClient.
        aspect_ratio: формат видео (9:16 | 16:9 | 1:1). Дефолт 9:16.
    """
    errors = list(state["errors"])
    task_ids = dict(state["kie_task_ids"])
    try:
        url, task_id = await client.create_and_wait(
            model=config.KIE_VIDEO_MODEL,
            input={"prompt": _visual_prompt(state), "aspect_ratio": aspect_ratio,
                   "resolution": "720p", "duration": 10},
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_content_nodes.py -v`
Expected: PASS (все старые + 3 новых; старые graceful-тесты не сломаны, т.к. дефолт сохраняет 9:16)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/nodes.py tests/test_content_nodes.py
git commit -m "feat(content): aspect_ratio параметр узлов (дефолт 9:16)"
```

---

## Task 2: StaticFiles mount для media/

**Files:**
- Modify: `backend/main.py` (после app = FastAPI, рядом с include_router)
- Test: `tests/test_content_api.py` (создаётся здесь, общий conftest для роутера в Task 3 — но mount проверяем уже сейчас отдельным тестом)

**Interfaces:**
- Consumes: `config.MEDIA_DIR` из `backend.agents.content.config`.
- Produces: статика `/media/<file>` отдаёт файлы из `MEDIA_DIR`. URL картинки = `/media/content_drafts/<name>`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_content_api.py — создать файл
from fastapi.testclient import TestClient
from backend.main import app


def test_media_mount_registered():
    # StaticFiles mount /media зарегистрирован в приложении
    mounts = [r.path for r in app.routes if getattr(r, "path", "") == "/media"]
    assert "/media" in mounts
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_content_api.py::test_media_mount_registered -v`
Expected: FAIL — `/media` не зарегистрирован.

- [ ] **Step 3: Add StaticFiles mount**

В `backend/main.py` добавить импорт и mount. После строки `app = FastAPI(title="AI Digital Service API")` (или рядом с include_router в конце):
```python
from fastapi.staticfiles import StaticFiles  # к существующим импортам fastapi
from backend.agents.content.config import MEDIA_DIR

# MEDIA_DIR — абсолютный путь; создаём папку чтобы mount не упал на пустом проекте
MEDIA_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=str(MEDIA_DIR.parent)), name="media")
```
Примечание: монтируем `MEDIA_DIR.parent` (`media/`), чтобы URL `/media/content_drafts/<file>`
соответствовал структуре `media/content_drafts/<file>`. MEDIA_DIR = `.../media/content_drafts`,
значит `.parent` = `.../media`, а mount-точка `/media` → URL `/media/content_drafts/...`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_content_api.py::test_media_mount_registered -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/main.py tests/test_content_api.py
git commit -m "feat(content): StaticFiles mount /media для показа медиа в браузере"
```

---

## Task 3: Роутер content.py — эндпоинт текста

**Files:**
- Create: `backend/api/content.py`
- Modify: `backend/main.py` (include_router)
- Test: `tests/test_content_api.py`

**Interfaces:**
- Consumes: `generate_text_node` (агент), `next_pair` (rotation), `default_router` + `_load_kie_client` (graph), `ContentDraft` (models), `get_db` (leads), `config.RUBRICS/NICHES`.
- Produces:
  - `router = APIRouter(prefix="/content", tags=["content"])`
  - `POST /content/draft/text` body `{rubric?, niche?}` → `{draft_id, rubric, niche, post_text, image_path, video_path, video_status}`.

- [ ] **Step 1: Write the failing tests**

ВАЖНО: паттерн фикстуры — как `tests/test_hunter_api.py` (НЕ `dependency_overrides`).
Фикстура `client` строит SQLite in-memory, монтирует через `monkeypatch.setattr(session_module,
"SessionLocal", ...)`, и возвращает КОРТЕЖ `(TestClient, Session_)`. Тесты распаковывают
`c, Session_ = client`. conftest.py НЕ даёт фикстур БД — каждый файл строит свой engine.

⚠️ JSONB/INET на SQLite: `content_drafts` имеет JSONB-колонки (errors, kie_task_ids).
`tests/conftest.py` УЖЕ содержит `@compiles`-шимы (JSONB→JSON, INET→VARCHAR, strip `::cast`),
которые pytest применяет автоматически при сборе тестов — поэтому `Base.metadata.create_all(engine)`
в фикстуре работает. ВАЖНО: эти шимы активны только под pytest (через импорт conftest). Если
гоняешь код вне pytest для отладки — `create_all` упадёт на JSONB; это НЕ баг плана, гоняй
через `python -m pytest`. `ContentDraft.id` = UUID → на SQLite хранится как строка, `db.get(ContentDraft, uuid.UUID(...))` работает.

```python
# tests/test_content_api.py — создать файл
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from backend.db.models import ContentDraft
from backend.db.session import Base
from backend.main import app


@pytest.fixture()
def client(monkeypatch):
    from backend.db import session as session_module

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    Session_ = session_module.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    return TestClient(app), Session_


def test_create_text_creates_draft(client):
    c, Session_ = client
    with patch("backend.api.content.generate_text_node",
               new=AsyncMock(return_value={"post_text": "Готовый текст"})):
        r = c.post("/content/draft/text",
                   json={"rubric": "niche_pain", "niche": "seller"})
    assert r.status_code == 200
    data = r.json()
    assert data["post_text"] == "Готовый текст"
    assert data["rubric"] == "niche_pain"
    assert data["niche"] == "seller"
    assert data["draft_id"]
    # строка реально в БД
    with Session_() as db:
        row = db.get(ContentDraft, uuid.UUID(data["draft_id"]))
        assert row is not None
        assert row.post_text == "Готовый текст"
        assert row.status == "review"


def test_create_text_auto_rotation_when_empty(client):
    c, _ = client
    with patch("backend.api.content.generate_text_node",
               new=AsyncMock(return_value={"post_text": "T"})):
        r = c.post("/content/draft/text", json={})
    assert r.status_code == 200
    assert r.json()["rubric"] in ("agent_in_action", "before_after", "how_it_works",
                                  "meta_case", "niche_pain")


def test_create_text_llm_down_returns_503(client):
    c, _ = client
    from backend.core.llm_router import LLMChainExhaustedError
    with patch("backend.api.content.generate_text_node",
               new=AsyncMock(side_effect=LLMChainExhaustedError(
                   task_type="content", last_error="down"))):
        r = c.post("/content/draft/text", json={"rubric": "niche_pain", "niche": "seller"})
    assert r.status_code == 503
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_content_api.py -k create_text -v`
Expected: FAIL — `404` (роут не существует) или ImportError на `backend.api.content`.

- [ ] **Step 3: Create router with text endpoint**

```python
# backend/api/content.py
"""API панели контентщика: пошаговая генерация текста/картинки/видео.

Тонкая обёртка над узлами агента (backend.agents.content.nodes). Узлы БД не
трогают — запись/UPDATE content_drafts делает эндпоинт через свой db.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.agents.content.config import NICHES, RUBRICS
from backend.agents.content.nodes import (
    generate_image_node, generate_text_node, generate_video_node,
)
from backend.agents.content.rotation import next_pair
from backend.agents.content.graph import _load_kie_client
from backend.core.llm_router import LLMChainExhaustedError, router as default_router
from backend.api.leads import get_db
from backend.db.models import ContentDraft

router = APIRouter(prefix="/content", tags=["content"])

_VALID_RATIOS = {"9:16", "16:9", "1:1"}


class TextIn(BaseModel):
    rubric: str | None = None
    niche: str | None = None


class TextOut(BaseModel):
    draft_id: str
    rubric: str
    niche: str
    post_text: str
    image_path: str | None
    video_path: str | None
    video_status: str


def _empty_state(rubric: str, niche: str) -> dict:
    """Собирает ContentState с нужными rubric/niche, остальное — пусто."""
    return {
        "trigger": "manual", "forced_rubric": rubric, "forced_niche": niche,
        "rubric": rubric, "niche": niche, "post_text": "", "image_path": None,
        "video_path": None, "video_status": "skipped", "draft_id": None,
        "errors": [], "kie_task_ids": {},
    }


@router.post("/draft/text", response_model=TextOut)
async def create_text(body: TextIn, db: Session = Depends(get_db)) -> TextOut:
    """Создаёт черновик с текстом поста (старт пошаговой генерации).

    Args:
        body: rubric/niche (опционально; пусто → авто-ротация по COUNT).
        db: сессия БД.

    Returns:
        TextOut с draft_id и текстом.

    Raises:
        HTTPException 503: LLM недоступен.
    """
    rubric, niche = body.rubric, body.niche
    if not rubric or not niche:
        step = db.execute(select(func.count()).select_from(ContentDraft)).scalar() or 0
        rubric, niche = next_pair(step)
    state = _empty_state(rubric, niche)
    try:
        result = await generate_text_node(state, router=default_router)
    except LLMChainExhaustedError as e:
        logger.warning("content text LLM down: {}", e)
        raise HTTPException(status_code=503, detail="LLM недоступен, попробуйте позже")
    draft = ContentDraft(
        id=uuid.uuid4(), rubric=rubric, niche=niche,
        post_text=result["post_text"], video_status="skipped", status="review",
    )
    db.add(draft)
    db.commit()
    return TextOut(
        draft_id=str(draft.id), rubric=rubric, niche=niche,
        post_text=result["post_text"], image_path=None, video_path=None,
        video_status="skipped",
    )
```

И зарегистрировать в `backend/main.py`:
```python
from backend.api.content import router as content_router
# ... рядом с другими include_router:
app.include_router(content_router)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_content_api.py -k create_text -v`
Expected: PASS (3 теста)

Примечание: если фикстура `db_session`/`db_factory` в проекте называется иначе — посмотреть
`tests/test_hunter_api.py` (использует `app.dependency_overrides[get_db]`) и переиспользовать
тот же conftest-паттерн.

- [ ] **Step 5: Commit**

```bash
git add backend/api/content.py backend/main.py tests/test_content_api.py
git commit -m "feat(content): API POST /content/draft/text (старт черновика)"
```

---

## Task 4: Эндпоинты картинки и видео

**Files:**
- Modify: `backend/api/content.py`
- Test: `tests/test_content_api.py`

**Interfaces:**
- Consumes: `generate_image_node`/`generate_video_node` (с aspect_ratio из Task 1), `ContentDraft`.
- Produces:
  - `POST /content/draft/{draft_id}/image` body `{aspect_ratio}` → `{draft_id, image_path, image_url, ok, error?}`.
  - `POST /content/draft/{draft_id}/video` body `{aspect_ratio}` → `{draft_id, video_path, video_url, video_status, ok, error?}`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_content_api.py — добавить
def _make_draft(Session_) -> str:
    import uuid as _u
    did = _u.uuid4()
    with Session_() as db:
        db.add(ContentDraft(id=did, rubric="niche_pain", niche="seller",
                            post_text="t", video_status="skipped", status="review"))
        db.commit()
    return str(did)


def test_image_happy(client):
    c, Session_ = client
    did = _make_draft(Session_)
    async def _fake_image(state, *, client, aspect_ratio="9:16"):
        return {"image_path": "/abs/media/content_drafts/x_cover.png", "kie_task_ids": {}}
    with patch("backend.api.content.generate_image_node", new=_fake_image), \
         patch("backend.api.content._load_kie_client"):
        r = c.post(f"/content/draft/{did}/image", json={"aspect_ratio": "16:9"})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["image_path"].endswith("x_cover.png")
    assert data["image_url"].startswith("/media/")


def test_image_invalid_ratio_422(client):
    c, Session_ = client
    did = _make_draft(Session_)
    r = c.post(f"/content/draft/{did}/image", json={"aspect_ratio": "4:5"})
    assert r.status_code == 422


def test_image_degraded_returns_200_ok_false(client):
    c, Session_ = client
    did = _make_draft(Session_)
    async def _fail_image(state, *, client, aspect_ratio="9:16"):
        return {"image_path": None, "errors": ["image: kie down"], "kie_task_ids": {}}
    with patch("backend.api.content.generate_image_node", new=_fail_image), \
         patch("backend.api.content._load_kie_client"):
        r = c.post(f"/content/draft/{did}/image", json={"aspect_ratio": "9:16"})
    assert r.status_code == 200
    assert r.json()["ok"] is False
    assert r.json()["image_path"] is None


def test_image_unknown_draft_404(client):
    c, _ = client
    import uuid as _u
    r = c.post(f"/content/draft/{_u.uuid4()}/image", json={"aspect_ratio": "9:16"})
    assert r.status_code == 404


def test_video_happy(client):
    c, Session_ = client
    did = _make_draft(Session_)
    async def _fake_video(state, *, client, aspect_ratio="9:16"):
        return {"video_path": "/abs/media/content_drafts/x_reel.mp4",
                "video_status": "ok", "kie_task_ids": {}}
    with patch("backend.api.content.generate_video_node", new=_fake_video), \
         patch("backend.api.content._load_kie_client"):
        r = c.post(f"/content/draft/{did}/video", json={"aspect_ratio": "9:16"})
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["video_status"] == "ok"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_content_api.py -k "image or video" -v`
Expected: FAIL — 404 (роуты не существуют).

- [ ] **Step 3: Add image/video endpoints**

В `backend/api/content.py` добавить. Хелпер пути→URL и общую логику чтения черновика:
```python
from pathlib import Path
from backend.agents.content.config import MEDIA_DIR


class MediaIn(BaseModel):
    aspect_ratio: str = "9:16"


def _path_to_url(path: str | None) -> str | None:
    """Локальный путь медиа → URL /media/... для браузера."""
    if not path:
        return None
    name = Path(path).name
    return f"/media/content_drafts/{name}"


def _load_draft_state(db: Session, draft_id: str) -> tuple[ContentDraft, dict]:
    """Читает черновик (404 если нет), собирает ContentState из строки."""
    try:
        did = uuid.UUID(draft_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Черновик не найден")
    draft = db.get(ContentDraft, did)
    if draft is None:
        raise HTTPException(status_code=404, detail="Черновик не найден")
    state = {
        "trigger": "manual", "forced_rubric": draft.rubric, "forced_niche": draft.niche,
        "rubric": draft.rubric, "niche": draft.niche, "post_text": draft.post_text,
        "image_path": draft.image_path, "video_path": draft.video_path,
        "video_status": draft.video_status, "draft_id": str(draft.id),
        "errors": [], "kie_task_ids": dict(draft.kie_task_ids or {}),
    }
    return draft, state


@router.post("/draft/{draft_id}/image")
async def create_image(draft_id: str, body: MediaIn, db: Session = Depends(get_db)) -> dict:
    """Генерит обложку к черновику. Деградация → ok=false, HTTP 200.

    Args:
        draft_id: id черновика.
        body: aspect_ratio (9:16 | 16:9 | 1:1).
        db: сессия БД.

    Raises:
        HTTPException 404: черновик не найден.
        HTTPException 422: невалидный aspect_ratio.
    """
    if body.aspect_ratio not in _VALID_RATIOS:
        raise HTTPException(status_code=422, detail="Недопустимый формат")
    draft, state = _load_draft_state(db, draft_id)
    result = await generate_image_node(
        state, client=_load_kie_client(), aspect_ratio=body.aspect_ratio)
    image_path = result.get("image_path")
    if image_path:
        draft.image_path = image_path
        draft.kie_task_ids = result.get("kie_task_ids") or draft.kie_task_ids
        db.commit()
        return {"draft_id": draft_id, "image_path": image_path,
                "image_url": _path_to_url(image_path), "ok": True}
    err = "; ".join(result.get("errors", [])) or "generation failed"
    return {"draft_id": draft_id, "image_path": None, "image_url": None,
            "ok": False, "error": err}


@router.post("/draft/{draft_id}/video")
async def create_video(draft_id: str, body: MediaIn, db: Session = Depends(get_db)) -> dict:
    """Генерит Reels к черновику. Деградация → ok=false, HTTP 200.

    Args:
        draft_id: id черновика.
        body: aspect_ratio (9:16 | 16:9 | 1:1).
        db: сессия БД.

    Raises:
        HTTPException 404: черновик не найден.
        HTTPException 422: невалидный aspect_ratio.
    """
    if body.aspect_ratio not in _VALID_RATIOS:
        raise HTTPException(status_code=422, detail="Недопустимый формат")
    draft, state = _load_draft_state(db, draft_id)
    result = await generate_video_node(
        state, client=_load_kie_client(), aspect_ratio=body.aspect_ratio)
    video_path = result.get("video_path")
    video_status = result.get("video_status", "failed")
    if video_path:
        draft.video_path = video_path
        draft.video_status = video_status
        draft.kie_task_ids = result.get("kie_task_ids") or draft.kie_task_ids
        db.commit()
        return {"draft_id": draft_id, "video_path": video_path,
                "video_url": _path_to_url(video_path), "video_status": video_status,
                "ok": True}
    draft.video_status = "failed"
    db.commit()
    err = "; ".join(result.get("errors", [])) or "generation failed"
    return {"draft_id": draft_id, "video_path": None, "video_url": None,
            "video_status": "failed", "ok": False, "error": err}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_content_api.py -v`
Expected: PASS (все: текст + image + video)

- [ ] **Step 5: Commit**

```bash
git add backend/api/content.py tests/test_content_api.py
git commit -m "feat(content): API эндпоинты картинки и видео (формат + деградация)"
```

---

## Task 5: Streamlit-вкладка render_content

**Files:**
- Modify: `frontend/streamlit_app.py` (новая функция render_content + 6-я вкладка ~1329)
- Test: нет (тонкий UI; ручная приёмка)

**Interfaces:**
- Consumes: `_api_post` (хелпер), API `/content/draft/text|image|video`, `RUBRICS`/`NICHES` из config.
- Produces: вкладка «🎨 Контент».

- [ ] **Step 1: Add render_content function**

В `frontend/streamlit_app.py` добавить функцию (перед блоком st.tabs). Импорт списков —
вверху файла рядом с прочими импортами:
```python
from backend.agents.content.config import NICHES, RUBRICS
```

```python
def render_content() -> None:
    """Вкладка пошаговой генерации Instagram-контента."""
    st.subheader("🎨 Контент")

    col1, col2 = st.columns(2)
    with col1:
        rubric = st.selectbox("Рубрика", RUBRICS, key="content_rubric")
    with col2:
        niche = st.selectbox("Ниша", NICHES, key="content_niche")

    if st.button("✍️ Создать текст", use_container_width=True):
        with st.spinner("Генерирую текст..."):
            try:
                data = _api_post("/content/draft/text",
                                 {"rubric": rubric, "niche": niche}, timeout=90.0)
                st.session_state["content_draft_id"] = data["draft_id"]
                st.session_state["content_text"] = data["post_text"]
                st.session_state["content_image_url"] = None
                st.session_state["content_video_url"] = None
            except httpx.HTTPError as e:
                st.error(f"Не удалось создать текст: {e}")

    draft_id = st.session_state.get("content_draft_id")
    if not draft_id:
        return

    st.markdown(f"**Черновик #{draft_id[:8]}** · {rubric} · {niche}")
    st.text_area("Текст поста", st.session_state.get("content_text", ""),
                 height=200, disabled=True, key="content_text_view")

    aspect = st.radio("Формат", ["9:16", "16:9", "1:1"], horizontal=True,
                      key="content_aspect",
                      help="9:16 Reels/сторис · 16:9 сайт · 1:1 лента")

    bcol1, bcol2 = st.columns(2)
    with bcol1:
        if st.button("🖼 Создать картинку", use_container_width=True):
            with st.spinner("Генерирую картинку..."):
                _gen_media("image", draft_id, aspect)
    with bcol2:
        if st.button("🎬 Создать видео", use_container_width=True):
            with st.spinner("Генерирую видео, до 3 минут..."):
                _gen_media("video", draft_id, aspect)

    img_url = st.session_state.get("content_image_url")
    vid_url = st.session_state.get("content_video_url")
    mcol1, mcol2 = st.columns(2)
    with mcol1:
        if img_url:
            st.image(f"{API_BASE}{img_url}", caption="Обложка")
    with mcol2:
        if vid_url:
            st.video(f"{API_BASE}{vid_url}")

    if st.button("🔄 Новый черновик"):
        for k in ("content_draft_id", "content_text", "content_image_url",
                  "content_video_url"):
            st.session_state.pop(k, None)
        st.rerun()


def _gen_media(kind: str, draft_id: str, aspect: str) -> None:
    """Зовёт API картинки/видео, кладёт URL в session_state или показывает ошибку."""
    timeout = 210.0 if kind == "video" else 90.0
    try:
        data = _api_post(f"/content/draft/{draft_id}/{kind}",
                         {"aspect_ratio": aspect}, timeout=timeout)
    except httpx.HTTPError as e:
        st.error(f"Ошибка запроса: {e}")
        return
    if data.get("ok"):
        st.session_state[f"content_{kind}_url"] = data.get(f"{kind}_url")
    else:
        st.warning(f"{'Картинку' if kind == 'image' else 'Видео'} не удалось "
                   f"создать: {data.get('error', '')}. Попробуйте ещё раз.")
```

- [ ] **Step 2: Add tab to layout**

Изменить блок `st.tabs` (был 5 вкладок):
```python
tab_inbox, tab_review, tab_weights, tab_hunter, tab_inbound, tab_content = st.tabs(
    ["📋 Inbox", "🔔 Требует внимания", "⚖️ Веса", "🔎 Hunter",
     "📨 Входящие холодные", "🎨 Контент"]
)
```
И добавить в конец блока with-веток:
```python
with tab_content:
    render_content()
```

- [ ] **Step 3: Smoke-check syntax**

Run: `python -c "import ast; ast.parse(open('frontend/streamlit_app.py').read()); print('syntax OK')"`
Expected: `syntax OK`

- [ ] **Step 4: Commit**

```bash
git add frontend/streamlit_app.py
git commit -m "feat(content): Streamlit-вкладка Контент (3 кнопки + формат)"
```

---

## Task 6: Ручная приёмка + прогон всего

**Files:** нет (верификация)

- [ ] **Step 1: Прогнать весь модуль контентщика + API**

Run: `python -m pytest tests/test_kie_client.py tests/test_content_rotation.py tests/test_content_nodes.py tests/test_content_graph.py tests/test_content_api.py -v`
Expected: ВСЕ PASS (старые 23 + новые: 3 aspect_ratio в nodes + API-тесты).

- [ ] **Step 2: Проверить, что граф/CLI не сломаны (обратная совместимость)**

Run: `python -m pytest tests/test_content_graph.py -v`
Expected: PASS — happy/degraded сквозные зелёные (граф зовёт узлы без aspect_ratio → 9:16).

- [ ] **Step 3: Ручная приёмка (Михаил, опционально на этом шаге)**

Запустить backend (порт 8001) и Streamlit, открыть вкладку «🎨 Контент»:
- выбрать рубрику+нишу → «Создать текст» → текст на экране
- выбрать формат 16:9 → «Создать картинку» → картинка на экране
- «Создать видео» → видео на экране
Критерий: всё видно в браузере, без терминала.

- [ ] **Step 4: Commit (если были мелкие правки приёмки)**

```bash
git add -A
git commit -m "test(content): верификация UI-панели (Этап 1)" || echo "нечего коммитить"
```

---

## Self-Review notes (выполнено при написании плана)

- **Spec coverage:** §3 архитектура → Tasks 1-5; §4 контракты (текст/image/video + формат) → Tasks 3-4; §5 UI → Task 5; §6 тесты → распределены; StaticFiles (§4 решение 1) → Task 2; aspect_ratio (§3 доработка узлов) → Task 1; обратная совместимость (дефолт 9:16) → Task 1 + Task 6 step 2.
- **Type consistency:** `generate_image_node(..., aspect_ratio="9:16")` определён Task 1, вызывается Task 4 с тем же kwarg. `_load_kie_client`/`generate_text_node`/`next_pair` — реальные имена из кода. `_path_to_url`/`_load_draft_state`/`_empty_state` — внутренние, согласованы внутри content.py.
- **Деградация:** image/video → HTTP 200 ok=false (Task 4), UI показывает warning (Task 5) — согласовано со спекой.
- **conftest:** тесты API опираются на фикстуру db_session + dependency_overrides[get_db]; план явно отсылает к tests/test_hunter_api.py за реальным именем фикстуры (страховка от расхождения).
