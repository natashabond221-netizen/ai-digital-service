# Агент-Контентщик + KieClient — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Модуль платформы, автономно генерирующий черновики Instagram-контента (текст + обложка + Reels) через KIE API и складывающий их на ручное ревью.

**Architecture:** Тонкий httpx-клиент `KieClient` в `services/` (один метод `create_and_wait` для видео и картинок через KIE jobs-API + polling). Агент `content/` на LangGraph — 5 линейных узлов с деградацией по слоям важности (текст фатально, медиа graceful). Черновики в таблице `content_drafts`, медиа скачивается локально. Human-in-the-loop: публикация руками.

**Tech Stack:** Python 3.11+, LangGraph (StateGraph), httpx (async), SQLAlchemy 2.0 (sync Session), Alembic, pytest + pytest-asyncio.

## Global Constraints

- Ключи только в `.env` — `KIE_API_KEY` уже сохранён. Никаких ключей в коде.
- Типизированный код (Type Hinting) + Google-style docstrings (правило CLAUDE.md).
- Всё сетевое — в `try/except`; система не падает при недоступности стороннего API.
- БД-сессии **синхронные**: `from backend.db.session import get_session`, `with get_session() as s:`.
- LLM зовётся через `from backend.core.llm_router import router as llm_router`; метод `await llm_router.acomplete(prompt=..., system_prompt=..., task_type=..., raise_on_exhausted=True)`; падение — `LLMChainExhaustedError`.
- Паттерн графа — как `backend/agents/consultant/graph.py`: `StateGraph(State)`, узлы с зависимостями через `functools.partial`, публичная `run(...)` с инъекцией `client=None`/`router=None` для тестов.
- `httpx.AsyncClient` — **per-call** через `async with` (урок DaData 80be731), не атрибут-синглтон.
- `time.monotonic()` для таймаутов, не `time.time()`.
- `MEDIA_DIR` — абсолютный путь от корня проекта.
- Локальный backend: порт 8001; Alembic из корня проекта (`alembic upgrade head`).

---

## File Structure

| Файл | Ответственность |
|------|-----------------|
| `backend/services/kie_client.py` | KieClient: создание задачи + polling + скачивание не входит (клиент отдаёт URL) |
| `backend/agents/content/config.py` | Константы: модели, таймауты, MEDIA_DIR, списки рубрик/ниш |
| `backend/agents/content/state.py` | `ContentState` (TypedDict) |
| `backend/agents/content/rotation.py` | `next_pair()` — выбор пары по `COUNT(*)` |
| `backend/agents/content/prompts.py` | `build_post_prompt(rubric, niche)` — текст поста |
| `backend/agents/content/nodes.py` | 5 узлов графа |
| `backend/agents/content/graph.py` | сборка StateGraph + публичная `run(...)` |
| `backend/agents/content/__init__.py` | пустой маркер пакета |
| `backend/db/models.py` | +класс `ContentDraft` |
| `alembic/versions/20260629_1200_content_drafts.py` | миграция таблицы |
| `tests/test_kie_client.py` | юнит-тесты клиента (мок httpx) |
| `tests/test_content_rotation.py` | тесты ротации |
| `tests/test_content_nodes.py` | тесты узлов (мок KieClient + llm_router) |
| `tests/test_content_graph.py` | сквозные happy + degraded |

---

## Task 1: KieClient — создание задачи и polling

**Files:**
- Create: `backend/services/kie_client.py`
- Test: `tests/test_kie_client.py`

**Interfaces:**
- Consumes: `KIE_API_KEY` из env, `KIE_BASE_URL` передаётся в конструктор.
- Produces:
  - `class KieError(Exception)`, `class KieTimeoutError(KieError)`
  - `class KieClient(base_url: str, api_key: str)`
  - `async def create_and_wait(self, *, model: str, input: dict, max_wait: int, poll_interval: int) -> tuple[str, str]` — возвращает `(url, task_id)`. task_id нужен узлам для `kie_task_ids` (аудит в KIE /logs, иначе поле мёртвое — П3).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_kie_client.py
# ВАЖНО: проект НЕ использует pytest-asyncio. Async тестируется через
# asyncio.run() в синхронных функциях (эталон: tests/test_consultant_graph.py).
import asyncio
import json
import httpx
import pytest
from backend.services.kie_client import KieClient, KieError, KieTimeoutError


def _resp(status_code=200, payload=None):
    return httpx.Response(status_code, json=payload)


class _MockTransport(httpx.MockTransport):
    """Очередь ответов: createTask, затем серия recordInfo."""
    def __init__(self, responses):
        self._responses = list(responses)
        super().__init__(self._handler)

    def _handler(self, request):
        return self._responses.pop(0)


def _client_with(responses):
    transport = _MockTransport(responses)
    client = KieClient(base_url="https://api.kie.ai", api_key="test-key")
    client._transport = transport  # тест инжектит транспорт
    return client


def test_success_returns_url():
    create = _resp(200, {"code": 200, "msg": "ok", "data": {"taskId": "t1"}})
    waiting = _resp(200, {"code": 200, "data": {"taskId": "t1", "state": "waiting"}})
    done = _resp(200, {"code": 200, "data": {
        "taskId": "t1", "state": "success",
        "resultJson": json.dumps({"resultUrls": ["https://cdn/x.mp4"]}),
    }})
    client = _client_with([create, waiting, done])
    url, task_id = asyncio.run(client.create_and_wait(
        model="bytedance/seedance-2", input={"prompt": "p"},
        max_wait=10, poll_interval=0,
    ))
    assert url == "https://cdn/x.mp4"
    assert task_id == "t1"
```

Примечание для реализатора: `KieClient._new_client` должен передавать `transport=self._transport` в `httpx.AsyncClient` только если он задан (в проде `None` → реальная сеть; в тесте → MockTransport).

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m pytest tests/test_kie_client.py::test_success_returns_url -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'backend.services.kie_client'`

- [ ] **Step 3: Write minimal implementation**

