# Studio: бэкенд дашборда песни — план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Построить бэкенд-API дашборда песни: генерация текста песни с тегами усиления из данных события (`song_agent`), фоновая генерация трека через Suno custom-mode (`song_jobs`), STT голос→текст+mp3, хранение черновика (`song_drafts`) как источника истины для дашборда клипа.

**Architecture:** Тонкий API поверх FastAPI. LangGraph-узел `song_lyrics_node` пишет текст (по образцу `generate_text_node`). Новый Suno custom-mode клиент `generate_song_suno` (в отличие от инструментального `generate_music_suno`). Фоновый `song_job` по образцу `produce_job` + SSE-прогресс. STT переиспользует существующий `transcribe`. Всё хранится в `song_drafts` + `song_jobs`.

**Tech Stack:** Python 3.11, FastAPI, LangGraph, SQLAlchemy 2.0 (Mapped/JSONB), Alembic, Suno через KIE-прокси, pytest.

## Global Constraints

- Никаких API-ключей в коде — только через `backend.core.settings.settings` / .env (CLAUDE.md).
- Типизированный код + Google-style docstrings (CLAUDE.md).
- Все сетевые вызовы в try-except; система не падает от недоступности внешних API (CLAUDE.md).
- Логирование через `loguru.logger` (как во всей фабрике).
- Хирургические изменения — не трогать несвязанный код (CLAUDE.md).
- SQLAlchemy-модели: `Mapped[...]`/`mapped_column`, UUID PK с `server_default=func.gen_random_uuid()`, JSONB для структур, `server_default=func.now()` для времени (образец — `ContentDraft`/`ProduceJob` в `backend/db/models.py`).
- Тесты: SQLite in-memory + `TestClient(app)`, подмена `SessionLocal` через monkeypatch (образец — `tests/test_content_api.py`).
- Роутер: `APIRouter(prefix="/studio", tags=["studio"])`, подключить в `backend/main.py` рядом с прочими `include_router`.

---

## File Structure

**Создаём:**
- `backend/agents/content/factory/song_prompts.py` — промпт `song_agent` (событие+герои+био+гости+тема+жанр → текст с тегами).
- `backend/agents/content/factory/song_agent.py` — LangGraph-узел `song_lyrics_node`.
- `backend/agents/content/factory/song_job.py` — фоновый работник Suno + summarize (образец `produce_job.py`).
- `backend/api/studio.py` — роутер `/studio/*` (lyrics, generate, events SSE, stt, get draft).
- `alembic/versions/20260715_*_song_drafts_jobs.py` — таблицы `song_drafts`, `song_jobs`.
- Тесты: `tests/test_song_agent.py`, `tests/test_song_job.py`, `tests/test_studio_api.py`.

**Модифицируем:**
- `backend/db/models.py` — модели `SongDraft`, `SongJob`.
- `backend/agents/content/factory/media_clients.py` — новая `generate_song_suno` (custom-mode с lyrics/style/title).
- `backend/agents/content/factory/media_config.py` — константы жанр→стиль-теги, `SONG_MAX_WAIT`.
- `backend/main.py` — `include_router(studio_router)`.

---

## Task 1: Suno custom-mode клиент (песня с вокалом+текстом)

**Files:**
- Modify: `backend/agents/content/factory/media_clients.py`
- Modify: `backend/agents/content/factory/media_config.py`
- Test: `tests/test_song_job.py` (заведём файл здесь, дополним в Task 5)

**Interfaces:**
- Consumes: `_client()`, `SUNO_GENERATE_URL`, `SUNO_RECORD_URL`, `MediaClientError` (уже есть в `media_clients.py`).
- Produces: `async def generate_song_suno(*, lyrics: str, style: str, title: str, callback_url: str, model: str, max_wait: int, poll_interval: int) -> str` — возвращает URL готового аудио (вокал+музыка).

Отличие от `generate_music_suno`: `customMode: True`, `instrumental: False`, передаёт `prompt=lyrics`, `style`, `title`. Остальной polling record-info идентичен.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_song_job.py
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.agents.content.factory import media_clients as mc


def test_generate_song_suno_custom_mode_body():
    """generate_song_suno шлёт customMode=True, instrumental=False, lyrics/style/title."""
    captured = {}

    class _Resp:
        def raise_for_status(self): pass
        def json(self):
            return {"data": {"taskId": "t1"}}

    class _RecResp:
        def raise_for_status(self): pass
        def json(self):
            return {"data": {"status": "SUCCESS",
                             "response": {"sunoData": [{"audioUrl": "http://x/a.mp3"}]}}}

    class _Client:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, json=None):
            captured["body"] = json
            return _Resp()
        async def get(self, url, params=None):
            return _RecResp()

    with patch.object(mc, "_client", lambda: _Client()):
        url = asyncio.run(mc.generate_song_suno(
            lyrics="[verse] привет", style="pop, energetic", title="ДР",
            callback_url="http://cb", model="V4", max_wait=5, poll_interval=0))
    assert url == "http://x/a.mp3"
    assert captured["body"]["customMode"] is True
    assert captured["body"]["instrumental"] is False
    assert captured["body"]["prompt"] == "[verse] привет"
    assert captured["body"]["style"] == "pop, energetic"
    assert captured["body"]["title"] == "ДР"
