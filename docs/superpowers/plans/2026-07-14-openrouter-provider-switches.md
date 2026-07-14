# OpenRouter Provider Switches Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Дать в панели Studio ручной выбор провайдера (KIE ↔ OpenRouter) независимо для кадров, немого видео и звука, чтобы при падении KIE-канала переключаться на OpenRouter.

**Architecture:** Новый async-клиент `OpenRouterMediaClient` реализует KIE-совместимый интерфейс `create_and_wait(model, input, max_wait, poll_interval) -> (url, task_id)`, поэтому 4 медиа-узла лишь выбирают клиента по флагу. Развилка голосов — в касте (`assign_voices`), не в узле. 4 флага текут UI → `ScriptsIn` → колонки `content_scripts` → воркер → `director` → колонки `storyboards` → `GeneratorState` → узлы.

**Tech Stack:** Python 3.12, FastAPI, LangGraph, SQLAlchemy + Alembic (PostgreSQL), httpx (async), Streamlit (UI), pytest, ffmpeg.

## Global Constraints

- Ветка/worktree: `feat/openrouter-providers` от `main`, worktree `.worktrees/openrouter-providers`. Все команды/коммиты оттуда. Мерж/деплой — Михаил (советник не коммитит мерж).
- Типизация (type hints) + Google-style docstrings обязательны (CLAUDE.md).
- Try-except вокруг всех сетевых вызовов; система не падает при недоступном стороннем API.
- `settings.openrouter_base_url` (CF-прокси) + `settings.openrouter_api_key` (Bearer) — уже в `.env`.
- НЕ трогать существующее `Storyboard.video_provider` (`veo|seedance|kling` — модель ВНУТРИ KIE). Новые поля — уровень платформы.
- Оба клиента возвращают кортеж `(url: str, task_id: str)` из `create_and_wait`.
- Дефолты флагов: `image_provider="kie"`, `video_provider_platform="kie"`, `audio_provider="kie"`, `video_model="wan-2.6"`.
- OpenRouter-модели: image `google/gemini-3.1-flash-lite-image`, video `alibaba/wan-2.6` / `bytedance/seedance-1-5-pro`, audio `openai/gpt-audio-mini`.
- Беречь KIE/OpenRouter-кредиты: E2E только после зелёных юнит-моков, smoke на 2 сценах + Seedance.
- Локальный backend на порту 8001 (8000 занят), локальный PG = `brew postgresql@16`.

---

## File Structure

**Создаём:**
- `backend/agents/content/factory/openrouter_media_client.py` — async-клиент, 3 медиа-пути под единым `create_and_wait`.
- `alembic/versions/20260714_1500_content_script_providers.py` — 4 колонки в `content_scripts`.
- `alembic/versions/20260714_1510_storyboard_providers.py` — 4 колонки в `storyboards`.
- `tests/test_openrouter_media_client.py` — юнит-тесты клиента на моках.
- `tests/test_provider_flags_flow.py` — протекание флагов UI→БД→стейт.

**Модифицируем:**
- `backend/agents/content/factory/media_config.py` — `OPENROUTER_VOICE_CAST`, `OPENROUTER_VOICE_FALLBACK`, `OPENROUTER_ASSISTANT_VOICE_ID`, OpenRouter-модели/тайминги.
- `backend/agents/content/factory/voice_casting.py` — `assign_voices(cast, *, provider="kie")`.
- `backend/agents/content/factory/production_nodes.py` — прокинуть `audio_provider` в `assign_voices`; 4 флага в бриф/persist.
- `backend/agents/content/factory/media_nodes.py` — выбор клиента по флагу в 3 узлах; ветка закадра OpenRouter; `load_storyboard_node` возвращает 4 поля.
- `backend/agents/content/factory/media_state.py` — 4 поля в `GeneratorState`.
- `backend/agents/content/factory/production_state.py` — 4 поля в `ProductionState`.
- `backend/agents/content/factory/production_graph.py` — `run(...)` принимает 4 флага.
- `backend/agents/content/factory/generator_graph.py` — инициализация 4 полей стейта.
- `backend/agents/content/factory/storyboard_repo.py` — `save_storyboard`/`load_approved` + 4 поля.
- `backend/agents/content/factory/produce_job.py` — читать 4 флага из `ContentScript`, прокинуть в `director`.
- `backend/db/models.py` — 4 колонки в `ContentScript` (815) и `Storyboard` (792).
- `backend/api/screenwriter.py` — `ScriptsIn` +4 поля; `create_scripts` сохраняет; `produce_job_status` +`final_video_url`.
- `frontend/screenwriter_app.py` — 3 селектора + под-селектор модели; кнопка «Скачать».

---

## Task 1: OpenRouter media constants

**Files:**
- Modify: `backend/agents/content/factory/media_config.py:40-62`
- Test: `tests/test_openrouter_media_client.py` (создаём файл, здесь только импорт-проверка констант)

**Interfaces:**
- Produces: `OPENROUTER_VOICE_CAST: dict[str, list[str]]`, `OPENROUTER_VOICE_FALLBACK: str`, `OPENROUTER_ASSISTANT_VOICE_ID: str`, `OPENROUTER_REF_MODEL: str`, `OPENROUTER_SCENE_FRAME_MODEL: str`, `OPENROUTER_VIDEO_MODELS: dict[str,str]`, `OPENROUTER_AUDIO_MODEL: str`, `OPENROUTER_VIDEO_MAX_WAIT: int`, `OPENROUTER_VIDEO_POLL: int`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_openrouter_media_client.py
from backend.agents.content.factory import media_config as cfg


def test_openrouter_voice_constants_exist():
    # те же ключи пол+возраст, что у KIE-каталога
    assert set(cfg.OPENROUTER_VOICE_CAST.keys()) == set(cfg.VOICE_CAST.keys())
    for pool in cfg.OPENROUTER_VOICE_CAST.values():
        assert pool and all(isinstance(v, str) for v in pool)
    assert cfg.OPENROUTER_VOICE_FALLBACK == "alloy"
    assert cfg.OPENROUTER_ASSISTANT_VOICE_ID == "onyx"


def test_openrouter_model_constants_exist():
    assert cfg.OPENROUTER_AUDIO_MODEL == "openai/gpt-audio-mini"
    assert cfg.OPENROUTER_VIDEO_MODELS["wan-2.6"] == "alibaba/wan-2.6"
    assert cfg.OPENROUTER_VIDEO_MODELS["seedance-1-5-pro"] == "bytedance/seedance-1-5-pro"
    assert cfg.OPENROUTER_REF_MODEL == "google/gemini-3.1-flash-lite-image"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_openrouter_media_client.py -v`
Expected: FAIL with `AttributeError: module ... has no attribute 'OPENROUTER_VOICE_CAST'`

- [ ] **Step 3: Add constants after `ASSISTANT_VOICE_ID` (media_config.py:62)**

```python
# --- OpenRouter-провайдер (альтернатива KIE) ---
# Голоса OpenAI (gpt-audio), сгруппированы как VOICE_CAST по f"{gender}_{age}".
OPENROUTER_VOICE_CAST: dict[str, list[str]] = {
    "female_young": ["nova", "shimmer"],
    "female_adult": ["nova"],
    "male_young":   ["echo", "onyx"],
    "male_adult":   ["onyx", "echo"],
    "female_child": ["shimmer"],
    "male_child":   ["echo"],
}
OPENROUTER_VOICE_FALLBACK = "alloy"          # нейтральный при неопределённом поле
OPENROUTER_ASSISTANT_VOICE_ID = "onyx"       # бренд-голос закадра при OpenRouter