```python
# backend/services/kie_client.py
"""Клиент KIE jobs-API: создание задачи генерации + polling результата.

Эндпоинты общие для видео и картинок — различие только в (model, input).
Клиент «тупой»: не знает про ниши/Instagram. Бросает при ошибке — решение
«фатально или graceful» принимает вызывающий узел.
"""
from __future__ import annotations

import json
import time

import httpx
from loguru import logger

_CREATE_PATH = "/api/v1/jobs/createTask"
_RECORD_PATH = "/api/v1/jobs/recordInfo"
_TERMINAL_OK = "success"
_TERMINAL_FAIL = "fail"
_PER_REQUEST_TIMEOUT_S = 30.0


class KieError(Exception):
    """Задача упала, сетевой/HTTP сбой или кривой ответ KIE."""


class KieTimeoutError(KieError):
    """Результат не готов за max_wait секунд."""


class KieClient:
    """Клиент KIE jobs-API. Ключ — секрет из env.

    Args:
        base_url: базовый URL KIE (например ``https://api.kie.ai``).
        api_key: ключ из ``KIE_API_KEY``.
    """

    def __init__(self, base_url: str, api_key: str) -> None:
        self._base_url = base_url.rstrip("/")
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        self._transport: httpx.AsyncBaseTransport | None = None  # для тестов

    async def create_and_wait(
        self, *, model: str, input: dict, max_wait: int, poll_interval: int,
    ) -> str:
        """Создаёт задачу, поллит до готовности, возвращает URL результата.

        Args:
            model: идентификатор модели KIE.
            input: тело параметров генерации.
            max_wait: максимум секунд ожидания результата.
            poll_interval: пауза между опросами статуса, сек.

        Returns:
            Кортеж (url готового медиа, task_id для аудита).

        Raises:
            KieTimeoutError: результат не готов за max_wait.
            KieError: задача упала / сетевой сбой / кривой ответ.
        """
        task_id = await self._create_task(model=model, input=input)
        url = await self._poll(task_id, max_wait=max_wait, poll_interval=poll_interval)
        return url, task_id

    # ── внутреннее ──────────────────────────────────────────────────────
    def _new_client(self) -> httpx.AsyncClient:
        # per-call клиент (урок DaData 80be731: не привязываемся к event loop)
        return httpx.AsyncClient(
            base_url=self._base_url, headers=self._headers,
            timeout=_PER_REQUEST_TIMEOUT_S, transport=self._transport,
        )

    async def _create_task(self, *, model: str, input: dict) -> str:
        body = {"model": model, "input": input}
        try:
            async with self._new_client() as c:
                r = await c.post(_CREATE_PATH, json=body)
        except httpx.HTTPError as e:
            raise KieError(f"createTask network error: {e}") from e
        if r.status_code != 200:
            raise KieError(f"createTask HTTP {r.status_code}: {r.text[:200]}")
        data = (r.json() or {}).get("data") or {}
        task_id = data.get("taskId")
        if not task_id:
            raise KieError(f"createTask no taskId: {r.text[:200]}")
        return task_id

    async def _poll(self, task_id: str, *, max_wait: int, poll_interval: int) -> str:
        import asyncio
        start = time.monotonic()
        while True:
            if time.monotonic() - start > max_wait:
                raise KieTimeoutError(f"task {task_id} not ready in {max_wait}s")
            try:
                async with self._new_client() as c:
                    r = await c.get(_RECORD_PATH, params={"taskId": task_id})
            except httpx.HTTPError as e:
                raise KieError(f"recordInfo network error: {e}") from e
            if r.status_code != 200:
                raise KieError(f"recordInfo HTTP {r.status_code}: {r.text[:200]}")
            data = (r.json() or {}).get("data") or {}
            state = data.get("state")
            if state == _TERMINAL_OK:
                return self._extract_url(data)
            if state == _TERMINAL_FAIL:
                raise KieError(f"task {task_id} failed: {data.get('failMsg')}")
            await asyncio.sleep(poll_interval)

    @staticmethod
    def _extract_url(data: dict) -> str:
        raw = data.get("resultJson")
        try:
            urls = json.loads(raw).get("resultUrls") or []
        except (TypeError, json.JSONDecodeError) as e:
            raise KieError(f"bad resultJson: {raw!r}") from e
        if not urls:
            raise KieError("resultUrls empty")
        return urls[0]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_kie_client.py::test_success_returns_url -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/services/kie_client.py tests/test_kie_client.py
git commit -m "feat(content): KieClient — createTask + polling happy path"
```

---

## Task 2: KieClient — ошибки и таймаут

**Files:**
- Modify: `backend/services/kie_client.py` (без правок — поведение уже есть; задача добавляет тесты)
- Test: `tests/test_kie_client.py`

**Interfaces:**
- Consumes: `KieClient`, `KieError`, `KieTimeoutError` из Task 1.
- Produces: (только тесты)

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_kie_client.py — добавить (синхронные тесты + asyncio.run)
def test_state_fail_raises_kieerror():
    create = _resp(200, {"code": 200, "data": {"taskId": "t1"}})
    failed = _resp(200, {"code": 200, "data": {
        "taskId": "t1", "state": "fail", "failMsg": "model overloaded"}})
    client = _client_with([create, failed])
    with pytest.raises(KieError, match="model overloaded"):
        asyncio.run(client.create_and_wait(
            model="m", input={}, max_wait=10, poll_interval=0))


def test_timeout_raises():
    create = _resp(200, {"code": 200, "data": {"taskId": "t1"}})
    generating = _resp(200, {"code": 200, "data": {"taskId": "t1", "state": "generating"}})
    # max_wait=0 → проверка лимита срабатывает на первой же итерации
    client = _client_with([create, generating])
    with pytest.raises(KieTimeoutError):
        asyncio.run(client.create_and_wait(
            model="m", input={}, max_wait=0, poll_interval=0))


def test_http_401_raises_kieerror():
    create = _resp(401, {"code": 401, "msg": "You do not have access permissions"})
    client = _client_with([create])
    with pytest.raises(KieError, match="401"):
        asyncio.run(client.create_and_wait(
            model="m", input={}, max_wait=10, poll_interval=0))


def test_bad_result_json_raises():
    create = _resp(200, {"code": 200, "data": {"taskId": "t1"}})
    done = _resp(200, {"code": 200, "data": {
        "taskId": "t1", "state": "success", "resultJson": "not-json"}})
    client = _client_with([create, done])
    with pytest.raises(KieError, match="bad resultJson"):
        asyncio.run(client.create_and_wait(
            model="m", input={}, max_wait=10, poll_interval=0))
```

- [ ] **Step 2: Run tests to verify they pass**

Run: `python -m pytest tests/test_kie_client.py -v`
Expected: PASS (все 5 тестов — реализация Task 1 уже покрывает поведение)

Если `test_timeout_raises` падает (лимит проверяется не в начале итерации) — убедиться, что в `_poll` проверка `time.monotonic() - start > max_wait` стоит **первой** в цикле, до запроса.

- [ ] **Step 3: Commit**

```bash
git add tests/test_kie_client.py
git commit -m "test(content): KieClient — fail/timeout/401/bad-json"
```

---

## Task 3: config.py — константы модуля

**Files:**
- Create: `backend/agents/content/__init__.py` (пустой)
- Create: `backend/agents/content/config.py`
- Test: `tests/test_content_rotation.py` (минимальная проверка констант)

**Interfaces:**
- Produces:
  - `RUBRICS: list[str]` (5 элементов), `NICHES: list[str]` (6 элементов)
  - `KIE_BASE_URL`, `KIE_IMAGE_MODEL`, `KIE_VIDEO_MODEL` (str)
  - `VIDEO_POLL_INTERVAL`, `VIDEO_MAX_WAIT`, `IMAGE_POLL_INTERVAL`, `IMAGE_MAX_WAIT` (int)
  - `MEDIA_DIR: pathlib.Path` (абсолютный)

- [ ] **Step 1: Write the failing test**

```python
# tests/test_content_rotation.py
from pathlib import Path
from backend.agents.content import config