```

- [ ] **Step 2: Запустить тест — убедиться, что падает**

Run: `python -m pytest tests/test_song_job.py::test_generate_song_suno_custom_mode_body -v`
Expected: FAIL — `AttributeError: module ... has no attribute 'generate_song_suno'`

- [ ] **Step 3: Добавить константу в media_config.py**

В `backend/agents/content/factory/media_config.py` рядом с `MUSIC_MAX_WAIT = 180`:

```python
SONG_MAX_WAIT = int(os.environ.get("FACTORY_SONG_MAX_WAIT", "240"))  # песня с вокалом дольше инструментала
SONG_POLL = 5
```

- [ ] **Step 4: Реализовать generate_song_suno**

В `backend/agents/content/factory/media_clients.py` сразу после `generate_music_suno` (скопировать polling-цикл, изменить body):

```python
async def generate_song_suno(
    *, lyrics: str, style: str, title: str,
    callback_url: str, model: str, max_wait: int, poll_interval: int,
) -> str:
    """Генерит песню с вокалом+текстом через Suno custom-mode (/api/v1/generate).

    В отличие от generate_music_suno (инструментал), передаёт готовый текст песни
    как prompt при customMode=True + style/title, чтобы Suno спел заданные слова.

    Args:
        lyrics: текст песни с тегами усиления ([verse]/[chorus]/...).
        style: стилевые теги под жанр (например "pop, energetic, russian").
        title: заголовок трека (из события).
        callback_url: обязательная заглушка callBackUrl (без неё 422).
        model: версия Suno (например "V4").
        max_wait: максимум секунд ожидания.
        poll_interval: пауза между опросами.

    Returns:
        URL готового аудио (sunoData[0].audioUrl).

    Raises:
        MediaClientError: задача упала, таймаут, сетевой сбой, кривой ответ.
    """
    body = {"prompt": lyrics, "customMode": True, "instrumental": False,
            "style": style, "title": title, "model": model,
            "callBackUrl": callback_url}
    try:
        async with _client() as c:
            r = await c.post(SUNO_GENERATE_URL, json=body)
            r.raise_for_status()
            task_id = ((r.json() or {}).get("data") or {}).get("taskId")
            if not task_id:
                raise MediaClientError(f"song no taskId: {r.text[:200]}")
            start = time.monotonic()
            while True:
                if time.monotonic() - start > max_wait:
                    raise MediaClientError(f"song {task_id} timeout {max_wait}s")
                rr = await c.get(SUNO_RECORD_URL, params={"taskId": task_id})
                rr.raise_for_status()
                data = (rr.json() or {}).get("data") or {}
                status = data.get("status")
                items = ((data.get("response") or {}).get("sunoData") or [])
                if items and items[0].get("audioUrl"):
                    return items[0]["audioUrl"]
                if status in ("FAILED", "CREATE_TASK_FAILED", "SENSITIVE_WORD_ERROR"):
                    raise MediaClientError(f"song {task_id} status={status}")
                await asyncio.sleep(poll_interval)
    except MediaClientError:
        raise
    except Exception as e:  # noqa: BLE001
        raise MediaClientError(f"song suno failed: {e}") from e
```

Проверь вверху `media_clients.py` наличие `import asyncio`, `import time` — если чего-то нет, добавь.

- [ ] **Step 5: Запустить тест — PASS**

Run: `python -m pytest tests/test_song_job.py::test_generate_song_suno_custom_mode_body -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add tests/test_song_job.py backend/agents/content/factory/media_clients.py backend/agents/content/factory/media_config.py
git commit -m "feat(studio): generate_song_suno — Suno custom-mode (вокал+текст) для песни"
```

---

## Task 2: Жанр→стиль-теги + промпт song_agent

**Files:**
- Create: `backend/agents/content/factory/song_prompts.py`
- Modify: `backend/agents/content/factory/media_config.py`
- Test: `tests/test_song_agent.py`

**Interfaces:**
- Produces: `GENRE_STYLES: dict[str, str]` (в media_config) — жанр → строка стиль-тегов Suno.
- Produces: `build_song_prompt(payload: dict) -> str` (в song_prompts) — из данных события собирает промпт для LLM, инструктирующий вернуть текст с тегами усиления.

`payload` ключи: `event` (str), `heroes` (list[dict{name,surname,bio}]), `guests` (list[dict{name}]), `theme` (str), `genre` (str).

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_song_agent.py
from backend.agents.content.factory.song_prompts import build_song_prompt
from backend.agents.content.factory import media_config as mc


def test_genre_styles_cover_all_genres():
    for g in ("club", "rap", "rnb", "rock", "pop", "chanson"):
        assert g in mc.GENRE_STYLES and mc.GENRE_STYLES[g]


def test_build_song_prompt_includes_hero_bio_and_tag_instruction():
    payload = {
        "event": "день рождения",
        "heroes": [{"name": "Анна", "surname": "", "bio": "любит горы и кофе"}],
        "guests": [{"name": "Пётр"}],
        "theme": "пожелать счастья",
        "genre": "pop",
    }
    prompt = build_song_prompt(payload)
    assert "Анна" in prompt
    assert "любит горы и кофе" in prompt          # био доходит до промпта
    assert "день рождения" in prompt
    assert "[chorus]" in prompt or "теги" in prompt.lower()  # инструкция про теги усиления
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_song_agent.py -v`
Expected: FAIL — `ModuleNotFoundError: song_prompts`

- [ ] **Step 3: Добавить GENRE_STYLES в media_config.py**

```python
# Жанр (из UI) → стилевые теги Suno custom-mode. Значения выверить probe'ом.
GENRE_STYLES: dict[str, str] = {
    "club":    "club, EDM, four-on-the-floor, energetic, russian vocals",
    "rap":     "hip-hop, rap, boom bap, rhythmic, russian vocals",
    "rnb":     "r&b, smooth, soulful, groovy, russian vocals",
    "rock":    "rock, electric guitar, driving drums, anthemic, russian vocals",
    "pop":     "pop, catchy, upbeat, polished, russian vocals",
    "chanson": "russian chanson, acoustic guitar, heartfelt, russian vocals",
}
GENRE_STYLE_FALLBACK = "pop, upbeat, russian vocals"
```