OPENROUTER_REF_MODEL = "google/gemini-3.1-flash-lite-image"
OPENROUTER_SCENE_FRAME_MODEL = "google/gemini-3.1-flash-lite-image"
OPENROUTER_VIDEO_MODELS: dict[str, str] = {
    "wan-2.6": "alibaba/wan-2.6",
    "seedance-1-5-pro": "bytedance/seedance-1-5-pro",
}
OPENROUTER_AUDIO_MODEL = "openai/gpt-audio-mini"
OPENROUTER_VIDEO_MAX_WAIT = 600              # видео долгое
OPENROUTER_VIDEO_POLL = 6
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_openrouter_media_client.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/media_config.py tests/test_openrouter_media_client.py
git commit -m "feat(factory): OpenRouter media constants (voice cast, models, timings)"
```

---

## Task 2: OpenRouterMediaClient — image path

**Files:**
- Create: `backend/agents/content/factory/openrouter_media_client.py`
- Test: `tests/test_openrouter_media_client.py`

**Interfaces:**
- Consumes: `settings.openrouter_base_url`, `settings.openrouter_api_key`; constants из Task 1.
- Produces: класс `OpenRouterMediaClient` с `async create_and_wait(*, model, input, max_wait, poll_interval) -> tuple[str, str]`; модульный тест-хук `_transport_for_test: httpx.MockTransport | None`; исключение `OpenRouterMediaError`. Метод диспетчеризует по типу через `input["_media"]` (`"image"|"voice"|"video"`).

- [ ] **Step 1: Write the failing test**

```python
# добавить в tests/test_openrouter_media_client.py
import base64
import httpx
import pytest
from backend.agents.content.factory import openrouter_media_client as orc


def _png_data_url() -> str:
    raw = b"\x89PNG\r\n\x1a\nFAKE"
    return "data:image/png;base64," + base64.b64encode(raw).decode()