def test_config_lists_lengths():
    assert len(config.RUBRICS) == 5
    assert len(config.NICHES) == 6
    assert config.MEDIA_DIR.is_absolute()
    assert config.KIE_VIDEO_MODEL == "bytedance/seedance-2"
    assert config.KIE_IMAGE_MODEL == "google/nano-banana"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_content_rotation.py::test_config_lists_lengths -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'backend.agents.content'`

- [ ] **Step 3: Write minimal implementation**

```python
# backend/agents/content/__init__.py
```

```python
# backend/agents/content/config.py
"""Константы агента-контентщика: модели KIE, таймауты, пути, рубрики/ниши."""
from __future__ import annotations

from pathlib import Path

KIE_BASE_URL = "https://api.kie.ai"
KIE_IMAGE_MODEL = "google/nano-banana"
KIE_VIDEO_MODEL = "bytedance/seedance-2"

VIDEO_POLL_INTERVAL = 5
VIDEO_MAX_WAIT = 180
IMAGE_POLL_INTERVAL = 3
IMAGE_MAX_WAIT = 60

# Абсолютный путь от корня проекта (cron/Docker стартуют с другим cwd).
# parents[3]: content → agents → backend → корень.
MEDIA_DIR = Path(__file__).resolve().parents[3] / "media" / "content_drafts"

# Порядок ротации (см. rotation.next_pair). НЕ менять без миграции смысла.
RUBRICS = ["agent_in_action", "before_after", "how_it_works", "meta_case", "niche_pain"]
NICHES = ["sto", "wholesale", "furniture", "legal", "seller", "accountant"]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_content_rotation.py::test_config_lists_lengths -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/__init__.py backend/agents/content/config.py tests/test_content_rotation.py
git commit -m "feat(content): config — модели KIE, таймауты, MEDIA_DIR, рубрики/ниши"
```

---

## Task 4: Таблица content_drafts (модель + миграция)

**Files:**
- Modify: `backend/db/models.py` (добавить класс `ContentDraft` в конец)
- Create: `alembic/versions/20260629_1200_content_drafts.py`
- Test: `tests/test_content_nodes.py` (smoke-импорт модели)

**Interfaces:**
- Produces: `class ContentDraft(Base)` с полями: `id` (uuid PK), `created_at`, `rubric`, `niche`, `post_text`, `image_path` (NULL), `video_path` (NULL), `video_status`, `status` (default "review"), `errors` (JSONB), `kie_task_ids` (JSONB).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_content_nodes.py
from backend.db.models import ContentDraft


def test_content_draft_model_fields():
    cols = set(ContentDraft.__table__.columns.keys())
    assert {"id", "rubric", "niche", "post_text", "image_path",
            "video_path", "video_status", "status", "errors",
            "kie_task_ids", "created_at"} <= cols
    assert ContentDraft.__tablename__ == "content_drafts"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_content_nodes.py::test_content_draft_model_fields -v`
Expected: FAIL — `ImportError: cannot import name 'ContentDraft'`

- [ ] **Step 3: Add model**

Открыть `backend/db/models.py`, посмотреть верх файла на точные импорты. Проект УЖЕ импортирует: `uuid`, `from sqlalchemy.dialects.postgresql import UUID, JSONB`, `Mapped`, `mapped_column`, `String`, `Text`, `DateTime`, `func` (см. образец `OutreachAttempt`, строки ~210-217 — повторить его стиль PK один в один). Если `datetime`/`Text` ещё не импортированы — добавить, не дублируя. Добавить в конец файла:

```python
class ContentDraft(Base):
    """Черновик Instagram-контента на ручное ревью (human-in-the-loop)."""

    __tablename__ = "content_drafts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    rubric: Mapped[str] = mapped_column(String(64), nullable=False)
    niche: Mapped[str] = mapped_column(String(64), nullable=False)
    post_text: Mapped[str] = mapped_column(Text, nullable=False)
    image_path: Mapped[str | None] = mapped_column(Text)
    video_path: Mapped[str | None] = mapped_column(Text)
    video_status: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="review")
    errors: Mapped[list | None] = mapped_column(JSONB)
    kie_task_ids: Mapped[dict | None] = mapped_column(JSONB)
```

Если каких-то импортов нет вверху файла (`datetime`, `DateTime`, `func`, `Text`) — добавить их к существующим импортам, не дублируя.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_content_nodes.py::test_content_draft_model_fields -v`
Expected: PASS

- [ ] **Step 5: Write Alembic migration**

Посмотреть на существующую миграцию `alembic/versions/20260619_1200_chat_tables.py` для точного формата `revision`/`down_revision`/`create_table`. Текущий head на момент написания плана — `20260619_1200` (подтвердить `alembic heads` перед стартом; если изменился — взять актуальный). Создать файл `alembic/versions/20260629_1200_content_drafts.py`:

```python
"""content_drafts table

Revision ID: 20260629_1200
Revises: 20260619_1200
Create Date: 2026-06-29

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "20260629_1200"
down_revision = "20260619_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "content_drafts",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("rubric", sa.String(64), nullable=False),
        sa.Column("niche", sa.String(64), nullable=False),
        sa.Column("post_text", sa.Text, nullable=False),
        sa.Column("image_path", sa.Text),
        sa.Column("video_path", sa.Text),
        sa.Column("video_status", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="review"),
        sa.Column("errors", JSONB),
        sa.Column("kie_task_ids", JSONB),
    )


def downgrade() -> None:
    op.drop_table("content_drafts")
```

- [ ] **Step 6: Apply migration locally and verify**

Run: `alembic upgrade head`
Expected: применяется без ошибок; `alembic current` показывает `20260629_1200`.

- [ ] **Step 7: Commit**

```bash
git add backend/db/models.py alembic/versions/20260629_1200_content_drafts.py tests/test_content_nodes.py
git commit -m "feat(content): таблица content_drafts (модель + миграция)"
```

---

## Task 5: rotation.py — выбор пары по COUNT(*)

**Files:**
- Create: `backend/agents/content/rotation.py`
- Test: `tests/test_content_rotation.py`

**Interfaces:**
- Consumes: `config.RUBRICS`, `config.NICHES`; `ContentDraft` для COUNT.
- Produces: `def next_pair(step: int) -> tuple[str, str]` — чистая функция (step → пара). Чтение COUNT из БД делает узел `select_topic`, не сама функция (чистая = легко тестировать).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_content_rotation.py — добавить
from backend.agents.content.rotation import next_pair


def test_step_zero_is_start_pair():
    assert next_pair(0) == ("agent_in_action", "sto")


def test_step_advances_both_axes_independently():
    assert next_pair(1) == ("before_after", "wholesale")
    # рубрик 5, ниш 6 — на шаге 5 рубрика обнуляется, ниша нет
    assert next_pair(5) == ("agent_in_action", "accountant")


def test_pairs_unique_for_30_steps():
    seen = {next_pair(i) for i in range(30)}
    assert len(seen) == 30  # НОК(5,6)=30, пары не повторяются
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_content_rotation.py -k next_pair -v`
Expected: FAIL — `ImportError: cannot import name 'next_pair'`

- [ ] **Step 3: Write minimal implementation**

```python
# backend/agents/content/rotation.py
"""Ротация темы контента: детерминированный выбор пары (рубрика, ниша) по шагу.