- [ ] **Step 4: Создать song_prompts.py**

```python
"""Промпт song_agent: данные события → текст песни с тегами усиления.

build_song_prompt — чистая функция, собирает инструкцию для LLM. Требует от
модели вернуть текст с СТРУКТУРНЫМИ тегами Suno ([intro]/[verse]/[chorus]/
[bridge]/[drop]/[outro]) и вплести персональные детали героев из био.
"""
from __future__ import annotations


def build_song_prompt(payload: dict) -> str:
    """Строит промпт для генерации текста песни.

    Args:
        payload: {event, heroes:[{name,surname,bio}], guests:[{name}],
            theme, genre}.

    Returns:
        Готовый текстовый промпт для LLM.
    """
    heroes = payload.get("heroes") or []
    guests = payload.get("guests") or []
    hero_lines = "\n".join(
        f"- {h.get('name','')} {h.get('surname','')}".strip()
        + (f": {h['bio']}" if h.get("bio") else "")
        for h in heroes
    ) or "- (герои не указаны)"
    guest_names = ", ".join(g.get("name", "") for g in guests) or "(гостей нет)"
    return (
        "Ты — автор песен. Напиши текст песни на русском под событие.\n"
        f"Событие: {payload.get('event','')}\n"
        f"Жанр: {payload.get('genre','')}\n"
        f"Тема/пожелание: {payload.get('theme','')}\n"
        f"Герои (вплети их черты в текст — сделай песню личной):\n{hero_lines}\n"
        f"Гости (можно упомянуть): {guest_names}\n\n"
        "ОБЯЗАТЕЛЬНО расставь СТРУКТУРНЫЕ теги усиления Suno для мощного трека: "
        "[intro], [verse], [chorus], [bridge], [drop], [outro]. "
        "Верни ТОЛЬКО текст песни с тегами, без пояснений."
    )
```

- [ ] **Step 5: Запустить — PASS**

Run: `python -m pytest tests/test_song_agent.py -v`
Expected: PASS (оба теста)

- [ ] **Step 6: Commit**

```bash
git add tests/test_song_agent.py backend/agents/content/factory/song_prompts.py backend/agents/content/factory/media_config.py
git commit -m "feat(studio): промпт song_agent (био героев + теги усиления) + GENRE_STYLES"
```

---

## Task 3: LangGraph-узел song_lyrics_node

**Files:**
- Create: `backend/agents/content/factory/song_agent.py`
- Test: `tests/test_song_agent.py` (дополнить)

**Interfaces:**
- Consumes: `build_song_prompt` (Task 2), `router` (LLM-роутер, инъекция как в `generate_text_node`).
- Produces: `async def song_lyrics_node(payload: dict, *, router) -> dict` — возвращает `{"lyrics": str}`.

Образец вызова LLM — `generate_text_node` в `backend/agents/content/nodes.py:44`. Использует `router` для вызова чата.

- [ ] **Step 1: Написать падающий тест**

```python
# добавить в tests/test_song_agent.py
import asyncio
from unittest.mock import AsyncMock

from backend.agents.content.factory.song_agent import song_lyrics_node


def test_song_lyrics_node_returns_lyrics():
    fake_router = AsyncMock()
    fake_router.ainvoke = AsyncMock(return_value="[verse] Анна\n[chorus] с днём рождения")
    payload = {"event": "день рождения", "heroes": [{"name": "Анна", "bio": "горы"}],
               "guests": [], "theme": "счастья", "genre": "pop"}
    out = asyncio.run(song_lyrics_node(payload, router=fake_router))
    assert "lyrics" in out and "[chorus]" in out["lyrics"]
```

- [ ] **Step 2: Проверить реальный контракт router**

Run: `grep -n "router.ainvoke\|await router\|def ainvoke\|async def ainvoke\|\.invoke\|generate_text_node" backend/agents/content/nodes.py backend/core/llm_router.py | head -20`
Прочитай, КАК именно `generate_text_node` вызывает `router`. Если метод не `ainvoke`, а иной (напр. `router.achat(messages)`), подгони и тест (Step 1), и реализацию (Step 3) под реальный контракт. Expected: увидеть точную сигнатуру вызова LLM.

- [ ] **Step 3: Реализовать song_lyrics_node**

Подгони вызов под реальный контракт из Step 2. Ориентир (если router вызывается как в generate_text_node):

```python
"""LangGraph-узел генерации текста песни через LLM-роутер фабрики."""
from __future__ import annotations

from loguru import logger

from backend.agents.content.factory.song_prompts import build_song_prompt


async def song_lyrics_node(payload: dict, *, router) -> dict:
    """Генерит текст песни с тегами усиления из данных события.

    Args:
        payload: {event, heroes, guests, theme, genre}.
        router: LLM-роутер фабрики (как в generate_text_node).

    Returns:
        {"lyrics": str} — текст песни с тегами.

    Raises:
        LLMChainExhaustedError: LLM недоступен (пробрасывается наверх).
    """
    prompt = build_song_prompt(payload)
    logger.info("song_agent: генерю текст, жанр={}", payload.get("genre"))
    text = await router.ainvoke(prompt)   # ← подгони под реальный контракт (Step 2)
    return {"lyrics": (text or "").strip()}
```

- [ ] **Step 4: Запустить — PASS**