@pytest.mark.asyncio
async def test_image_returns_url_and_id(tmp_path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        body = request.read().decode()
        assert "image" in body  # modalities
        return httpx.Response(200, json={
            "id": "gen-1",
            "choices": [{"message": {"images": [
                {"image_url": {"url": _png_data_url()}}]}}],
        })
    orc._transport_for_test = httpx.MockTransport(handler)
    monkeypatch.setattr(orc.cfg, "MEDIA_DIR", tmp_path)
    client = orc.OpenRouterMediaClient()
    url, task_id = await client.create_and_wait(
        model=orc.cfg.OPENROUTER_REF_MODEL,
        input={"_media": "image", "prompt": "p", "aspect_ratio": "9:16",
               "dest": str(tmp_path / "ref.png")},
        max_wait=60, poll_interval=2)
    assert task_id == "gen-1"
    assert (tmp_path / "ref.png").read_bytes().startswith(b"\x89PNG")
    orc._transport_for_test = None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_openrouter_media_client.py::test_image_returns_url_and_id -v`
Expected: FAIL with `ModuleNotFoundError: ... openrouter_media_client`

- [ ] **Step 3: Create client with image path**

```python
# backend/agents/content/factory/openrouter_media_client.py
"""Async-клиент OpenRouter как альтернатива KIE для кадров/видео/звука.

KIE-совместимый интерфейс: create_and_wait(model, input, ...) -> (url, task_id).
Тип медиа выбирается по input["_media"]. Bearer-скачивание видео инкапсулировано.
"""
from __future__ import annotations

import base64
from pathlib import Path

import httpx

from backend.agents.content.factory import media_config as cfg
from backend.core.settings import settings

_transport_for_test: httpx.MockTransport | None = None


class OpenRouterMediaError(RuntimeError):
    """Ошибка вызова OpenRouter-медиа."""


class OpenRouterMediaClient:
    """Единый клиент OpenRouter для трёх медиа-каналов."""

    def __init__(self, *, timeout: float = 120.0) -> None:
        self._timeout = timeout

    def _client(self, timeout: float | None = None) -> httpx.AsyncClient:
        kwargs: dict = {
            "timeout": timeout or self._timeout,
            "base_url": settings.openrouter_base_url,
            "headers": {"Authorization": f"Bearer {settings.openrouter_api_key}"},
        }
        if _transport_for_test is not None:
            kwargs["transport"] = _transport_for_test
        return httpx.AsyncClient(**kwargs)

    async def create_and_wait(
        self, *, model: str, input: dict, max_wait: int, poll_interval: int,
    ) -> tuple[str, str]:
        """Диспетчер по input['_media']: image|voice|video → (url, task_id)."""
        media = input.get("_media")
        if media == "image":
            return await self._image(model, input)
        raise OpenRouterMediaError(f"неизвестный тип медиа {media!r}")

    async def _image(self, model: str, input: dict) -> tuple[str, str]:
        if not settings.openrouter_api_key:
            raise OpenRouterMediaError("OPENROUTER_API_KEY не задан")
        body = {
            "model": model,
            "modalities": ["image", "text"],
            "messages": [{"role": "user", "content": input["prompt"]}],
        }
        try:
            async with self._client() as c:
                r = await c.post("/chat/completions", json=body)
                r.raise_for_status()
                data = r.json()
        except httpx.HTTPError as e:  # сеть/HTTP — не роняем систему
            raise OpenRouterMediaError(f"image HTTP: {e}") from e
        task_id = data.get("id", "")
        img = data["choices"][0]["message"]["images"][0]["image_url"]["url"]
        b64 = img.split(",", 1)[1]
        dest = Path(input["dest"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(base64.b64decode(b64))
        return str(dest), task_id
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_openrouter_media_client.py::test_image_returns_url_and_id -v`
Expected: PASS. Если ругается на `pytest.mark.asyncio` — проверь `pytest-asyncio` в окружении (используется в других тестах фабрики).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/openrouter_media_client.py tests/test_openrouter_media_client.py
git commit -m "feat(factory): OpenRouterMediaClient image path (Nano Banana → png)"
```

---

## Task 3: OpenRouterMediaClient — voice path (SSE + полнота потока)

**Files:**
- Modify: `backend/agents/content/factory/openrouter_media_client.py`
- Test: `tests/test_openrouter_media_client.py`

**Interfaces:**
- Consumes: `OpenRouterMediaClient` из Task 2.
- Produces: ветка `media == "voice"` в `create_and_wait`; приватный `_voice(model, input) -> (mp3_path, task_id)`. Обрыв потока (нет `[DONE]`) → `OpenRouterMediaError`.

- [ ] **Step 1: Write the failing test**

```python
# добавить в tests/test_openrouter_media_client.py
def _sse(chunks: list[str], done: bool) -> bytes:
    lines = []
    for ch in chunks:
        lines.append('data: {"choices":[{"delta":{"audio":{"data":"%s"}}}]}' % ch)
    if done:
        lines.append("data: [DONE]")
    return ("\n\n".join(lines) + "\n\n").encode()


@pytest.mark.asyncio
async def test_voice_ok(tmp_path, monkeypatch):
    pcm_b64 = base64.b64encode(b"\x00\x01" * 8).decode()

    def handler(request):
        return httpx.Response(200, content=_sse([pcm_b64, pcm_b64], done=True),
                              headers={"content-type": "text/event-stream"})
    orc._transport_for_test = httpx.MockTransport(handler)
    monkeypatch.setattr(orc, "_pcm_to_mp3", lambda pcm, dest: Path(dest).write_bytes(b"ID3mp3"))
    client = orc.OpenRouterMediaClient()
    url, tid = await client.create_and_wait(
        model=orc.cfg.OPENROUTER_AUDIO_MODEL,
        input={"_media": "voice", "text": "привет", "voice": "onyx",
               "dest": str(tmp_path / "v.mp3")},
        max_wait=90, poll_interval=2)
    assert (tmp_path / "v.mp3").read_bytes() == b"ID3mp3"
    orc._transport_for_test = None


@pytest.mark.asyncio
async def test_voice_truncated_stream_raises(tmp_path, monkeypatch):
    pcm_b64 = base64.b64encode(b"\x00\x01").decode()

    def handler(request):
        return httpx.Response(200, content=_sse([pcm_b64], done=False),
                              headers={"content-type": "text/event-stream"})
    orc._transport_for_test = httpx.MockTransport(handler)
    client = orc.OpenRouterMediaClient()
    with pytest.raises(orc.OpenRouterMediaError):
        await client.create_and_wait(
            model=orc.cfg.OPENROUTER_AUDIO_MODEL,
            input={"_media": "voice", "text": "t", "voice": "onyx",
                   "dest": str(tmp_path / "v.mp3")},
            max_wait=90, poll_interval=2)
    orc._transport_for_test = None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_openrouter_media_client.py -k voice -v`
Expected: FAIL — `_media == "voice"` пока не поддержан (`OpenRouterMediaError неизвестный тип`).

- [ ] **Step 3: Add voice path**

```python
# в openrouter_media_client.py, добавить import
import subprocess

# в create_and_wait перед raise:
        if media == "voice":
            return await self._voice(model, input)

# новый метод:
    async def _voice(self, model: str, input: dict) -> tuple[str, str]:
        if not settings.openrouter_api_key:
            raise OpenRouterMediaError("OPENROUTER_API_KEY не задан")
        body = {
            "model": model, "stream": True,
            "modalities": ["text", "audio"],
            "audio": {"voice": input["voice"], "format": "pcm16"},
            "messages": [{"role": "user", "content": input["text"]}],
        }
        b64_parts: list[str] = []
        done = False
        try:
            async with self._client(timeout=180.0) as c:
                async with c.stream("POST", "/chat/completions", json=body) as r:
                    r.raise_for_status()
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        payload = line[len("data:"):].strip()
                        if payload == "[DONE]":
                            done = True
                            break
                        import json
                        obj = json.loads(payload)
                        delta = obj["choices"][0].get("delta", {})
                        audio = delta.get("audio")
                        if audio and audio.get("data"):
                            b64_parts.append(audio["data"])
        except httpx.HTTPError as e:
            raise OpenRouterMediaError(f"voice HTTP: {e}") from e
        if not done:
            raise OpenRouterMediaError("SSE-поток оборван (нет [DONE]) — mp3 неполный")
        pcm = base64.b64decode("".join(b64_parts))
        dest = input["dest"]
        _pcm_to_mp3(pcm, dest)
        return str(dest), model


def _pcm_to_mp3(pcm: bytes, dest: str) -> None:
    """pcm16 24k mono → mp3 через ffmpeg (stdin)."""
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["ffmpeg", "-y", "-f", "s16le", "-ar", "24000", "-ac", "1",
         "-i", "pipe:0", dest],
        input=pcm, capture_output=True)
    if proc.returncode != 0:
        raise OpenRouterMediaError(f"ffmpeg pcm→mp3: {proc.stderr[:200]!r}")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_openrouter_media_client.py -k voice -v`
Expected: PASS (2 passed — ok + truncated).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/openrouter_media_client.py tests/test_openrouter_media_client.py
git commit -m "feat(factory): OpenRouterMediaClient voice path (gpt-audio SSE, полнота потока)"
```

---

## Task 4: OpenRouterMediaClient — video path (poll + Bearer download)

**Files:**
- Modify: `backend/agents/content/factory/openrouter_media_client.py`
- Test: `tests/test_openrouter_media_client.py`

**Interfaces:**
- Consumes: `OpenRouterMediaClient` из Task 2/3.
- Produces: ветка `media == "video"`; приватный `_video(model, input) -> (mp4_path, task_id)`. POST `/videos` → poll `GET /videos/{id}` до `completed` → скачать `GET /videos/{id}/content?index=0` **с Bearer** → mp4 на диск. `input["model_key"]` (`wan-2.6`/`seedance-1-5-pro`) маппится через `OPENROUTER_VIDEO_MODELS`.

- [ ] **Step 1: Write the failing test**

```python
# добавить в tests/test_openrouter_media_client.py
@pytest.mark.asyncio
async def test_video_polls_and_downloads_with_bearer(tmp_path):
    state = {"polls": 0}

    def handler(request):
        p = request.url.path
        if request.method == "POST" and p.endswith("/videos"):
            return httpx.Response(202, json={"id": "vid-1"})
        if request.method == "GET" and p.endswith("/videos/vid-1"):
            state["polls"] += 1
            status = "completed" if state["polls"] >= 2 else "pending"
            return httpx.Response(200, json={"id": "vid-1", "status": status})
        if p.endswith("/videos/vid-1/content"):
            assert request.headers.get("authorization", "").startswith("Bearer")
            return httpx.Response(200, content=b"\x00\x00mp4bytes")
        return httpx.Response(404)
    orc._transport_for_test = httpx.MockTransport(handler)
    client = orc.OpenRouterMediaClient()
    url, tid = await client.create_and_wait(
        model="ignored",
        input={"_media": "video", "model_key": "seedance-1-5-pro",
               "prompt": "p", "image_url": "https://x/y.png",
               "duration": 5, "aspect_ratio": "9:16",
               "dest": str(tmp_path / "s.mp4")},
        max_wait=30, poll_interval=0)
    assert tid == "vid-1"
    assert (tmp_path / "s.mp4").read_bytes() == b"\x00\x00mp4bytes"
    orc._transport_for_test = None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_openrouter_media_client.py::test_video_polls_and_downloads_with_bearer -v`
Expected: FAIL — `_media == "video"` не поддержан.

- [ ] **Step 3: Add video path**

```python
# в openrouter_media_client.py, добавить import
import asyncio

# в create_and_wait перед raise:
        if media == "video":
            return await self._video(input, max_wait, poll_interval)

# новый метод:
    async def _video(self, input: dict, max_wait: int, poll_interval: int) -> tuple[str, str]:
        if not settings.openrouter_api_key:
            raise OpenRouterMediaError("OPENROUTER_API_KEY не задан")
        model = cfg.OPENROUTER_VIDEO_MODELS[input["model_key"]]
        body = {
            "model": model, "prompt": input["prompt"],
            "image_url": input["image_url"],
            "duration": input.get("duration", 5),
            "aspect_ratio": input.get("aspect_ratio", "9:16"),
        }
        try:
            async with self._client(timeout=float(cfg.OPENROUTER_VIDEO_MAX_WAIT)) as c:
                r = await c.post("/videos", json=body)
                r.raise_for_status()
                vid = r.json()["id"]
                waited = 0
                while True:
                    pr = await c.get(f"/videos/{vid}")
                    pr.raise_for_status()
                    status = pr.json().get("status")
                    if status == "completed":
                        break
                    if status in ("failed", "error"):
                        raise OpenRouterMediaError(f"video status={status}")
                    if waited >= max_wait:
                        raise OpenRouterMediaError("video poll timeout")
                    await asyncio.sleep(poll_interval)
                    waited += poll_interval
                # скачивание с Bearer (клиент уже несёт заголовок)
                dr = await c.get(f"/videos/{vid}/content", params={"index": 0})
                dr.raise_for_status()
        except httpx.HTTPError as e:
            raise OpenRouterMediaError(f"video HTTP: {e}") from e
        dest = Path(input["dest"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(dr.content)
        return str(dest), vid
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_openrouter_media_client.py -v`
Expected: PASS (все тесты клиента зелёные).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/openrouter_media_client.py tests/test_openrouter_media_client.py
git commit -m "feat(factory): OpenRouterMediaClient video path (poll + Bearer-скачивание)"
```

---

## Task 5: Voice casting — развилка провайдера

**Files:**
- Modify: `backend/agents/content/factory/voice_casting.py:13-28`
- Test: `tests/test_voice_casting.py` (создаём/дополняем)

**Interfaces:**
- Consumes: `OPENROUTER_VOICE_CAST`, `OPENROUTER_VOICE_FALLBACK` (Task 1).
- Produces: `assign_voices(cast: list, *, provider: str = "kie") -> None`. При `provider="openrouter"` берёт голоса из `OPENROUTER_VOICE_CAST`/`OPENROUTER_VOICE_FALLBACK`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_voice_casting.py
from types import SimpleNamespace
from backend.agents.content.factory.voice_casting import assign_voices


def _hero(g, a):
    return SimpleNamespace(gender=g, age=a, voice_id=None)


def test_kie_provider_uses_elevenlabs_names():
    cast = [_hero("female", "young")]
    assign_voices(cast)  # provider="kie" по умолчанию
    assert cast[0].voice_id in ("Sarah", "Alice", "Lily")


def test_openrouter_provider_uses_openai_names():
    cast = [_hero("female", "young"), _hero("male", "adult")]
    assign_voices(cast, provider="openrouter")
    assert cast[0].voice_id in ("nova", "shimmer")
    assert cast[1].voice_id in ("onyx", "echo")


def test_openrouter_unknown_group_falls_back_to_alloy():
    cast = [_hero("robot", "ancient")]
    assign_voices(cast, provider="openrouter")
    assert cast[0].voice_id == "alloy"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_voice_casting.py -v`
Expected: FAIL — `assign_voices() got an unexpected keyword argument 'provider'`.

- [ ] **Step 3: Add provider param**

```python
# voice_casting.py — заменить сигнатуру и выбор каталога
def assign_voices(cast: list, *, provider: str = "kie") -> None:
    """Проставляет hero.voice_id по группе пол+возраст.

    Args:
        cast: список героев (мутируется in place).
        provider: "kie" (ElevenLabs-имена) | "openrouter" (OpenAI-голоса).
    """
    catalog = cfg.OPENROUTER_VOICE_CAST if provider == "openrouter" else cfg.VOICE_CAST
    fallback = cfg.OPENROUTER_VOICE_FALLBACK if provider == "openrouter" else cfg.VOICE_FALLBACK
    used_per_group: dict[str, int] = {}
    for hero in cast:
        group = f"{hero.gender}_{hero.age}"
        pool = catalog.get(group)
        if not pool:
            hero.voice_id = fallback
            continue
        i = used_per_group.get(group, 0)
        hero.voice_id = pool[i % len(pool)]
        used_per_group[group] = i + 1
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_voice_casting.py -v`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/voice_casting.py tests/test_voice_casting.py
git commit -m "feat(factory): assign_voices провайдер-развилка (OpenRouter-голоса)"
```

---

## Task 6: Миграция + модель ContentScript (4 колонки)

**Files:**
- Create: `alembic/versions/20260714_1500_content_script_providers.py`
- Modify: `backend/db/models.py:815-834`
- Test: `tests/test_content_script_provider_columns.py`

**Interfaces:**
- Produces: колонки `content_scripts.image_provider/video_provider_platform/audio_provider` (server_default `"kie"`), `video_model` (server_default `"wan-2.6"`), все `String`, `nullable=False`. ORM-атрибуты того же имени на `ContentScript`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_content_script_provider_columns.py
from backend.db.models import ContentScript


def test_content_script_has_provider_columns():
    cols = ContentScript.__table__.c
    assert cols["image_provider"].server_default.arg == "kie"
    assert cols["video_provider_platform"].server_default.arg == "kie"
    assert cols["audio_provider"].server_default.arg == "kie"
    assert cols["video_model"].server_default.arg == "wan-2.6"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_content_script_provider_columns.py -v`
Expected: FAIL with `KeyError: 'image_provider'`

- [ ] **Step 3a: Add ORM columns (models.py, после `storyboard_id` строка 834)**

```python
    image_provider: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="kie")
    video_provider_platform: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="kie")
    audio_provider: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="kie")
    video_model: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="wan-2.6")
```

- [ ] **Step 3b: Create migration**

```python
# alembic/versions/20260714_1500_content_script_providers.py
"""content_scripts: 4 колонки провайдера медиа."""
import sqlalchemy as sa
from alembic import op

revision = "20260714_1500"
down_revision = "20260709_1300"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for col in ("image_provider", "video_provider_platform", "audio_provider"):
        op.add_column("content_scripts",
                      sa.Column(col, sa.String(16), nullable=False, server_default="kie"))
    op.add_column("content_scripts",
                  sa.Column("video_model", sa.String(32), nullable=False,
                            server_default="wan-2.6"))


def downgrade() -> None:
    for col in ("video_model", "audio_provider", "video_provider_platform", "image_provider"):
        op.drop_column("content_scripts", col)
```

- [ ] **Step 4: Run test + apply migration**

Run: `pytest tests/test_content_script_provider_columns.py -v`
Expected: PASS
Run: `alembic upgrade head`
Expected: применяется `20260714_1500` без ошибок.

- [ ] **Step 5: Commit**

```bash
git add alembic/versions/20260714_1500_content_script_providers.py backend/db/models.py tests/test_content_script_provider_columns.py
git commit -m "feat(db): content_scripts 4 колонки провайдера (миграция + ORM)"
```

---

## Task 7: Миграция + модель Storyboard (4 колонки)

**Files:**
- Create: `alembic/versions/20260714_1510_storyboard_providers.py`
- Modify: `backend/db/models.py:792-812`
- Test: `tests/test_storyboard_provider_columns.py`

**Interfaces:**
- Produces: те же 4 колонки на `storyboards` + ORM-атрибуты на `Storyboard`. `down_revision = "20260714_1500"`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_storyboard_provider_columns.py
from backend.db.models import Storyboard


def test_storyboard_has_provider_columns():
    cols = Storyboard.__table__.c
    assert cols["image_provider"].server_default.arg == "kie"
    assert cols["video_provider_platform"].server_default.arg == "kie"
    assert cols["audio_provider"].server_default.arg == "kie"
    assert cols["video_model"].server_default.arg == "wan-2.6"
    # не путать с существующим video_provider (KIE-внутренний)
    assert "video_provider" in cols
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_storyboard_provider_columns.py -v`
Expected: FAIL with `KeyError: 'image_provider'`

- [ ] **Step 3a: Add ORM columns (models.py, рядом с `subtitles_enabled` строка 807)**

```python
    image_provider: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="kie")
    video_provider_platform: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="kie")
    audio_provider: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="kie")
    video_model: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="wan-2.6")
```

- [ ] **Step 3b: Create migration**

```python
# alembic/versions/20260714_1510_storyboard_providers.py
"""storyboards: 4 колонки провайдера медиа (уровень платформы)."""
import sqlalchemy as sa
from alembic import op

revision = "20260714_1510"
down_revision = "20260714_1500"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for col in ("image_provider", "video_provider_platform", "audio_provider"):
        op.add_column("storyboards",
                      sa.Column(col, sa.String(16), nullable=False, server_default="kie"))
    op.add_column("storyboards",
                  sa.Column("video_model", sa.String(32), nullable=False,
                            server_default="wan-2.6"))


def downgrade() -> None:
    for col in ("video_model", "audio_provider", "video_provider_platform", "image_provider"):
        op.drop_column("storyboards", col)
```

- [ ] **Step 4: Run test + apply migration**

Run: `pytest tests/test_storyboard_provider_columns.py -v`
Expected: PASS
Run: `alembic upgrade head`
Expected: применяется `20260714_1510`.

- [ ] **Step 5: Commit**

```bash
git add alembic/versions/20260714_1510_storyboard_providers.py backend/db/models.py tests/test_storyboard_provider_columns.py
git commit -m "feat(db): storyboards 4 колонки провайдера (миграция + ORM)"
```

---

## Task 8: ScriptsIn + create_scripts сохраняют флаги

**Files:**
- Modify: `backend/api/screenwriter.py:39-45` (ScriptsIn), `:66-84` (create_scripts)
- Test: `tests/test_provider_flags_flow.py`

**Interfaces:**
- Consumes: колонки `ContentScript` (Task 6).
- Produces: `ScriptsIn` с 4 полями (дефолты `"kie"`/`"wan-2.6"`); после `create_scripts` в строках `content_scripts` группы проставлены значения флагов. Нужен факт: как `screenwriter_run` сохраняет строки (внутри графа); для сохранения флагов — обновить строки группы после генерации по `variant_group`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_provider_flags_flow.py
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from backend.main import app
from backend.db.models import ContentScript
from backend.db import session as _sess


@pytest.mark.asyncio
async def test_create_scripts_persists_provider_flags(monkeypatch):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://t") as c:
        r = await c.post("/screenwriter/scripts", json={
            "mode": "sales_reels", "topic": "тест",
            "image_provider": "openrouter", "audio_provider": "openrouter",
            "video_provider_platform": "openrouter", "video_model": "seedance-1-5-pro"})
        assert r.status_code == 200
        group = r.json()["variant_group"]
    with _sess.SessionLocal() as s:
        rows = s.execute(select(ContentScript).where(
            ContentScript.variant_group == group)).scalars().all()
        assert rows
        assert all(row.image_provider == "openrouter" for row in rows)
        assert all(row.video_model == "seedance-1-5-pro" for row in rows)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_provider_flags_flow.py::test_create_scripts_persists_provider_flags -v`
Expected: FAIL — поля не принимаются / не сохраняются.

- [ ] **Step 3: Extend ScriptsIn + persist after generation**

```python
# ScriptsIn (screenwriter.py:39) — добавить поля:
class ScriptsIn(BaseModel):
    """Вход генерации сценариев."""
    mode: str
    topic: str
    aspect_ratio: str = ""
    icp_pain: str | None = None
    image_provider: str = "kie"
    video_provider_platform: str = "kie"
    audio_provider: str = "kie"
    video_model: str = "wan-2.6"

# create_scripts (screenwriter.py:81) — после _scripts_payload проставить флаги
# на все строки свежей группы:
@router.post("/scripts")
async def create_scripts(body: ScriptsIn) -> dict:
    if body.mode not in MODES:
        raise HTTPException(status_code=400, detail=f"неизвестный режим {body.mode!r}")
    out = await screenwriter_run(
        mode=body.mode, topic=body.topic,
        aspect_ratio=body.aspect_ratio, icp_pain=body.icp_pain)
    _persist_provider_flags(out["variant_group"], body)
    return _scripts_payload(out)


def _persist_provider_flags(variant_group: str, body: ScriptsIn) -> None:
    """Проставляет 4 флага провайдера на все строки свежесозданной группы."""
    with _session_module.SessionLocal() as s:
        rows = s.execute(
            select(ContentScript).where(ContentScript.variant_group == variant_group)
        ).scalars().all()
        for row in rows:
            row.image_provider = body.image_provider
            row.video_provider_platform = body.video_provider_platform
            row.audio_provider = body.audio_provider
            row.video_model = body.video_model
        s.commit()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_provider_flags_flow.py::test_create_scripts_persists_provider_flags -v`
Expected: PASS. Примечание: если тест-БД требует применённых миграций — прогнать `alembic upgrade head` в тестовом окружении первым.

- [ ] **Step 5: Commit**

```bash
git add backend/api/screenwriter.py tests/test_provider_flags_flow.py
git commit -m "feat(api): ScriptsIn 4 флага провайдера → content_scripts"
```

---

## Task 9: Флаги через produce_job → director → storyboard → GeneratorState

**Files:**
- Modify: `backend/agents/content/factory/produce_job.py:112-142`, `production_graph.py:43-72`, `production_state.py`, `production_nodes.py` (бриф/persist + assign_voices), `storyboard_repo.py:19-84`, `media_state.py:9-33`, `generator_graph.py:169-179`, `media_nodes.py:68-74`
- Test: `tests/test_provider_flags_flow.py`

**Interfaces:**
- Consumes: колонки `ContentScript` (Task 6), `Storyboard` (Task 7); `assign_voices(provider=...)` (Task 5).
- Produces: `director(...)` принимает `image_provider/video_provider_platform/audio_provider/video_model`; `save_storyboard`/`load_approved` их переносят; `GeneratorState` их несёт; `assign_voices` в `ensure_cast_node` получает `provider=state["audio_provider"]`.

- [ ] **Step 1: Write the failing test (протекание до director)**

```python
# добавить в tests/test_provider_flags_flow.py
import asyncio
import uuid
from backend.agents.content.factory import produce_job as pj
from backend.db.models import ContentScript
from backend.db import session as _sess


@pytest.mark.asyncio
async def test_worker_passes_provider_flags_to_director(monkeypatch):
    # создаём сценарий с флагами напрямую в БД
    with _sess.SessionLocal() as s:
        row = ContentScript(mode="sales_reels", topic="t",
                            script={"mode": "sales_reels", "topic": "t", "aspect_ratio": "9:16"},
                            variant_group=uuid.uuid4(), status="chosen",
                            image_provider="openrouter", audio_provider="openrouter",
                            video_provider_platform="openrouter", video_model="seedance-1-5-pro")
        s.add(row); s.commit(); sid = str(row.id)
    captured = {}

    async def fake_director(**kw):
        captured.update(kw); return {"storyboard_id": None}

    async def fake_generator(**kw):
        return {"final_video_path": None}

    job_id = pj.create_produce_job(sid)
    await pj.run_produce_job(job_id, sid, director=fake_director, generator=fake_generator)
    assert captured["image_provider"] == "openrouter"
    assert captured["audio_provider"] == "openrouter"
    assert captured["video_provider_platform"] == "openrouter"
    assert captured["video_model"] == "seedance-1-5-pro"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_provider_flags_flow.py::test_worker_passes_provider_flags_to_director -v`
Expected: FAIL with `KeyError: 'image_provider'` (director их не получает).

- [ ] **Step 3a: produce_job.py — читать флаги из row, прокинуть в director**

```python
# produce_job.py — после `script = effective_script(row)` (строка 135)
# сохранить row-флаги ДО выхода из сессии:
            script = effective_script(row)
            flags = {
                "image_provider": row.image_provider,
                "video_provider_platform": row.video_provider_platform,
                "audio_provider": row.audio_provider,
                "video_model": row.video_model,
            }
        niche = script.mode
        subtitles_enabled = niche != "music_clip"
        dstate = await director(niche=niche, forced_topic=script.topic,
                                script=script, aspect_ratio=script.aspect_ratio,
                                subtitles_enabled=subtitles_enabled, **flags)
```

- [ ] **Step 3b: production_graph.run — принять и положить в стейт**

```python
# production_graph.py:43 — расширить сигнатуру run(...) четырьмя kwargs с дефолтами
# и положить в initial state (рядом с subtitles_enabled, строка ~69):
async def run(*, niche, forced_topic, script, aspect_ratio,
              subtitles_enabled, image_provider="kie",
              video_provider_platform="kie", audio_provider="kie",
              video_model="wan-2.6"):
    ...
    state = {
        ...,
        "subtitles_enabled": subtitles_enabled,
        "image_provider": image_provider,
        "video_provider_platform": video_provider_platform,
        "audio_provider": audio_provider,
        "video_model": video_model,
    }
```

- [ ] **Step 3c: production_state.py — 4 поля в ProductionState (рядом с subtitles_enabled)**

```python
    image_provider: str
    video_provider_platform: str
    audio_provider: str
    video_model: str
```

- [ ] **Step 3d: production_nodes.py — assign_voices провайдер + флаги в persist**

```python
# ensure_cast_node — оба вызова assign_voices (строки 123, 147):
assign_voices(cast, provider=state["audio_provider"])

# persist_storyboard_node (строка ~308) — прокинуть 4 флага в save_storyboard:
save_storyboard(..., subtitles_enabled=state["subtitles_enabled"],
                image_provider=state["image_provider"],
                video_provider_platform=state["video_provider_platform"],
                audio_provider=state["audio_provider"],
                video_model=state["video_model"])
```

- [ ] **Step 3e: storyboard_repo.py — save_storyboard/load_approved 4 поля**

```python
# save_storyboard (строка 19) — добавить 4 kwargs (дефолты "kie"/"wan-2.6")
# и записать в колонки (рядом со строкой 43):
    sb.image_provider = image_provider
    sb.video_provider_platform = video_provider_platform
    sb.audio_provider = audio_provider
    sb.video_model = video_model

# load_approved (строка 78) — в возвращаемый dict:
    "image_provider": row.image_provider,
    "video_provider_platform": row.video_provider_platform,
    "audio_provider": row.audio_provider,
    "video_model": row.video_model,
```

- [ ] **Step 3f: media_state.py — 4 поля в GeneratorState (рядом с subtitles_enabled, строка 21)**

```python
    image_provider: str
    video_provider_platform: str
    audio_provider: str
    video_model: str
```

- [ ] **Step 3g: generator_graph.run_full — инициализация 4 полей + load_storyboard_node их вернёт**

```python
# generator_graph.py:169 — в initial state добавить 4 поля из аргументов run_full
# (значения перетрёт load_storyboard_node); дефолт "kie"/"wan-2.6".

# media_nodes.py:68 load_storyboard_node — в возвращаемый стейт:
    "image_provider": data["image_provider"],
    "video_provider_platform": data["video_provider_platform"],
    "audio_provider": data["audio_provider"],
    "video_model": data["video_model"],
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_provider_flags_flow.py -v`
Expected: PASS (create + worker→director). Прогнать также существующие тесты протекания субтитров:
Run: `pytest tests/test_produce_job_worker.py tests/test_b2a_storyboard_repo.py tests/test_b2a_media_nodes.py -v`
Expected: PASS (регресс субтитров цел).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/produce_job.py backend/agents/content/factory/production_graph.py backend/agents/content/factory/production_state.py backend/agents/content/factory/production_nodes.py backend/agents/content/factory/storyboard_repo.py backend/agents/content/factory/media_state.py backend/agents/content/factory/generator_graph.py backend/agents/content/factory/media_nodes.py tests/test_provider_flags_flow.py
git commit -m "feat(factory): флаги провайдера текут produce→director→storyboard→GeneratorState"
```

---

## Task 10: Ветвление клиента в 4 узлах + закадр OpenRouter

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py` (ensure_ref_frames_node ~128, generate_scene_frames_node ~175, generate_voices_node ~77, generate_videos_node ~285)
- Test: `tests/test_media_nodes_provider_branch.py`

**Interfaces:**
- Consumes: `OpenRouterMediaClient` (Tasks 2-4); флаги в `GeneratorState` (Task 9).
- Produces: узлы выбирают клиента `openrouter_client if state[flag]=="openrouter" else kie_client`; KIE-путь без изменений (регресс); OpenRouter-путь строит `input` с `_media` и (для видео) `model_key`. Закадр при `audio_provider=="openrouter"` использует `OPENROUTER_ASSISTANT_VOICE_ID`.

**Примечание:** узлы вызывают `create_and_wait` с разным `input`. Для KIE `input` — прежний dict; для OpenRouter — dict с `_media`/`dest`/`model_key`. Хелпер выбора клиента и сборки input держим локально в узле, скачивание/сохранение остаётся общим ТОЛЬКО для KIE (у OpenRouter клиент уже вернул файл на диск через `dest`). Значит развилка: после `create_and_wait` — если провайдер KIE, `_download(url, dest)`; если OpenRouter, файл уже на `dest`.

- [ ] **Step 1: Write the failing test (voices node закадр)**

```python
# tests/test_media_nodes_provider_branch.py
from types import SimpleNamespace
import pytest
from backend.agents.content.factory import media_nodes as mn
from backend.agents.content.factory.schemas import ASSISTANT_ROLE


@pytest.mark.asyncio
async def test_voices_node_openrouter_assistant_voice(monkeypatch, tmp_path):
    calls = []

    class FakeOR:
        async def create_and_wait(self, *, model, input, max_wait, poll_interval):
            calls.append(input)
            return input["dest"], "id"

    monkeypatch.setattr(mn, "openrouter_client", FakeOR())
    monkeypatch.setattr(mn.cfg, "MEDIA_DIR", tmp_path)
    # минимальный стейт: одна закадровая реплика, провайдер openrouter
    state = _voice_state(role=ASSISTANT_ROLE, audio_provider="openrouter")
    await mn.generate_voices_node(state)
    assert calls, "OpenRouter-клиент должен быть вызван"
    assert calls[0]["voice"] == mn.cfg.OPENROUTER_ASSISTANT_VOICE_ID
```

(Хелпер `_voice_state` собирает минимальный `GeneratorState` с одной сценой/репликой — заполнить по фактической форме стейта из `media_nodes.py:77-125`; поля `scene_voices`/`scene_prompts`/герои. Если сборка стейта громоздкая — использовать существующие фикстуры из `tests/test_b2a_media_nodes.py`.)

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_media_nodes_provider_branch.py -v`
Expected: FAIL — узел всегда идёт по KIE-пути / нет `openrouter_client`.

- [ ] **Step 3: Add branch to voices node (media_nodes.py:77-125)**

```python
# в начале модуля — единственный инстанс клиента:
from backend.agents.content.factory.openrouter_media_client import OpenRouterMediaClient
openrouter_client = OpenRouterMediaClient()

# в generate_voices_node, выбор голоса закадра (строка 103-104):
        if ln.role == ASSISTANT_ROLE:
            voice = (cfg.OPENROUTER_ASSISTANT_VOICE_ID
                     if state["audio_provider"] == "openrouter"
                     else cfg.ASSISTANT_VOICE_ID)
        else:
            hero = by_role.get(ln.role)
            voice = hero.voice_id if (hero and hero.voice_id) else cfg.VOICE_FALLBACK

# развилка клиента + вызова (заменить прежний create_and_wait, строки ~111-118):
        dest = cfg.MEDIA_DIR / state["niche"] / f"voice_{sc.index}_{li}.mp3"
        if state["audio_provider"] == "openrouter":
            await openrouter_client.create_and_wait(
                model=cfg.OPENROUTER_AUDIO_MODEL,
                input={"_media": "voice", "text": ln.text, "voice": voice,
                       "dest": str(dest)},
                max_wait=cfg.VOICE_MAX_WAIT, poll_interval=cfg.VOICE_POLL)
        else:
            url, _ = await client.create_and_wait(
                model=cfg.TTS_MODEL,
                input={"dialogue": [{"text": ln.text, "voice": voice}],
                       "language_code": cfg.TTS_LANGUAGE},
                max_wait=cfg.VOICE_MAX_WAIT, poll_interval=cfg.VOICE_POLL)
            await _download(url, dest)
```

- [ ] **Step 4: Run voices test to verify it passes**

Run: `pytest tests/test_media_nodes_provider_branch.py -v`
Expected: PASS.

- [ ] **Step 5: Add branch to ref/scene frames + video nodes (same pattern)**

Ref frames (`ensure_ref_frames_node`, media_nodes.py:128-172) и scene frames (`generate_scene_frames_node`, :175-220):

```python
# ref frames — заменить create_and_wait + _download:
        dest = cfg.MEDIA_DIR / state["niche"] / f"ref_{hero.role}.png"
        if state["image_provider"] == "openrouter":
            await openrouter_client.create_and_wait(
                model=cfg.OPENROUTER_REF_MODEL,
                input={"_media": "image", "prompt": hero.appearance,
                       "aspect_ratio": "9:16", "dest": str(dest)},
                max_wait=cfg.REF_MAX_WAIT, poll_interval=cfg.REF_POLL)
        else:
            url, _ = await client.create_and_wait(
                model=cfg.KIE_REF_MODEL,
                input={"prompt": hero.appearance, "aspect_ratio": "9:16",
                       "output_format": "png"},
                max_wait=cfg.REF_MAX_WAIT, poll_interval=cfg.REF_POLL)
            await _download(url, dest)
```

Scene frames — аналогично: OpenRouter-ветка `input={"_media":"image","prompt":<scene prompt>,"aspect_ratio":..., "dest": str(dest)}` (image_url реф для image→image OpenRouter пока не передаём — v1 text→image; при необходимости `image_url` реф добавить в input и в `_image`). KIE-ветка — прежняя (с `upload_file(ref)` в `image_url`).

Video (`generate_videos_node`, немая ветка media_nodes.py:369-397):

```python
        dest = cfg.MEDIA_DIR / state["niche"] / f"scene_{sc.index}_take{attempt}.mp4"
        if state["video_provider_platform"] == "openrouter":
            start_url = await upload_file(silent_start_frame_path)  # redpandaai (H3)
            await openrouter_client.create_and_wait(
                model="",  # модель берётся из model_key внутри клиента
                input={"_media": "video", "model_key": state["video_model"],
                       "prompt": sc.video_prompt, "image_url": start_url,
                       "duration": 5, "aspect_ratio": state["aspect_ratio"],
                       "dest": str(dest)},
                max_wait=cfg.OPENROUTER_VIDEO_MAX_WAIT,
                poll_interval=cfg.OPENROUTER_VIDEO_POLL)
        else:
            url, _ = await client.create_and_wait(
                model=cfg.KIE_SILENT_VIDEO_MODEL, input=kling_input,
                max_wait=..., poll_interval=...)  # прежние значения
            await _download(url, dest)
        muted = True
```

music_clip/Avatar-ветка (media_nodes.py:339-368) — НЕ трогаем, остаётся на KIE. tail_image_url для OpenRouter НЕ передаём (v1, R4).

- [ ] **Step 6: Run full node + regression tests**

Run: `pytest tests/test_media_nodes_provider_branch.py tests/test_b2a_media_nodes.py -v`
Expected: PASS (OpenRouter-ветки + KIE-регресс).

- [ ] **Step 7: Commit**

```bash
git add backend/agents/content/factory/media_nodes.py tests/test_media_nodes_provider_branch.py
git commit -m "feat(factory): ветвление KIE↔OpenRouter в 4 узлах + закадр OpenRouter"
```

---

## Task 11: final_video_url в статусе + Studio UI (селекторы + кнопка «Скачать»)

**Files:**
- Modify: `backend/api/screenwriter.py:208-231` (final_video_url), `frontend/screenwriter_app.py:71-88, 178-188`
- Test: `tests/test_produce_job_status_url.py`

**Interfaces:**
- Consumes: `final_video_path` (ProduceJob.final_video_path, models.py:588).
- Produces: ключ `final_video_url` в ответе `GET /produce-jobs/{job_id}` — маппинг `MEDIA_DIR`-относительный путь → `/media/...`. UI: 3 селектора шлют флаги в `POST /scripts`; кнопка «Скачать» по `final_video_url` при `status=done`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_produce_job_status_url.py
from backend.api.screenwriter import _final_video_url


def test_media_path_maps_to_url():
    # путь под media/factory/<niche>/... → /media/factory/<niche>/...
    p = "/app/media/factory/sales_reels/final_x.mp4"
    assert _final_video_url(p) == "/media/factory/sales_reels/final_x.mp4"


def test_none_path_maps_to_none():
    assert _final_video_url(None) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_produce_job_status_url.py -v`
Expected: FAIL — `_final_video_url` не существует.

- [ ] **Step 3a: Add helper + field (screenwriter.py)**

```python
# импорт рядом с прочими
from backend.agents.content.factory.media_config import MEDIA_DIR

def _final_video_url(path: str | None) -> str | None:
    """Локальный путь ролика → HTTP-URL, раздаваемый app.mount('/media')."""
    if not path:
        return None
    # media смонтирована как MEDIA_DIR.parent → '/media'; берём хвост от '/media/'
    marker = "/media/"
    idx = path.find(marker)
    if idx != -1:
        return path[idx:]  # '/media/factory/<niche>/<file>'
    return f"/media/{path.lstrip('/')}"

# в produce_job_status (строка 225) — добавить ключ:
    return {
        "status": job.status, "stats": job.stats,
        "final_video_path": job.final_video_path,
        "final_video_url": _final_video_url(job.final_video_path),
        "error_msg": job.error_msg,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }
```

- [ ] **Step 3b: UI selectors + download button (screenwriter_app.py)**

```python
# форма запуска (строки 71-88) — добавить селекторы и в body:
col_a, col_b, col_c = st.columns(3)
image_provider = col_a.radio("Кадры", ["kie", "openrouter"], index=0)
video_provider_platform = col_b.radio("Видео", ["kie", "openrouter"], index=0)
audio_provider = col_c.radio("Звук", ["kie", "openrouter"], index=0)
video_model = "wan-2.6"
if video_provider_platform == "openrouter":
    video_model = st.selectbox("Модель видео", ["wan-2.6", "seedance-1-5-pro"], index=0)
# в _post body к /screenwriter/scripts:
_post("/screenwriter/scripts", {
    "mode": mode, "topic": topic, "aspect_ratio": aspect,
    "image_provider": image_provider,
    "video_provider_platform": video_provider_platform,
    "audio_provider": audio_provider, "video_model": video_model}, ...)

# блок статуса done (строка 188) — кнопка «Скачать»:
if job.get("final_video_url"):
    st.link_button("⬇ Скачать видео", job["final_video_url"])
    st.video(job["final_video_url"])
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_produce_job_status_url.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add backend/api/screenwriter.py frontend/screenwriter_app.py tests/test_produce_job_status_url.py
git commit -m "feat(studio): final_video_url в статусе + селекторы провайдера и кнопка Скачать"
```

---

## Task 12: E2E smoke (2 сцены, Seedance) — ручная приёмка

**Files:** нет новых файлов — ручной прогон на боевом/локальном стенде.

**Предусловие (H3 — дешёвая проверка ДО полного E2E):** один `POST {base}/videos` с `image_url` = свежий `upload_file`-URL (redpandaai) для Seedance → убедиться, что 202 `{id}` и статус доходит до `completed`. Если redpandaai-URL не принимается — блокер image→video, чинить до smoke (в бэклоге спеки).

- [ ] **Step 1: Prerequisites**

Run (в worktree): `alembic upgrade head` — обе новые ревизии применены.
Run: `pytest tests/test_openrouter_media_client.py tests/test_voice_casting.py tests/test_provider_flags_flow.py tests/test_media_nodes_provider_branch.py tests/test_produce_job_status_url.py -v`
Expected: всё зелёное (юнит-моки как ворота перед тратой кредитов).

- [ ] **Step 2: H3 probe (один вызов, копейки)**

Собрать короткий скрипт-проверку: `upload_file(<любой png>)` → URL → `POST /videos {model: bytedance/seedance-1-5-pro, image_url, duration:5, aspect_ratio:"9:16"}` через CF-прокси с Bearer → poll до `completed` → `GET /content?index=0` с Bearer → mp4 ненулевой.
Expected: mp4 скачан. Если 4xx на image_url — стоп, чинить H3.

- [ ] **Step 3: Full OpenRouter smoke (2 сцены)**

В Studio: mode=sales_reels, короткая тема, Кадры=openrouter, Видео=openrouter (Seedance 1.5 Pro), Звук=openrouter. Сгенерить сценарий на 2 сцены → produce.
Expected: job → done, `final_video_url` присутствует.

- [ ] **Step 4: Просмотр глазами (критерий 7 спеки)**

Открыть `final_video_url`. Проверить: картинка/этничность (славянская), немое видео без чужой болтовни, русский голос НЕ обрезан (H4), субтитры по репликам, кнопка «Скачать» скачивает файл.
Expected: все пункты ок. Полный Wan-ролик — только после зелёного этого шага.

- [ ] **Step 5: No commit** (ручная приёмка). Зафиксировать результат в комментарии PR/сообщении Михаилу.

---

## Self-Review

**Spec coverage:**
- Секция 1 (модель данных, 4 флага, миграции) → Tasks 6, 7, 8, 9. ✓
- Секция 2 (OpenRouterMediaClient async, create_and_wait, H1/H2/H4, _transport_for_test) → Tasks 2, 3, 4. ✓
- Секция 3 (ветвление 4 узлов, H3, H5, muted, music_clip на KIE) → Task 10. ✓
- Секция 4 (голоса в касте F1, закадр F3, U1, fallback R3) → Tasks 5, 10, 9 (assign_voices provider). ✓
- Секция 5 (Studio UI, final_video_url, границы) → Task 11. ✓
- Критерии 1-7 → Tasks 2-4 (1), 6-7 (2), 8-9 (3), 10 (4), 5+9 (5), 11 (6), 12 (7). ✓
- Риски R1 (Bearer) → Task 4; R5/H3 → Task 12 step 2; R6/H4 → Task 3; R7/U1 → Task 11 UI (осознанно); R2 (graceful default) → Tasks 6/7 server_default; R4 (no tail) → Task 10 примечание. ✓

**Placeholder scan:** код в каждом шаге реальный. Единственное намеренное «дозаполнить по факту» — фикстура `_voice_state` в Task 10 Step 1 (стейт узла громоздкий; указано использовать существующие фикстуры `test_b2a_media_nodes.py`). Прежние `max_wait/poll_interval` KIE-видео помечены `...` там, где значения берутся из текущего кода без изменений (регресс-строки KIE — копировать как есть).

**Type consistency:** `create_and_wait(*, model, input, max_wait, poll_interval) -> tuple[str, str]` идентична в Tasks 2-4 и в вызовах Task 10. `assign_voices(cast, *, provider)` — Task 5 определяет, Task 9 вызывает. Флаги `image_provider/video_provider_platform/audio_provider/video_model` — одни и те же имена во всех Tasks 6-11.