step берётся из COUNT(*) content_drafts (см. узел select_topic). COUNT
детерминирован и переживает удаления/rejected/параллель лучше, чем
«индекс последней записи +1».
"""
from __future__ import annotations

from backend.agents.content.config import NICHES, RUBRICS


def next_pair(step: int) -> tuple[str, str]:
    """Возвращает (рубрика, ниша) для данного шага ротации.

    Args:
        step: номер шага (например COUNT(*) по content_drafts).

    Returns:
        Пара (rubric, niche). Длины списков (5 и 6) взаимно просты,
        поэтому пары не повторяются 30 шагов.
    """
    return RUBRICS[step % len(RUBRICS)], NICHES[step % len(NICHES)]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_content_rotation.py -k next_pair -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/rotation.py tests/test_content_rotation.py
git commit -m "feat(content): rotation.next_pair — детерминированная пара по шагу"
```

---

## Task 6: prompts.py — текст поста по рубрике/нише

**Files:**
- Create: `backend/agents/content/prompts.py`
- Test: `tests/test_content_nodes.py`

**Interfaces:**
- Consumes: `NICHE_PAIN_HINT` из `backend.agents.pain_mapper.prompts`. ВАЖНО (П4): ключи там — это НАЗВАНИЯ ПАКЕТОВ на русском (`"Авто-Сервис"`, `"Авто-Юрист"`, `"Авто-Сейлз"`, `"Авто-Пилорама"`), НЕ ниши. Поэтому нужен явный маппинг наших ниш (`sto/legal/...`) → ключ pain_mapper. Для ниш без прямого аналога (`furniture`, `seller`, `accountant`) — ближайший по смыслу или общий fallback.
- Produces:
  - `RUBRIC_BRIEF: dict[str, str]` — что показывает рубрика.
  - `SYSTEM_PROMPT: str` — тон голоса (живой коллега-предприниматель, без штампов).
  - `NICHE_TO_PAIN_KEY: dict[str, str]` — маппинг ниша → ключ pain_mapper.
  - `def build_post_prompt(rubric: str, niche: str) -> str`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_content_nodes.py — добавить
from backend.agents.content.prompts import build_post_prompt, RUBRIC_BRIEF, SYSTEM_PROMPT


def test_build_post_prompt_mentions_rubric_and_niche():
    p = build_post_prompt("niche_pain", "seller")
    assert "seller" in p or "селлер" in p.lower()
    assert RUBRIC_BRIEF["niche_pain"] in p
    assert isinstance(SYSTEM_PROMPT, str) and len(SYSTEM_PROMPT) > 0


def test_build_post_prompt_all_pairs_no_keyerror():
    from backend.agents.content.config import RUBRICS, NICHES
    for r in RUBRICS:
        for n in NICHES:
            assert build_post_prompt(r, n)  # не бросает KeyError
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_content_nodes.py -k build_post_prompt -v`
Expected: FAIL — `ImportError: cannot import name 'build_post_prompt'`

- [ ] **Step 3: Write minimal implementation**

```python
# backend/agents/content/prompts.py
"""Промпт генерации текста Instagram-поста по (рубрика, ниша).