Run: `python -m pytest tests/test_song_agent.py -v`
Expected: PASS (все тесты файла)

- [ ] **Step 5: Commit**

```bash
git add tests/test_song_agent.py backend/agents/content/factory/song_agent.py
git commit -m "feat(studio): song_lyrics_node — LLM-узел генерации текста песни"
```

---

## Task 4: Модели SongDraft + SongJob и миграция

**Files:**
- Modify: `backend/db/models.py`
- Create: `alembic/versions/20260715_1600_song_drafts_jobs.py`
- Test: `tests/test_studio_api.py`

**Interfaces:**
- Produces: `SongDraft` (таблица `song_drafts`) и `SongJob` (таблица `song_jobs`) — SQLAlchemy-модели.

`SongDraft` поля: `id` (UUID PK), `created_at`, `event` (String), `genre` (String), `theme` (Text nullable), `theme_audio_path` (Text nullable — mp3 голосового пожелания темы), `heroes` (JSONB — [{name,surname,bio}]), `guests` (JSONB — [{name,audio_path,transcript}]), `lyrics` (Text nullable), `track_path` (Text nullable — итоговый mp3), `status` (String, default "draft").

`SongJob` поля (образец `ProduceJob`): `id` (UUID PK), `status` (String16: running/done/failed), `draft_id` (UUID FK→song_drafts, SET NULL), `stage` (String32 nullable — текущая стадия для SSE), `started_at`, `last_seen_at`, `finished_at` (nullable), `error_msg` (String512 nullable), `track_path` (String512 nullable).

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_studio_api.py
import uuid
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import SongDraft, SongJob
from backend.db.session import Base


def _mem_session():
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    from backend.db import session as sm
    return sm.sessionmaker(bind=engine, expire_on_commit=False)()


def test_song_draft_and_job_persist():
    s = _mem_session()
    d = SongDraft(event="день рождения", genre="pop",
                  heroes=[{"name": "Анна", "surname": "", "bio": "горы"}],
                  guests=[{"name": "Пётр", "audio_path": "/m/p.mp3", "transcript": "ура"}])
    s.add(d); s.commit()
    assert d.id and d.status == "draft"
    j = SongJob(status="running", draft_id=d.id, stage="lyrics")
    s.add(j); s.commit()
    assert j.id and j.status == "running"
```

- [ ] **Step 2: Запустить — падает**

Run: `python -m pytest tests/test_studio_api.py::test_song_draft_and_job_persist -v`
Expected: FAIL — `ImportError: cannot import name 'SongDraft'`

- [ ] **Step 3: Добавить модели в models.py**

В конец `backend/db/models.py` (следуй стилю `ContentDraft`/`ProduceJob`):

```python
class SongDraft(Base):
    """Черновик песни Studio — источник истины для дашборда клипа."""

    __tablename__ = "song_drafts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    event: Mapped[str] = mapped_column(String(64), nullable=False)
    genre: Mapped[str] = mapped_column(String(32), nullable=False)
    theme: Mapped[str | None] = mapped_column(Text)
    theme_audio_path: Mapped[str | None] = mapped_column(Text)
    heroes: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    guests: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    lyrics: Mapped[str | None] = mapped_column(Text)
    track_path: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="draft")


class SongJob(Base):
    """Один запуск Suno-генерации песни — статус, стадия, heartbeat.

    Зеркалит ProduceJob. stage обновляется работником для SSE-прогресса;
    sanation на старте FastAPI закрывает зависшие running-job'ы.
    """

    __tablename__ = "song_jobs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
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
    track_path: Mapped[str | None] = mapped_column(String(512))
```

- [ ] **Step 4: Запустить — PASS**

Run: `python -m pytest tests/test_studio_api.py::test_song_draft_and_job_persist -v`
Expected: PASS

- [ ] **Step 5: Создать Alembic-миграцию**

Run: `python -m alembic revision -m "song_drafts_jobs"` — затем в свежесозданном файле пропиши `upgrade()`/`downgrade()`, создающие обе таблицы (посмотри образец в `alembic/versions/20260714_1510_storyboard_providers.py` на синтаксис `op.create_table`/`postgresql.JSONB`/`sa.func.gen_random_uuid()`). Переименуй файл в `20260715_1600_song_drafts_jobs.py` для порядка (как соседние).

- [ ] **Step 6: Проверить миграцию офлайн**

Run: `python -m alembic upgrade head --sql 2>&1 | grep -iE "song_drafts|song_jobs|CREATE TABLE" | head`
Expected: увидеть `CREATE TABLE song_drafts` и `CREATE TABLE song_jobs` в SQL.

- [ ] **Step 7: Commit**

```bash
git add tests/test_studio_api.py backend/db/models.py alembic/versions/20260715_1600_song_drafts_jobs.py
git commit -m "feat(studio): модели SongDraft/SongJob + миграция"
```

---

## Task 5: Фоновый song-job (работник Suno + summarize)

**Files:**
- Create: `backend/agents/content/factory/song_job.py`
- Test: `tests/test_song_job.py` (дополнить)

**Interfaces:**
- Consumes: `generate_song_suno` (Task 1), `GENRE_STYLES`/`GENRE_STYLE_FALLBACK`/`SONG_MAX_WAIT`/`SONG_POLL`/`SUNO_MODEL`/`SUNO_CALLBACK_URL` (media_config), `SongDraft`/`SongJob` (Task 4), `get_session` (образец в produce_job).
- Produces:
  - `def create_song_job(draft_id: str, *, session_factory=get_session) -> str` — создаёт running-job, возвращает job_id.
  - `async def run_song_job(job_id: str, draft_id: str, *, session_factory=get_session) -> None` — работник: качает трек через Suno, скачивает mp3 в media, пишет `track_path` в draft+job, статус done/failed, стадии в `stage`.
  - `def _download_track(url: str) -> str` — качает mp3 в media-volume, возвращает путь (переиспользуй существующий загрузчик из фабрики, если есть — проверь `media_clients`/`media_nodes` на `download` с `DOWNLOAD_UA`).

- [ ] **Step 1: Написать падающий тест (жизненный цикл job)**

```python
# добавить в tests/test_song_job.py
import asyncio
from unittest.mock import patch
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import SongDraft, SongJob
from backend.db.session import Base