Тон — живой коллега-предприниматель, без рекламных штампов (паттерн
pain_mapper v9.7). Боль ниши ПЕРЕИСПОЛЬЗУЕТ NICHE_PAIN_HINT из pain_mapper
через маппинг ниша → ключ-пакет (П4).
"""
from __future__ import annotations

from backend.agents.pain_mapper.prompts import NICHE_PAIN_HINT

SYSTEM_PROMPT = (
    "Ты ведёшь Instagram-аккаунт AI Digital Service — мы собираем команды "
    "AI-агентов для малого бизнеса. Пиши как живой коллега-предприниматель, "
    "а не реклама. Никаких штампов «революция ИИ», «под ключ», «инновации». "
    "Конкретика, цифры, человеческий голос. Один пост = один смысл."
)

RUBRIC_BRIEF = {
    "agent_in_action": "реальный пример работы агента в нише (диалог/лог)",
    "before_after": "сравнение: процесс руками vs агентом (время, ошибки, деньги)",
    "how_it_works": "простое объяснение, как устроена команда агентов, без хайпа",
    "meta_case": "этот контент сделал наш агент — показываем, как",
    "niche_pain": "одна конкретная боль владельца бизнеса и как агент её снимает",
}

# Наши ниши → человекочитаемое описание.
_NICHE_DESC = {
    "sto": "автосервис/СТО",
    "wholesale": "оптовая торговля",
    "furniture": "мебельное производство",
    "legal": "юридические услуги",
    "seller": "селлеры на WB/Ozon",
    "accountant": "бухгалтерские услуги",
}

# П4: ниша → ключ NICHE_PAIN_HINT (ключи pain_mapper — названия пакетов).
# Для ниш без прямого аналога берём ближайший по смыслу пакет.
NICHE_TO_PAIN_KEY = {
    "sto": "Авто-Сервис",
    "wholesale": "Авто-Сейлз",      # опт/снабжение
    "furniture": "Авто-Пилорама",   # производство
    "legal": "Авто-Юрист",
    "seller": "Авто-Сейлз",         # маркетплейс-продажи ближе к опту
    "accountant": "Авто-Юрист",     # услуги с типовыми документами
}


def build_post_prompt(rubric: str, niche: str) -> str:
    """Собирает user-промпт для генерации текста поста.

    Args:
        rubric: ключ из RUBRIC_BRIEF.
        niche: ключ из _NICHE_DESC.

    Returns:
        Готовый промпт для llm_router.acomplete.
    """
    brief = RUBRIC_BRIEF.get(rubric, "пост о пользе AI-агентов для бизнеса")
    niche_human = _NICHE_DESC.get(niche, "малый бизнес")
    pain_key = NICHE_TO_PAIN_KEY.get(niche)
    pain_hint = NICHE_PAIN_HINT.get(pain_key, "") if pain_key else ""
    pain_block = f"\nТипичная боль ниши (опирайся на неё): {pain_hint}" if pain_hint else ""
    return (
        f"Напиши текст поста для Instagram.\n"
        f"Рубрика: {brief}.\n"
        f"Ниша: {niche_human} ({niche}).{pain_block}\n"
        f"Длина — до 600 знаков. В конце добавь строку "
        f"«⚙️ собрано AI-агентом AI Digital Service». Без хэштегов-простыней "
        f"(максимум 3 по теме)."
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_content_nodes.py -k build_post_prompt -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/prompts.py tests/test_content_nodes.py
git commit -m "feat(content): prompts — текст поста по рубрике/нише (тон pain_mapper)"
```

---

## Task 7: state.py + nodes.py — узлы графа

**Files:**
- Create: `backend/agents/content/state.py`
- Create: `backend/agents/content/nodes.py`
- Test: `tests/test_content_nodes.py`

**Interfaces:**
- Consumes: `KieClient` (Task 1), `next_pair` (Task 5), `build_post_prompt`/`SYSTEM_PROMPT` (Task 6), `config`, `llm_router`, `ContentDraft`, `get_session`.
- Produces:
  - `class ContentState(TypedDict)` (поля из §5 спеки).
  - `async def select_topic_node(state, *, session_factory) -> dict`
  - `async def generate_text_node(state, *, router) -> dict`
  - `async def generate_image_node(state, *, client) -> dict`
  - `async def generate_video_node(state, *, client) -> dict`
  - `async def persist_draft_node(state, *, session_factory) -> dict`
  - `async def _download(url: str, dest: Path) -> None` (внутренняя, мокается в тестах)

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_content_nodes.py — добавить
# Узлы generate_* асинхронные → зовём через asyncio.run (паттерн проекта).
# select_topic/persist_draft синхронные → зовём напрямую.
import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock
from backend.agents.content import nodes
from backend.agents.content.state import ContentState
from backend.services.kie_client import KieError, KieTimeoutError


def _base_state(**over) -> dict:
    s = {
        "trigger": "auto", "forced_rubric": None, "forced_niche": None,
        "rubric": "niche_pain", "niche": "seller",
        "post_text": "текст", "image_path": None, "video_path": None,
        "video_status": "skipped", "draft_id": None, "errors": [],
        "kie_task_ids": {},
    }
    s.update(over)
    return s


def _session_factory_count(n: int):
    """Фабрика синхронной сессии: COUNT(*) → n; .add/.commit — заглушки."""
    def _factory():
        s = MagicMock()
        s.execute.return_value.scalar.return_value = n
        cm = MagicMock()
        cm.__enter__.return_value = s
        cm.__exit__.return_value = None
        return cm
    return _factory


def test_generate_text_fatal_on_llm_failure():
    from backend.core.llm_router import LLMChainExhaustedError
    router = AsyncMock()
    router.acomplete.side_effect = LLMChainExhaustedError(
        task_type="content", last_error="down")
    with pytest.raises(LLMChainExhaustedError):
        asyncio.run(nodes.generate_text_node(_base_state(), router=router))


def test_generate_image_graceful_on_kie_error():
    client = AsyncMock()
    client.create_and_wait.side_effect = KieError("kie down")
    out = asyncio.run(nodes.generate_image_node(_base_state(), client=client))
    assert out["image_path"] is None
    assert out["errors"]  # ошибка записана


def test_generate_image_graceful_on_download_failure(monkeypatch):
    client = AsyncMock()
    client.create_and_wait.return_value = ("https://cdn/x.png", "img-task-1")
    async def _boom(url, dest): raise OSError("disk full")
    monkeypatch.setattr(nodes, "_download", _boom)
    out = asyncio.run(nodes.generate_image_node(_base_state(), client=client))
    assert out["image_path"] is None
    assert out["errors"]


def test_generate_video_graceful_on_timeout():
    client = AsyncMock()
    client.create_and_wait.side_effect = KieTimeoutError("slow")
    out = asyncio.run(nodes.generate_video_node(_base_state(), client=client))
    assert out["video_status"] == "failed"
    assert out["errors"]


# П7: юнит-тесты синхронных узлов (раньше покрывались только сквозными)
def test_select_topic_auto_uses_rotation():
    out = nodes.select_topic_node(
        _base_state(trigger="auto"), session_factory=_session_factory_count(0))
    assert out == {"rubric": "agent_in_action", "niche": "sto"}


def test_select_topic_manual_uses_forced():
    out = nodes.select_topic_node(
        _base_state(trigger="manual", forced_rubric="meta_case", forced_niche="legal"),
        session_factory=_session_factory_count(99))
    assert out == {"rubric": "meta_case", "niche": "legal"}


def test_persist_draft_writes_and_returns_id():
    factory = _session_factory_count(0)
    out = nodes.persist_draft_node(
        _base_state(post_text="готово", video_status="ok"), session_factory=factory)
    assert out["draft_id"]  # uuid-строка
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_content_nodes.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'backend.agents.content.state'`

- [ ] **Step 3: Write state.py**

```python
# backend/agents/content/state.py
"""Состояние графа агента-контентщика."""
from __future__ import annotations

from typing import TypedDict


class ContentState(TypedDict):
    # вход
    trigger: str               # "auto" | "manual"
    forced_rubric: str | None
    forced_niche: str | None
    # выбрано ротацией
    rubric: str
    niche: str
    # сгенерировано
    post_text: str
    image_path: str | None
    video_path: str | None
    video_status: str          # "ok" | "failed" | "skipped"
    # результат
    draft_id: str | None
    errors: list[str]
    kie_task_ids: dict[str, str]
```

- [ ] **Step 4: Write nodes.py**

```python
# backend/agents/content/nodes.py
"""Узлы графа агента-контентщика.

Деградация по слоям важности: текст фатален (нет текста → стоп), картинка и
видео graceful (сбой → None/failed, errors+, идём дальше). Принцип CLAUDE.md:
система не падает при недоступности стороннего API.
"""
from __future__ import annotations

import uuid
from pathlib import Path

import httpx
from loguru import logger
from sqlalchemy import func, select

from backend.agents.content import config, prompts
from backend.agents.content.rotation import next_pair
from backend.agents.content.state import ContentState
from backend.db.models import ContentDraft
from backend.db.session import get_session


async def _download(url: str, dest: Path) -> None:
    """Скачивает файл по URL в dest (per-call httpx-клиент)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=60.0) as c:
        r = await c.get(url)
        r.raise_for_status()
        dest.write_bytes(r.content)


def select_topic_node(state: ContentState, *, session_factory=get_session) -> dict:
    """Выбирает рубрику+нишу: manual → forced, auto → ротация по COUNT(*)."""
    if state["trigger"] == "manual" and state["forced_rubric"] and state["forced_niche"]:
        return {"rubric": state["forced_rubric"], "niche": state["forced_niche"]}
    with session_factory() as s:
        step = s.execute(select(func.count()).select_from(ContentDraft)).scalar() or 0
    rubric, niche = next_pair(step)
    logger.info("content select_topic: step={} rubric={} niche={}", step, rubric, niche)
    return {"rubric": rubric, "niche": niche}


async def generate_text_node(state: ContentState, *, router) -> dict:
    """Генерит текст поста. ФАТАЛЬНО при падении LLM (текст — ядро)."""
    prompt = prompts.build_post_prompt(state["rubric"], state["niche"])
    text = await router.acomplete(
        prompt=prompt, system_prompt=prompts.SYSTEM_PROMPT,
        task_type="content", raise_on_exhausted=True,
    )
    return {"post_text": text.strip()}


async def generate_image_node(state: ContentState, *, client) -> dict:
    """Генерит обложку через KIE. Graceful: сбой → image_path=None."""
    errors = list(state["errors"])
    task_ids = dict(state["kie_task_ids"])
    try:
        url, task_id = await client.create_and_wait(
            model=config.KIE_IMAGE_MODEL,
            input={"prompt": _visual_prompt(state), "aspect_ratio": "9:16",
                   "output_format": "png"},
            max_wait=config.IMAGE_MAX_WAIT, poll_interval=config.IMAGE_POLL_INTERVAL,
        )
        task_ids["image"] = task_id
        dest = config.MEDIA_DIR / f"{_draft_slug(state)}_cover.png"
        await _download(url, dest)
        return {"image_path": str(dest), "kie_task_ids": task_ids}
    except Exception as e:  # noqa: BLE001 — graceful по дизайну
        logger.warning("content image failed: {}", e)
        errors.append(f"image: {e}")
        return {"image_path": None, "errors": errors, "kie_task_ids": task_ids}


async def generate_video_node(state: ContentState, *, client) -> dict:
    """Генерит Reels через KIE. Graceful: сбой → video_status=failed."""
    errors = list(state["errors"])
    task_ids = dict(state["kie_task_ids"])
    try:
        url, task_id = await client.create_and_wait(
            model=config.KIE_VIDEO_MODEL,
            input={"prompt": _visual_prompt(state), "aspect_ratio": "9:16",
                   "resolution": "720p", "duration": 10},
            max_wait=config.VIDEO_MAX_WAIT, poll_interval=config.VIDEO_POLL_INTERVAL,
        )
        task_ids["video"] = task_id
        dest = config.MEDIA_DIR / f"{_draft_slug(state)}_reel.mp4"
        await _download(url, dest)
        return {"video_path": str(dest), "video_status": "ok", "kie_task_ids": task_ids}
    except Exception as e:  # noqa: BLE001 — graceful по дизайну
        logger.warning("content video failed: {}", e)
        errors.append(f"video: {e}")
        return {"video_status": "failed", "errors": errors, "kie_task_ids": task_ids}


def persist_draft_node(state: ContentState, *, session_factory=get_session) -> dict:
    """Сохраняет черновик в content_drafts (status=review)."""
    draft = ContentDraft(
        rubric=state["rubric"], niche=state["niche"],
        post_text=state["post_text"], image_path=state["image_path"],
        video_path=state["video_path"], video_status=state["video_status"],
        status="review", errors=state["errors"] or None,
        kie_task_ids=state["kie_task_ids"] or None,
    )
    # id генерится default=uuid.uuid4 (как OutreachAttempt). Берём через uuid4()
    # заранее, чтобы вернуть его без обращения к БД после commit.
    draft.id = uuid.uuid4()
    with session_factory() as s:
        s.add(draft)
        s.commit()
    logger.info("content draft saved: {}", draft.id)
    return {"draft_id": str(draft.id)}


def _visual_prompt(state: ContentState) -> str:
    """Промпт визуала: метафора порядка из хаоса (визуальный код бренда)."""
    return (
        f"Dark tech background, AI agents orchestrating business routine, "
        f"theme: {state['niche']}, brand AI Digital Service, no text overlay, "
        f"premium minimal style"
    )


def _draft_slug(state: ContentState) -> str:
    return f"{state['rubric']}_{state['niche']}"
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m pytest tests/test_content_nodes.py -v`
Expected: PASS (4 теста)

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/state.py backend/agents/content/nodes.py tests/test_content_nodes.py
git commit -m "feat(content): state + узлы графа (деградация по слоям)"
```

---

## Task 8: graph.py — сборка StateGraph + публичная run

**Files:**
- Create: `backend/agents/content/graph.py`
- Test: `tests/test_content_graph.py`

**Interfaces:**
- Consumes: все узлы (Task 7), `ContentState`, `KieClient`, `config`, `llm_router`.
- Produces: `async def run(*, trigger="auto", forced_rubric=None, forced_niche=None, client=None, router=None, session_factory=None) -> dict` — прогоняет граф, возвращает финальный state (с `draft_id`).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_content_graph.py
# Сквозные тесты графа через asyncio.run (паттерн проекта, без pytest-asyncio).
import asyncio
from unittest.mock import AsyncMock, MagicMock
from backend.agents.content import graph


def _session_factory():
    """Фабрика синхронной сессии: COUNT(*)→0, .add/.commit — заглушки."""
    s = MagicMock()
    s.execute.return_value.scalar.return_value = 0
    cm = MagicMock()
    cm.__enter__.return_value = s
    cm.__exit__.return_value = None
    return cm


def test_happy_path_creates_draft(monkeypatch):
    router = AsyncMock()
    router.acomplete.return_value = "Готовый текст поста"
    client = AsyncMock()
    client.create_and_wait.return_value = ("https://cdn/x", "task-1")
    monkeypatch.setattr(graph.nodes, "_download", AsyncMock())
    out = asyncio.run(graph.run(
        trigger="auto", client=client, router=router,
        session_factory=_session_factory,
    ))
    assert out["draft_id"]
    assert out["post_text"] == "Готовый текст поста"
    assert out["video_status"] == "ok"
    assert out["kie_task_ids"]["video"] == "task-1"  # П3: аудит-id заполнен