def _factory():
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    from backend.db import session as sm
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    return Session_


def test_song_job_lifecycle_done():
    from backend.agents.content.factory import song_job as sj
    Session_ = _factory()

    def fac():
        return Session_()

    s = fac()
    d = SongDraft(event="ДР", genre="pop", lyrics="[verse] x",
                  heroes=[], guests=[])
    s.add(d); s.commit()
    draft_id = str(d.id)

    jid = sj.create_song_job(draft_id, session_factory=fac)
    with patch.object(sj, "generate_song_suno",
                      side_effect=lambda **k: _aret("http://x/a.mp3")), \
         patch.object(sj, "_download_track", return_value="/media/song/a.mp3"):
        asyncio.run(sj.run_song_job(jid, draft_id, session_factory=fac))

    s2 = fac()
    job = s2.get(SongJob, __import__("uuid").UUID(jid))
    assert job.status == "done"
    assert job.track_path == "/media/song/a.mp3"
    draft = s2.get(SongDraft, __import__("uuid").UUID(draft_id))
    assert draft.track_path == "/media/song/a.mp3"


async def _aret(v):
    return v
```

- [ ] **Step 2: Запустить — падает**

Run: `python -m pytest tests/test_song_job.py::test_song_job_lifecycle_done -v`
Expected: FAIL — `ModuleNotFoundError: song_job`

- [ ] **Step 3: Проверить существующий загрузчик mp3**

Run: `grep -rn "def download\|DOWNLOAD_UA\|httpx.*get.*url\|def _download" backend/agents/content/factory/media_clients.py backend/agents/content/factory/media_nodes.py | head`
Expected: найти готовую функцию скачивания с `DOWNLOAD_UA`. Если есть — переиспользуй её в `_download_track`; если нет — напиши минимальный httpx-загрузчик с заголовком `User-Agent: cfg.DOWNLOAD_UA` в каталог media (путь media бери из того же места, что фабрика — проверь `media_config`/`media_nodes` на переменную каталога).

- [ ] **Step 4: Реализовать song_job.py**

```python
"""Фоновый song-job Studio: Suno custom-mode + скачивание трека.

create_song_job — заводит running-job. run_song_job — работник для
BackgroundTasks: генерит песню через Suno, качает mp3, пишет track_path в
draft и job, ставит статус/стадии. Graceful: сбой Suno → status=failed,
текст песни в draft.lyrics НЕ теряется.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from loguru import logger
from sqlalchemy import update

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.media_clients import (
    MediaClientError, generate_song_suno,
)
from backend.db.models import SongDraft, SongJob
from backend.db.session import get_session


def _download_track(url: str) -> str:
    """Качает готовый mp3 песни в media-volume, возвращает путь.

    Args:
        url: audioUrl от Suno.

    Returns:
        Локальный путь к скачанному mp3.
    """
    # ← реализация по Step 3 (переиспользуй загрузчик фабрики с DOWNLOAD_UA)
    ...


def create_song_job(draft_id: str, *, session_factory=get_session) -> str:
    """Создаёт running song-job, возвращает job_id."""
    jid = uuid.uuid4()
    with session_factory() as s:
        s.add(SongJob(id=jid, status="running",
                      draft_id=uuid.UUID(draft_id), stage="queued"))
        s.commit()
    return str(jid)


def _set_stage(session_factory, jid: uuid.UUID, stage: str) -> None:
    with session_factory() as s:
        s.execute(update(SongJob).where(SongJob.id == jid)
                  .values(stage=stage, last_seen_at=datetime.now(timezone.utc)))
        s.commit()


async def run_song_job(job_id: str, draft_id: str, *,
                       session_factory=get_session) -> None:
    """Работник: Suno-песня → mp3 → track_path в draft+job. Graceful."""
    jid, did = uuid.UUID(job_id), uuid.UUID(draft_id)
    with session_factory() as s:
        draft = s.get(SongDraft, did)
        lyrics = draft.lyrics or ""
        genre = draft.genre
        event = draft.event
    style = cfg.GENRE_STYLES.get(genre, cfg.GENRE_STYLE_FALLBACK)
    try:
        _set_stage(session_factory, jid, "suno")
        url = await generate_song_suno(
            lyrics=lyrics, style=style, title=event,
            callback_url=cfg.SUNO_CALLBACK_URL, model=cfg.SUNO_MODEL,
            max_wait=cfg.SONG_MAX_WAIT, poll_interval=cfg.SONG_POLL)
        _set_stage(session_factory, jid, "download")
        path = _download_track(url)
        with session_factory() as s:
            s.execute(update(SongDraft).where(SongDraft.id == did)
                      .values(track_path=path))
            s.execute(update(SongJob).where(SongJob.id == jid)
                      .values(status="done", stage="done", track_path=path,
                              finished_at=datetime.now(timezone.utc)))
            s.commit()
        logger.info("song_job {} done: {}", job_id, path)
    except (MediaClientError, Exception) as e:  # noqa: BLE001
        logger.warning("song_job {} failed: {}", job_id, e)
        with session_factory() as s:
            s.execute(update(SongJob).where(SongJob.id == jid)
                      .values(status="failed", stage="failed",
                              error_msg=str(e)[:512],
                              finished_at=datetime.now(timezone.utc)))
            s.commit()
```

Заполни `_download_track` по Step 3.

- [ ] **Step 5: Запустить — PASS**

Run: `python -m pytest tests/test_song_job.py -v`
Expected: PASS (все тесты файла)

- [ ] **Step 6: Commit**

```bash
git add tests/test_song_job.py backend/agents/content/factory/song_job.py
git commit -m "feat(studio): фоновый song_job — Suno custom-mode + скачивание трека"
```

---

## Task 6: API-роутер /studio (lyrics, generate, get draft, stt)

**Files:**
- Create: `backend/api/studio.py`
- Modify: `backend/main.py`
- Test: `tests/test_studio_api.py` (дополнить)

**Interfaces:**
- Consumes: `song_lyrics_node` (Task 3), `create_song_job`/`run_song_job` (Task 5), `transcribe` (stt_client), `SongDraft`/`SongJob` (Task 4), `default_router`+`LLMChainExhaustedError` (как в content.py).
- Produces эндпоинты:
  - `POST /studio/song/lyrics` — body {event, heroes, guests, theme, genre} → создаёт SongDraft, генерит lyrics, возвращает {draft_id, lyrics}.
  - `POST /studio/song/{draft_id}/generate` — обновляет lyrics (если правили вручную), запускает `run_song_job` через BackgroundTasks, возвращает {job_id}.
  - `GET /studio/song/{draft_id}` — возвращает черновик (для дашборда клипа).
  - `POST /studio/stt` — multipart mp3 → сохраняет файл + `transcribe`, возвращает {audio_path, transcript}.

- [ ] **Step 1: Написать падающий тест (lyrics + get)**

```python
# добавить в tests/test_studio_api.py
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient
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


def test_post_lyrics_creates_draft_and_returns_text(client):
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "[chorus] ура"})):
        r = client.post("/studio/song/lyrics", json={
            "event": "ДР", "heroes": [{"name": "Анна", "bio": "горы"}],
            "guests": [], "theme": "счастья", "genre": "pop"})
    assert r.status_code == 200
    body = r.json()
    assert body["draft_id"] and "[chorus]" in body["lyrics"]

    r2 = client.get(f"/studio/song/{body['draft_id']}")
    assert r2.status_code == 200 and r2.json()["genre"] == "pop"
```

> Убедись, что `import pytest`, `create_engine`, `StaticPool`, `Base` уже импортированы в файле (из Task 4) — если нет, добавь.

- [ ] **Step 2: Запустить — падает**

Run: `python -m pytest tests/test_studio_api.py::test_post_lyrics_creates_draft_and_returns_text -v`
Expected: FAIL — 404 (роутера ещё нет)

- [ ] **Step 3: Создать studio.py**

```python
"""API дашборда песни Studio (тонкий слой над song_agent/song_job/stt)."""
from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import (APIRouter, BackgroundTasks, Depends, File, HTTPException,
                     UploadFile)
from loguru import logger
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.song_agent import song_lyrics_node
from backend.agents.content.factory.song_job import create_song_job, run_song_job
from backend.agents.content.factory.stt_client import transcribe
from backend.core.llm_router import LLMChainExhaustedError, router as default_router
from backend.db.models import SongDraft
from backend.db.session import get_db

router = APIRouter(prefix="/studio", tags=["studio"])


class Hero(BaseModel):
    name: str
    surname: str = ""
    bio: str = ""


class Guest(BaseModel):
    name: str
    audio_path: str | None = None
    transcript: str | None = None


class LyricsIn(BaseModel):
    event: str
    heroes: list[Hero]
    guests: list[Guest] = []
    theme: str = ""
    genre: str


class LyricsOut(BaseModel):
    draft_id: str
    lyrics: str


@router.post("/song/lyrics", response_model=LyricsOut)
async def create_lyrics(body: LyricsIn, db: Session = Depends(get_db)) -> LyricsOut:
    """Создаёт черновик песни и генерит текст с тегами."""
    payload = body.model_dump()
    try:
        out = await song_lyrics_node(payload, router=default_router)
    except LLMChainExhaustedError as e:
        logger.warning("studio lyrics LLM down: {}", e)
        raise HTTPException(status_code=503, detail="LLM недоступен, попробуйте позже")
    draft = SongDraft(
        event=body.event, genre=body.genre, theme=body.theme,
        heroes=[h.model_dump() for h in body.heroes],
        guests=[g.model_dump() for g in body.guests],
        lyrics=out["lyrics"])
    db.add(draft); db.commit()
    return LyricsOut(draft_id=str(draft.id), lyrics=out["lyrics"])


class GenerateIn(BaseModel):
    lyrics: str | None = None  # правленый вручную текст (опц.)


@router.post("/song/{draft_id}/generate")
async def generate_track(draft_id: str, body: GenerateIn,
                         bg: BackgroundTasks,
                         db: Session = Depends(get_db)) -> dict:
    """Запускает фоновую Suno-генерацию трека, возвращает job_id."""
    try:
        did = uuid.UUID(draft_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Черновик не найден")
    draft = db.get(SongDraft, did)
    if draft is None:
        raise HTTPException(status_code=404, detail="Черновик не найден")
    if body.lyrics is not None:
        draft.lyrics = body.lyrics
        db.commit()
    job_id = create_song_job(draft_id)
    bg.add_task(run_song_job, job_id, draft_id)
    return {"job_id": job_id}


@router.get("/song/{draft_id}")
async def get_draft(draft_id: str, db: Session = Depends(get_db)) -> dict:
    """Возвращает черновик песни (для дашборда клипа)."""
    try:
        did = uuid.UUID(draft_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Черновик не найден")
    d = db.get(SongDraft, did)
    if d is None:
        raise HTTPException(status_code=404, detail="Черновик не найден")
    return {"draft_id": str(d.id), "event": d.event, "genre": d.genre,
            "theme": d.theme, "heroes": d.heroes, "guests": d.guests,
            "lyrics": d.lyrics, "track_path": d.track_path, "status": d.status}


class SttOut(BaseModel):
    audio_path: str
    transcript: str | None


@router.post("/stt", response_model=SttOut)
async def stt(file: UploadFile = File(...)) -> SttOut:
    """Сохраняет mp3 + распознаёт речь. При сбое STT transcript=None."""
    media_dir = Path(cfg.MEDIA_DIR) / "song_voice"   # ← сверь имя MEDIA_DIR по Step 5
    media_dir.mkdir(parents=True, exist_ok=True)
    fname = f"{uuid.uuid4()}.mp3"
    path = media_dir / fname
    path.write_bytes(await file.read())
    text = transcribe(str(path))
    return SttOut(audio_path=str(path), transcript=text)
```

- [ ] **Step 4: Подключить роутер в main.py**

В `backend/main.py`: добавь `from backend.api.studio import router as studio_router` рядом с прочими импортами api и `app.include_router(studio_router)` рядом с прочими include.

- [ ] **Step 5: Сверить MEDIA_DIR**

Run: `grep -rn "MEDIA_DIR\|media_dir\|MEDIA_ROOT\|/media" backend/agents/content/factory/media_config.py backend/agents/content/factory/media_nodes.py | head`
Expected: найти реальное имя переменной каталога media. Подставь его в `stt()` вместо `cfg.MEDIA_DIR`, если имя иное.

- [ ] **Step 6: Запустить — PASS**

Run: `python -m pytest tests/test_studio_api.py -v`
Expected: PASS (все тесты)

- [ ] **Step 7: Commit**

```bash
git add tests/test_studio_api.py backend/api/studio.py backend/main.py
git commit -m "feat(studio): API /studio — lyrics, generate, get draft, stt"
```

---

## Task 7: SSE-прогресс генерации + санация зависших job

**Files:**
- Modify: `backend/api/studio.py`
- Modify: `backend/main.py` (санация на старте, по образцу produce_jobs)
- Test: `tests/test_studio_api.py` (дополнить)

**Interfaces:**
- Consumes: `SongJob` (Task 4).
- Produces: `GET /studio/song/{draft_id}/events` — SSE поток `{stage, status}` до терминального статуса.

- [ ] **Step 1: Проверить, как фабрика делает санацию зависших produce-job на старте**

Run: `grep -rn "sanation\|last_seen_at\|running.*update\|startup" backend/main.py backend/agents/content/factory/produce_job.py | head`
Expected: увидеть паттерн закрытия running-job на старте FastAPI. Повторишь его для `song_jobs` в Step 4.

- [ ] **Step 2: Написать падающий тест (SSE отдаёт стадию)**

```python
# добавить в tests/test_studio_api.py
from backend.db.models import SongJob, SongDraft

def test_events_stream_reports_stage(client, monkeypatch):
    # создаём draft+job напрямую в той же БД, что у client
    from backend.db import session as sm
    s = sm.SessionLocal()
    d = SongDraft(event="ДР", genre="pop", heroes=[], guests=[]); s.add(d); s.commit()
    j = SongJob(status="done", draft_id=d.id, stage="done", track_path="/m/a.mp3")
    s.add(j); s.commit()
    r = client.get(f"/studio/song/{d.id}/events")
    assert r.status_code == 200
    assert "done" in r.text     # терминальный статус попал в поток
```

- [ ] **Step 3: Запустить — падает**

Run: `python -m pytest tests/test_studio_api.py::test_events_stream_reports_stage -v`
Expected: FAIL — 404

- [ ] **Step 4: Реализовать SSE-эндпоинт**

Добавь в `backend/api/studio.py` (импортируй `from fastapi.responses import StreamingResponse`, `import asyncio`, `import json`, `from sqlalchemy import select`, `from backend.db.models import SongJob`):

```python
@router.get("/song/{draft_id}/events")
async def song_events(draft_id: str, db: Session = Depends(get_db)):
    """SSE-прогресс генерации песни по стадиям до терминального статуса."""
    try:
        did = uuid.UUID(draft_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Не найдено")

    async def gen():
        for _ in range(600):   # ~максимум ожидания, шаг 1с
            job = db.execute(
                select(SongJob).where(SongJob.draft_id == did)
                .order_by(SongJob.started_at.desc())).scalars().first()
            if job is None:
                yield f"data: {json.dumps({'stage': 'queued', 'status': 'running'})}\n\n"
            else:
                yield (f"data: {json.dumps({'stage': job.stage, "
                       f"'status': job.status})}\n\n")
                if job.status in ("done", "failed"):
                    return
            await asyncio.sleep(1)

    return StreamingResponse(gen(), media_type="text/event-stream")
```

- [ ] **Step 5: Добавить санацию зависших song-job на старте**

В `backend/main.py`, в том же startup-обработчике, где санируются produce_jobs (по Step 1), добавь закрытие зависших `song_jobs` (running с устаревшим `last_seen_at` → failed). Следуй ровно тому же паттерну, что для produce_jobs.

- [ ] **Step 6: Запустить — PASS**

Run: `python -m pytest tests/test_studio_api.py -v`
Expected: PASS (все тесты)

- [ ] **Step 7: Полный прогон studio+song сьюта**

Run: `python -m pytest tests/test_song_agent.py tests/test_song_job.py tests/test_studio_api.py -v`
Expected: PASS (все)

- [ ] **Step 8: Commit**

```bash
git add tests/test_studio_api.py backend/api/studio.py backend/main.py
git commit -m "feat(studio): SSE-прогресс генерации песни + санация зависших song_jobs"
```

---

## Task 8: Валидация ввода + регрессия

**Files:**
- Modify: `backend/api/studio.py`
- Test: `tests/test_studio_api.py` (дополнить)

**Interfaces:** без новых — добавляем валидацию в существующие эндпоинты.

- [ ] **Step 1: Написать падающие тесты валидации**

```python
# добавить в tests/test_studio_api.py
def test_lyrics_requires_event_and_genre_and_hero(client):
    # пустой event → 422
    r = client.post("/studio/song/lyrics", json={
        "event": "", "heroes": [{"name": "Анна"}], "genre": "pop"})
    assert r.status_code == 422
    # нет героев → 422
    r2 = client.post("/studio/song/lyrics", json={
        "event": "ДР", "heroes": [], "genre": "pop"})
    assert r2.status_code == 422
```

- [ ] **Step 2: Запустить — падает**

Run: `python -m pytest tests/test_studio_api.py::test_lyrics_requires_event_and_genre_and_hero -v`
Expected: FAIL (сейчас пустой event/heroes проходит)

- [ ] **Step 3: Добавить валидаторы в LyricsIn**

В `backend/api/studio.py`, в `LyricsIn` (импортируй `from pydantic import field_validator, Field`):

```python
class LyricsIn(BaseModel):
    event: str = Field(min_length=1)
    heroes: list[Hero] = Field(min_length=1)
    guests: list[Guest] = []
    theme: str = ""
    genre: str = Field(min_length=1)

    @field_validator("heroes")
    @classmethod
    def _heroes_named(cls, v: list[Hero]) -> list[Hero]:
        if not any(h.name.strip() for h in v):
            raise ValueError("хотя бы один герой с непустым именем")
        return v
```

- [ ] **Step 4: Запустить — PASS**

Run: `python -m pytest tests/test_studio_api.py::test_lyrics_requires_event_and_genre_and_hero -v`
Expected: PASS

- [ ] **Step 5: Полная регрессия проекта**

Run: `python -m pytest tests/ -q 2>&1 | tail -8`
Expected: прежние 2 известных красных `reengage`-теста + все новые studio/song зелёные. Никаких НОВЫХ падений.

- [ ] **Step 6: Commit**

```bash
git add tests/test_studio_api.py backend/api/studio.py
git commit -m "feat(studio): валидация ввода песни (event/genre/герой обязательны)"
```

---

## Self-Review (выполнено при написании плана)

**Spec coverage:**
- §4.1 Событие, §4.2 Герои+био → Task 2 (промпт вплетает bio), Task 4 (heroes JSONB), Task 8 (валидация).
- §4.3 Гости+голоса (хранение) → Task 4 (guests JSONB с audio_path/transcript), Task 6 (stt-эндпоинт).
- §4.4 Тема+жанр, голосовой ввод → Task 2 (GENRE_STYLES), Task 6 (stt).
- §4.5 Текст с тегами, редактируемый → Task 2/3 (теги), Task 6 (generate принимает правленый lyrics).
- §4.6 Suno mp3, прогресс, скачивание → Task 1 (custom-mode), Task 5 (job+download), Task 7 (SSE).
- §5 song_agent/song_jobs/song_drafts/эндпоинты → Tasks 3/4/5/6/7.
- §7 обработка ошибок → Task 3 (LLM 503), Task 5 (Suno fail graceful, lyrics не теряется), Task 6 (STT None).
- §8 тестирование → тесты в каждом Task.
- **Вне области (плана B — фронт):** экраны React-wizard, камера/микрофон UI, mp3-плеер, «Скачать mp3»-кнопка, «Записать клип»-переход. Это фронт, отдельный план.

**Placeholder scan:** `_download_track` и MEDIA_DIR помечены как «сверь по Step N» с конкретной командой grep и указанием, что подставить — это направленная разведка реального контракта, не placeholder. Контракт `router.ainvoke` в Task 3 явно требует сверки (Step 2) с fallback-инструкцией.

**Type consistency:** `generate_song_suno` (keyword-only) единообразна в Task 1/5. `song_lyrics_node(payload, *, router) -> {"lyrics"}` единообразна Task 3/6. `create_song_job -> str`, `run_song_job(job_id, draft_id)` — Task 5/6. Поля `SongDraft.track_path`/`SongJob.stage` — Task 4/5/6/7.

## Открытые пункты для реализатора (сверить с кодом, не гадать)
1. **Контракт LLM-роутера** (Task 3 Step 2) — `router.ainvoke` vs иной метод.
2. **Загрузчик mp3 с DOWNLOAD_UA** (Task 5 Step 3) — переиспользовать существующий.
3. **Имя переменной каталога media** (Task 6 Step 5).
4. **Паттерн санации running-job на старте** (Task 7 Step 1).
5. **Модель Suno и стиль-теги под жанр** — выверить probe'ом (как выверяли голоса фабрики), значения в GENRE_STYLES предварительные.