def test_degraded_kie_down_still_creates_draft():
    from backend.services.kie_client import KieError
    router = AsyncMock()
    router.acomplete.return_value = "Текст всё равно есть"
    client = AsyncMock()
    client.create_and_wait.side_effect = KieError("kie fully down")
    out = asyncio.run(graph.run(
        trigger="auto", client=client, router=router,
        session_factory=_session_factory,
    ))
    assert out["draft_id"]
    assert out["post_text"] == "Текст всё равно есть"
    assert out["image_path"] is None
    assert out["video_status"] == "failed"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_content_graph.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'backend.agents.content.graph'`

- [ ] **Step 3: Write minimal implementation**

```python
# backend/agents/content/graph.py
"""Сборка LangGraph-графа агента-контентщика + публичная run().

Поток линейный: select_topic → generate_text → generate_image →
generate_video → persist_draft. Зависимости узлов инъектируются через
functools.partial (паттерн consultant/graph.py). client/router/session_factory
можно подменить в тестах.
"""
from __future__ import annotations

from functools import partial

from langgraph.graph import END, StateGraph

from backend.agents.content import config, nodes
from backend.agents.content.state import ContentState
from backend.core.llm_router import router as default_router
from backend.db.session import get_session
from backend.services.kie_client import KieClient


def _load_kie_client() -> KieClient:
    import os
    return KieClient(base_url=config.KIE_BASE_URL, api_key=os.environ["KIE_API_KEY"])


def _build_graph(*, client, router, session_factory):
    g = StateGraph(ContentState)
    g.add_node("select_topic", partial(nodes.select_topic_node, session_factory=session_factory))
    g.add_node("generate_text", partial(nodes.generate_text_node, router=router))
    g.add_node("generate_image", partial(nodes.generate_image_node, client=client))
    g.add_node("generate_video", partial(nodes.generate_video_node, client=client))
    g.add_node("persist_draft", partial(nodes.persist_draft_node, session_factory=session_factory))
    g.set_entry_point("select_topic")
    g.add_edge("select_topic", "generate_text")
    g.add_edge("generate_text", "generate_image")
    g.add_edge("generate_image", "generate_video")
    g.add_edge("generate_video", "persist_draft")
    g.add_edge("persist_draft", END)
    return g.compile()


async def run(
    *, trigger: str = "auto", forced_rubric: str | None = None,
    forced_niche: str | None = None, client=None, router=None, session_factory=None,
) -> dict:
    """Прогоняет граф один раз и возвращает финальный state.

    Args:
        trigger: "auto" (ротация) или "manual" (forced_rubric/niche).
        forced_rubric: рубрика для manual.
        forced_niche: ниша для manual.
        client: KieClient (None → создаётся из env).
        router: LLM-роутер (None → дефолтный синглтон).
        session_factory: фабрика синхронной сессии (None → get_session).

    Returns:
        Финальный ContentState как dict (содержит draft_id).
    """
    client = client or _load_kie_client()
    router = router or default_router
    session_factory = session_factory or get_session
    compiled = _build_graph(client=client, router=router, session_factory=session_factory)
    initial: ContentState = {
        "trigger": trigger, "forced_rubric": forced_rubric, "forced_niche": forced_niche,
        "rubric": "", "niche": "", "post_text": "", "image_path": None,
        "video_path": None, "video_status": "skipped", "draft_id": None,
        "errors": [], "kie_task_ids": {},
    }
    return await compiled.ainvoke(initial)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_content_graph.py -v`
Expected: PASS (2 теста)

- [ ] **Step 5: Run full module test suite**

Run: `python -m pytest tests/test_kie_client.py tests/test_content_rotation.py tests/test_content_nodes.py tests/test_content_graph.py -v`
Expected: ВСЕ PASS

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/graph.py tests/test_content_graph.py
git commit -m "feat(content): сборка графа + run() (happy + degraded сквозные)"
```

---

## Task 9: CLI-точка запуска (ручной триггер)

**Files:**
- Create: `scripts/generate_content.py`
- Test: (нет — тонкая обёртка над протестированной `run`)

**Interfaces:**
- Consumes: `graph.run`.
- Produces: исполняемый скрипт `python scripts/generate_content.py [--rubric R --niche N]`.

- [ ] **Step 1: Write the script**

П5/П6: образец точки входа — `scripts/send_pilot.py` (argparse + `if __name__` + sys.exit). Проект НЕ грузит `.env` через `load_dotenv` в скриптах: переменные окружения берутся из среды (Docker `ai-sdr-backend` / экспорт перед запуском). Чтение `KIE_API_KEY` происходит внутри `graph._load_kie_client()` через `os.environ`. Поэтому скрипт `.env` сам НЕ грузит — он лишь предупреждает, если ключа нет. Создать:

```python
# scripts/generate_content.py
"""Ручной запуск агента-контентщика: генерит один черновик в content_drafts.

Запуск (KIE_API_KEY должен быть в окружении — Docker или export):
    python scripts/generate_content.py                 # auto-ротация
    python scripts/generate_content.py --rubric niche_pain --niche seller
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

from backend.agents.content.graph import run


def _main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rubric")
    ap.add_argument("--niche")
    args = ap.parse_args()
    if not os.environ.get("KIE_API_KEY"):
        print("KIE_API_KEY не задан в окружении — генерация медиа упадёт (graceful).")
    trigger = "manual" if args.rubric and args.niche else "auto"
    out = asyncio.run(run(
        trigger=trigger, forced_rubric=args.rubric, forced_niche=args.niche))
    print(f"draft_id={out['draft_id']} rubric={out['rubric']} niche={out['niche']}")
    print(f"text:\n{out['post_text']}")
    print(f"image={out['image_path']} video={out['video_path']} ({out['video_status']})")
    if out["errors"]:
        print(f"errors: {out['errors']}")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
```

- [ ] **Step 2: Smoke-check import (без реального вызова KIE)**

Run: `python -c "import scripts.generate_content"` (из корня; если падает на отсутствии KIE_API_KEY — это ок, проверяем только синтаксис импорта модуля графа)
Expected: импорт проходит без SyntaxError.

- [ ] **Step 3: Commit**

```bash
git add scripts/generate_content.py
git commit -m "feat(content): CLI scripts/generate_content.py (ручной триггер)"
```

---

## Поправки советника (review 2026-06-29) — сверка плана с реальным кодом

Факты проверены по реальным файлам проекта. Ниже — расхождения плана с кодом.
**Блокеры (🔴) решить ДО старта Task 1.** Остальное — по ходу соответствующих задач.

### 🔴 Б1. Async-тесты: проект НЕ использует `@pytest.mark.asyncio`
Реальность: `pytest.ini` без `asyncio_mode=auto`, `pytest-asyncio` в зависимостях
не подтверждён. Существующие тесты (`tests/test_consultant_graph.py`) зовут
`asyncio.run(run_turn(...))` вручную, БЕЗ маркера. План же ставит
`@pytest.mark.asyncio` во всех async-тестах (Task 1, 2, 7, 8).
**Риск:** без установленного `pytest-asyncio` эти тесты молча уходят в SKIP/ERROR —
«зелёный» прогон, который ничего не проверил.
**Действие (выбрать одно, зафиксировать в Task 1):**
- (A) переписать async-тесты на `asyncio.run(...)` — как в проекте; ИЛИ
- (B) добавить `pytest-asyncio` в зависимости + `asyncio_mode = auto` в `pytest.ini`
  отдельным первым шагом. Рекомендация: (A) — следовать паттерну проекта, без новой зависимости.

### 🔴 Б2. PK `id` — привести к проектному стилю
План Task 4 изобретает `String(36)` + `func.gen_random_uuid().cast(String)`.
Реальный проектный образец (`OutreachAttempt`, `backend/db/models.py:193`):
```python
id: Mapped[uuid.UUID] = mapped_column(
    UUID(as_uuid=True), primary_key=True,
    default=uuid.uuid4, server_default=func.gen_random_uuid(),
)
```
`UUID` уже импортирован (`from sqlalchemy.dialects.postgresql import ... UUID`).
**Действие:** в модели и миграции Task 4 использовать `UUID(as_uuid=True)`, а НЕ
`String(36).cast`. `persist_draft_node` тогда не задаёт `id` вручную (default сам);
либо `id=uuid.uuid4()` — но тип колонки UUID, не строка. Правило CLAUDE.md «подбери
стиль, соответствующий существующему».

### 🟡 П3. `kie_task_ids` — мёртвое поле (никогда не заполнится)
Спека §5/§6 обещает `{"image": taskId, "video": taskId}` «для аудита в KIE /logs».
Но `create_and_wait` возвращает **только URL**, не `taskId`. Узлы в плане копируют
`dict(state["kie_task_ids"])` и НЕ пишут в него — колонка всегда останется `{}`→`None`.
**Действие (выбрать):** (A) `create_and_wait` возвращает `(task_id, url)`, узел кладёт
task_id в `kie_task_ids`; ИЛИ (B) убрать колонку и поле State из MVP (YAGNI). Рекомендация:
(A) дёшево и даёт реальный аудит-след в KIE /logs (см. §8 дедуп — тот же task_id).

### 🟡 П4. Промпты не переиспользуют pain_mapper, хотя план это заявляет
Task 6 «Consumes: `NICHE_PAIN_HINT`/`NICHE_PRODUCT_DESC` из pain_mapper». Но реальные
ключи там — русские имена пакетов (`"Авто-Сервис"`, `"Авто-Юрист"`…), а ниши контентщика —
`sto`/`wholesale`/`legal`. Код Task 6 НЕ импортирует pain_mapper и НЕ содержит маппинга;
`_NICHE_DESC` — самодельные подписи. Заявленное переиспользование тона отсутствует.
**Действие (выбрать):** (A) добавить явный маппинг `niche → ключ pain_mapper` и реальный
импорт; ИЛИ (B) убрать упоминание pain_mapper из плана/спеки — промпт самодостаточен.
Рекомендация: (B) — меньше связности, тон задаётся `SYSTEM_PROMPT`. Тогда снять строку
«Consumes pain_mapper» в Task 6 и в §3 спеки.

### 🟡 П5. Образец паттерна consultant — это `run_turn`, не `run`
Публичная функция в `consultant/graph.py` называется `run_turn(..., router=None)`,
метод запуска — `.ainvoke()`. План назвал свою `run(...)` — это нормально (имя своё),
но при словах «паттерн consultant» сверяться надо с `run_turn`. `.ainvoke()` — верно.

### 🟡 П6. `.env` в скрипте — свериться со способом проекта
Task 9 грузит `load_dotenv("backend/.env")`. Реальные скрипты (`send_pilot.py`) `.env`
через `load_dotenv` НЕ грузят — конфиг идёт через `backend.core.settings` (Pydantic).
Путь `backend/.env` верный. **Действие:** подтвердить, откуда `_load_kie_client` берёт
`KIE_API_KEY` — из `os.environ` (тогда `load_dotenv` в скрипте нужен) или через
`settings` (тогда убрать `load_dotenv`, читать ключ из settings). Не блокер, но
рассинхрон способа конфигурации.

### 🟢 П7. Юнит-тесты `select_topic`/`persist_draft` — покрыты только сквозными
Спека §7 явно перечисляет их как отдельные тесты узлов. План покрывает их лишь через
Task 8 (MagicMock-сессия). Допустимо, но это отступление от списка спеки — осознать,
что покрытие сквозное, не юнитовое. Можно добавить 2 узловых теста в Task 7 при желании.

### ✅ Что подтверждено верным
- `llm_router`: синглтон `router`, `acomplete(prompt, task_type, system_prompt,
  raise_on_exhausted, …) -> str`, `LLMChainExhaustedError(task_type, last_error)` — план совпал.
- `get_session()` синхронный, `with get_session() as s:` работает (SQLAlchemy `Session`).
- Alembic: формат `YYYYMMDD_HHMM`, head = `20260619_1200`, `revision`/`down_revision` — совпало.
- `functools.partial`-инъекция, `.ainvoke()`, импорты в `models.py` (все есть) — совпало.
- Все review-поправки спеки (per-call httpx, monotonic, MEDIA_DIR, COUNT-ротация) — на месте.

---

## Self-Review notes (выполнено при написании плана)

- **Spec coverage:** §3 состав → Tasks 3-9; §4 KieClient → Tasks 1-2; §5 граф/узлы/ротация → Tasks 5,7,8; §6 таблица → Task 4; §7 тесты → распределены по задачам (скачивание-сбой → Task 7, удаление-ротация → Task 5 покрыт `test_pairs_unique`/COUNT-логикой). §8 — отложенное, задач не требует.
- **Event-loop (review):** per-call httpx в KieClient (`_new_client`) и в `_download` — Task 1, Task 7.
- **Monotonic-таймаут + per-request timeout (review):** Task 1 `_poll`, `_PER_REQUEST_TIMEOUT_S`.
- **Абсолютный MEDIA_DIR (review):** Task 3, `mkdir` в `_download` Task 7.
- **Ротация по COUNT (review):** Task 5 + `select_topic_node` Task 7.
- **Дедуп запусков (§8):** осознанно вне MVP.
