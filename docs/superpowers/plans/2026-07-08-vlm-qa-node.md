# VLM-QA-узел: авто-отбраковка и retry артефактных клипов — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Добавить в граф генератора B2a узел VLM-QA, который оценивает немые сцены на артефакты (морфинг/лишние пальцы/фликер), бракует по score и перегенерирует с новым seed, финализируя лучший дубль.

**Architecture:** Подход B — отдельный `qa_scene_node` после `generate_videos` с условным обратным ребром retry. Судья — тонкий модуль `qa_judge.py` на vision-роутере (аддитивно расширенном). Реюз паттернов `qa_brightness_node` (probe→errors→graceful) и `partial(..., probe=...)` для инъекции моков.

**Tech Stack:** Python 3.11, LangGraph (StateGraph + add_conditional_edges), httpx, ffmpeg (subprocess), pytest, OpenRouter через CF-прокси.

## Global Constraints

- Работа ТОЛЬКО в worktree `.worktrees/video-artifacts` на ветке `fix/video-artifacts`. Не трогать основное дерево и `fix/b1-director-e2e`.
- Никаких `git checkout`/`git switch`.
- Все внешние вызовы в try-except, graceful (система не падает при сбое стороннего API) — канон CLAUDE.md.
- Type hinting обязателен; docstrings Google Style.
- Расширение `llm_router` строго аддитивно: `images=None` → нулевая регрессия существующих текстовых вызовов.
- QA — только для НЕМЫХ (`muted=True`) сцен. Говорящие (avatar) не оцениваются.
- Тесты на моках (KIE/router/ffmpeg инъектируются), реальную сеть не дёргаем.
- **Async-тесты — паттерн проекта БЕЗ `pytest-asyncio`** (он не установлен): async-функции зовём через `asyncio.run(...)`, моки — `unittest.mock.AsyncMock`. НЕ использовать `@pytest.mark.asyncio` / `async def test_*` / `await` в тестах. Каждый тест-файл начинается с `import asyncio`. Пример: вместо `async def test_x(): out = await node(state)` пиши `def test_x(): out = asyncio.run(node(state))`. Образец — `tests/test_content_nodes.py`.
- Дефолты конфига: `QA_ENABLED=True`, `QA_SCORE_THRESHOLD=6`, `QA_RETRY_BUDGET=4`, `QA_MAX_ATTEMPTS_PER_SCENE=2`, `QA_FRAMES_PER_SCENE=3`, `QA_VISION_TASK="vision"`.

## File Structure

- `backend/core/llm_router.py` — MODIFY: task_type `"vision"` в `_build_chains`; параметр `images` в `acomplete`; аннотация `messages` → `list[dict[str, Any]]`.
- `backend/agents/content/factory/media_config.py` — MODIFY: константы QA_*.
- `backend/agents/content/factory/qa_judge.py` — CREATE: `extract_frames`, `frames_to_b64`, `judge_scene`.
- `backend/agents/content/factory/media_state.py` — MODIFY: поля `scene_scores`, `qa_retry_budget`, `retry_indices`, `scene_attempts`.
- `backend/agents/content/factory/media_nodes.py` — MODIFY: `generate_videos_node` учит `retry_indices`+seed+джиттер; новый `qa_scene_node`; `_route_after_qa`.
- `backend/agents/content/factory/generator_graph.py` — MODIFY: вставить `qa_scene` + conditional edge в оба билдера; новые поля в оба `initial`.
- Тесты: `tests/test_qa_judge.py`, `tests/test_qa_scene_node.py`, `tests/test_router_vision.py`, `tests/test_generator_retry.py`.

---

### Task 1: Vision-расширение llm_router

**Files:**
- Modify: `backend/core/llm_router.py` (`_build_chains` ~line 56; `acomplete` ~line 243; `_call_one`/`_call_openrouter` аннотации)
- Test: `tests/test_router_vision.py`

**Interfaces:**
- Consumes: существующий `acomplete`, `MODEL_CHAINS`, `_call_openrouter`.
- Produces: `acomplete(prompt, task_type="vision", images: list[str] | None = None, response_format=...) -> str`. `images` — список base64-строк PNG (без префикса data-URI; оборачивается внутри). `MODEL_CHAINS["vision"]` существует.

- [ ] **Step 1: Написать падающий тест на сборку мультимодального payload**

```python
# tests/test_router_vision.py
import asyncio
from backend.core import llm_router


def test_vision_chain_exists():
    assert "vision" in llm_router.MODEL_CHAINS
    assert len(llm_router.MODEL_CHAINS["vision"]) >= 1


def test_acomplete_images_builds_multimodal(monkeypatch):
    captured = {}

    async def fake_call_one(model, messages, *a, **kw):
        captured["messages"] = messages
        return '{"ok": true}'

    monkeypatch.setattr(llm_router, "_call_one", fake_call_one)
    r = llm_router.LLMRouter()
    out = asyncio.run(r.acomplete("оцени", task_type="vision", images=["QUJD"]))
    user = captured["messages"][-1]
    assert user["role"] == "user"
    # мультимодальный контент-массив
    assert isinstance(user["content"], list)
    kinds = [part["type"] for part in user["content"]]
    assert "text" in kinds and "image_url" in kinds
    img = next(p for p in user["content"] if p["type"] == "image_url")
    assert img["image_url"]["url"].startswith("data:image/png;base64,QUJD")
    assert out == '{"ok": true}'


def test_acomplete_no_images_unchanged(monkeypatch):
    captured = {}

    async def fake_call_one(model, messages, *a, **kw):
        captured["messages"] = messages
        return "text-ok"

    monkeypatch.setattr(llm_router, "_call_one", fake_call_one)
    r = llm_router.LLMRouter()
    out = asyncio.run(r.acomplete("привет", task_type="fast"))
    # старое поведение: content — строка
    assert captured["messages"][-1]["content"] == "привет"
    assert out == "text-ok"
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.worktrees/video-artifacts && python -m pytest tests/test_router_vision.py -v`
Expected: FAIL (`"vision"` нет в MODEL_CHAINS; `acomplete` не принимает `images`).

- [ ] **Step 3: Добавить vision-цепочку в `_build_chains`**

В `_build_chains()`, в словарь `chains` (после `"consultant"`), добавить:

```python
        # VLM-судья QA (артефакты видео). Мультимодальные модели, живые на
        # OpenRouter (проверка 2026-06-30): gemini-2.5-flash (быстро/дёшево)
        # → claude-sonnet-4.5 (fallback). Yandex НЕ добавляем — vision не умеет.
        "vision": [
            "openrouter/google/gemini-2.5-flash",
            "openrouter/anthropic/claude-sonnet-4.5",
        ],
```

- [ ] **Step 4: Добавить параметр `images` в `acomplete`**

В сигнатуре `acomplete` добавить параметр (после `metadata`):

```python
        images: list[str] | None = None,
```

Заменить блок построения `messages` (сразу после `chain = MODEL_CHAINS.get(...)`):

```python
        if images:
            user_content: Any = [{"type": "text", "text": prompt}] + [
                {"type": "image_url",
                 "image_url": {"url": f"data:image/png;base64,{b64}"}}
                for b64 in images
            ]
        else:
            user_content = prompt
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]
```

Обновить аннотацию `_call_one` и `_call_openrouter`: параметр `messages: list[dict[str, Any]]` (был `list[dict[str, str]]`). `Any` уже импортирован (используется в `response_format`).

- [ ] **Step 5: Запустить тесты — убедиться, что проходят**

Run: `python -m pytest tests/test_router_vision.py -v`
Expected: PASS (3 теста).

- [ ] **Step 6: Регресс — существующие тесты роутера зелёные**

Run: `python -m pytest tests/ -k "router or llm" -v`
Expected: PASS (существующие + новые).

- [ ] **Step 7: Commit**

```bash
git add backend/core/llm_router.py tests/test_router_vision.py
git commit -m "feat(llm-router): vision task_type + мультимодальный images в acomplete

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 2: Конфиг QA + модуль судьи qa_judge

**Files:**
- Modify: `backend/agents/content/factory/media_config.py` (в конец)
- Create: `backend/agents/content/factory/qa_judge.py`
- Test: `tests/test_qa_judge.py`

**Interfaces:**
- Consumes: `acomplete(images=...)` из Task 1; `cfg.QA_*`.
- Produces:
  - `extract_frames(video_path: str, n: int) -> list[str]` — пути к PNG-кадрам (смещённым к движению). Пустой список при сбое.
  - `frames_to_b64(paths: list[str]) -> list[str]` — base64 PNG.
  - `async judge_scene(frames_b64: list[str], *, router, scene_desc: str, threshold: int) -> dict` — `{"score": int, "verdict": "ok"|"reject", "reasons": list[str]}`. При любом сбое/не-JSON → `{"score": threshold, "verdict": "ok", "reasons": ["qa: судья недоступен"]}` (graceful).

- [ ] **Step 1: Написать падающий тест judge_scene (парсинг + graceful)**

```python
# tests/test_qa_judge.py
import asyncio
from backend.agents.content.factory import qa_judge


class FakeRouter:
    def __init__(self, reply): self._reply = reply
    async def acomplete(self, prompt, **kw):
        assert kw.get("images"), "судье должны прийти кадры"
        assert kw.get("task_type") == "vision"
        return self._reply


def test_judge_parses_reject():
    r = FakeRouter('{"score": 3, "verdict": "reject", "reasons": ["морфинг лица"]}')
    out = asyncio.run(qa_judge.judge_scene(["QUJD"], router=r, scene_desc="заезд машины", threshold=6))
    assert out["verdict"] == "reject"
    assert out["score"] == 3
    assert "морфинг лица" in out["reasons"]


def test_judge_below_threshold_is_reject():
    r = FakeRouter('{"score": 5, "verdict": "ok", "reasons": []}')
    out = asyncio.run(qa_judge.judge_scene(["QUJD"], router=r, scene_desc="x", threshold=6))
    # score < threshold перекрывает verdict модели → reject
    assert out["verdict"] == "reject"


def test_judge_non_json_graceful():
    r = FakeRouter("Error: цепочка моделей исчерпана")
    out = asyncio.run(qa_judge.judge_scene(["QUJD"], router=r, scene_desc="x", threshold=6))
    assert out["verdict"] == "ok"  # graceful: не роняем ролик
```

- [ ] **Step 2: Запустить — падает**

Run: `python -m pytest tests/test_qa_judge.py -v`
Expected: FAIL (модуль `qa_judge` не существует).

- [ ] **Step 3: Добавить QA-константы в media_config.py**

В конец `media_config.py`:

```python

# ── VLM-QA артефактов (Sprint video-artifacts) ──────────────────────────
QA_ENABLED = True              # мастер-выключатель; False → узел проходит насквозь
QA_SCORE_THRESHOLD = 6         # score < порога → reject
QA_RETRY_BUDGET = 4            # глобальный лимит перегенераций на ролик
QA_MAX_ATTEMPTS_PER_SCENE = 2  # лимит попыток на одну сцену
QA_FRAMES_PER_SCENE = 3        # кадров на оценку (смещены к движению)
QA_VISION_TASK = "vision"      # task_type роутера для судьи
```

- [ ] **Step 4: Реализовать qa_judge.py**

```python
"""VLM-судья QA: извлекает кадры немой сцены и оценивает артефакты.

Кадры берутся со смещением к движению (переходы, не статика) — там виднее
морфинг/лишние конечности/фликер (идея DVAR). Один vision-вызов роутера →
строгий JSON. Любой сбой трактуется как ok (graceful, канон qa_brightness).
"""
from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path

from loguru import logger

_JUDGE_SYSTEM = (
    "Ты — строгий QA-контролёр AI-видео. Оцени кадры одной сцены на артефакты: "
    "морфинг/деформация объектов, лишние или искажённые конечности и пальцы, "
    "фликер/мерцание между кадрами, «плывущий» нестабильный персонаж. "
    "Верни СТРОГО JSON без пояснений: "
    '{"score": <0-10>, "verdict": "ok"|"reject", "reasons": [<строки>]}. '
    "score 10 — идеально, 0 — грубые артефакты."
)


def extract_frames(video_path: str, n: int) -> list[str]:
    """Извлекает n кадров, смещённых к движению (начало/середина/конец−).

    Args:
        video_path: путь к mp4.
        n: сколько кадров.

    Returns:
        Список путей к PNG (пустой при сбое — graceful).
    """
    src = Path(video_path)
    if not src.exists():
        return []
    try:
        dur = _probe_duration(video_path)
    except Exception as e:  # noqa: BLE001
        logger.warning("qa extract_frames probe failed: {}", e)
        return []
    if dur <= 0:
        return []
    # смещённые к движению точки: 0.1s, равномерная середина, dur-0.2s
    if n <= 1:
        stamps = [dur / 2]
    else:
        head, tail = 0.1, max(0.1, dur - 0.2)
        step = (tail - head) / (n - 1)
        stamps = [head + step * i for i in range(n)]
    out: list[str] = []
    for i, ts in enumerate(stamps):
        dest = src.with_name(f"{src.stem}_qa{i}.png")
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-ss", f"{ts:.2f}", "-i", video_path,
                 "-frames:v", "1", str(dest)],
                check=True, capture_output=True,
            )
            if dest.exists():
                out.append(str(dest))
        except Exception as e:  # noqa: BLE001
            logger.warning("qa extract frame {} failed: {}", i, e)
    return out


def _probe_duration(path: str) -> float:
    """Длительность через ffprobe (сек)."""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        check=True, capture_output=True, text=True,
    )
    return float(r.stdout.strip())


def frames_to_b64(paths: list[str]) -> list[str]:
    """PNG-файлы → base64-строки (без data-URI префикса)."""
    out: list[str] = []
    for p in paths:
        try:
            out.append(base64.b64encode(Path(p).read_bytes()).decode())
        except Exception as e:  # noqa: BLE001
            logger.warning("qa b64 {} failed: {}", p, e)
    return out


async def judge_scene(
    frames_b64: list[str], *, router, scene_desc: str, threshold: int,
) -> dict:
    """Оценивает кадры сцены. Graceful: любой сбой → ok.

    Args:
        frames_b64: base64-кадры.
        router: LLMRouter с acomplete(images=...).
        scene_desc: краткое описание сцены (контекст промпта).
        threshold: score ниже → reject (перекрывает verdict модели).

    Returns:
        {"score": int, "verdict": "ok"|"reject", "reasons": list[str]}.
    """
    graceful = {"score": threshold, "verdict": "ok",
                "reasons": ["qa: судья недоступен"]}
    if not frames_b64:
        return graceful
    try:
        raw = asyncio.run(router.acomplete()
            f"Сцена: {scene_desc}. Оцени кадры.",
            task_type="vision",
            system_prompt=_JUDGE_SYSTEM,
            images=frames_b64,
            response_format={"type": "json_object"},
            max_tokens=400,
        )
        data = json.loads(raw)
        score = int(data.get("score", threshold))
        reasons = list(data.get("reasons") or [])
        verdict = "reject" if score < threshold else data.get("verdict", "ok")
        if verdict not in ("ok", "reject"):
            verdict = "ok"
        return {"score": score, "verdict": verdict, "reasons": reasons}
    except Exception as e:  # noqa: BLE001 — graceful QA
        logger.warning("qa judge_scene failed: {}", e)
        return graceful
```

- [ ] **Step 5: Запустить тесты judge — проходят**

Run: `python -m pytest tests/test_qa_judge.py -v`
Expected: PASS (3 теста).

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/factory/media_config.py backend/agents/content/factory/qa_judge.py tests/test_qa_judge.py
git commit -m "feat(content-factory): qa_judge — VLM-судья артефактов + QA-конфиг

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 3: Поля состояния GeneratorState

**Files:**
- Modify: `backend/agents/content/factory/media_state.py`
- Modify: `backend/agents/content/factory/generator_graph.py` (оба `initial` в `run` и `run_full`)
- Test: `tests/test_generator_retry.py` (создаём с одним тестом инициализации)

**Interfaces:**
- Produces: `GeneratorState` содержит `scene_scores: list[dict]`, `qa_retry_budget: int`, `retry_indices: list[int]`, `scene_attempts: dict[int, int]`.

- [ ] **Step 1: Написать падающий тест на инициализацию state**

```python
# tests/test_generator_retry.py
from backend.agents.content.factory.media_state import GeneratorState


def test_state_has_qa_fields():
    # TypedDict: проверяем, что ключи объявлены в аннотациях
    keys = GeneratorState.__annotations__
    assert "scene_scores" in keys
    assert "qa_retry_budget" in keys
    assert "retry_indices" in keys
    assert "scene_attempts" in keys
```

- [ ] **Step 2: Запустить — падает**

Run: `python -m pytest tests/test_generator_retry.py::test_state_has_qa_fields -v`
Expected: FAIL (ключей нет).

- [ ] **Step 3: Добавить поля в GeneratorState**

В `media_state.py`, в `class GeneratorState`, после `errors: list[str]` (в конце блока «наработанные ассеты»):

```python
    # QA-петля (video-artifacts)
    scene_scores: list[dict]      # [{index, take, score, verdict, reasons, path}]
    qa_retry_budget: int          # глобальный остаток перегенераций на ролик
    retry_indices: list[int]      # какие сцены перегенерировать (пусто → все)
    scene_attempts: dict[int, int]  # index → номер попытки
```

- [ ] **Step 4: Добавить поля в оба `initial` в generator_graph.py**

В `run()` и в `run_full()` в словарь `initial` (после `"errors": [],`) добавить в обоих местах:

```python
        "scene_scores": [], "qa_retry_budget": cfg.QA_RETRY_BUDGET,
        "retry_indices": [], "scene_attempts": {},
```

- [ ] **Step 5: Запустить тест — проходит**

Run: `python -m pytest tests/test_generator_retry.py::test_state_has_qa_fields -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/factory/media_state.py backend/agents/content/factory/generator_graph.py tests/test_generator_retry.py
git commit -m "feat(content-factory): поля QA-петли в GeneratorState

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 4: generate_videos_node учит retry_indices + seed + джиттер

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py` (`generate_videos_node` ~line 211)
- Test: `tests/test_generator_retry.py` (добавить тесты)

**Interfaces:**
- Consumes: `GeneratorState` с `retry_indices`, `scene_attempts` (Task 3).
- Produces: `generate_videos_node` при непустом `retry_indices` генерит ТОЛЬКО эти сцены (остальные `scene_videos` сохраняет), кладёт `seed = base_seed(storyboard_id, index) + attempt` в payload немых сцен, а при `attempt >= 1` добавляет джиттер-хвост в промпт. Сохраняет дубли как `scene_{i}_take{attempt}.mp4`.

- [ ] **Step 1: Написать падающие тесты (селективность + seed)**

```python
# tests/test_generator_retry.py — ДОБАВИТЬ
import asyncio
from backend.agents.content.factory import media_nodes


class FakeKie:
    def __init__(self): self.calls = []
    async def create_and_wait(self, *, model, input, max_wait, poll_interval):
        self.calls.append(input)
        return ("http://x/clip.mp4", "task-1")


def _brief(n_scenes):
    # минимальный объект brief с немыми сценами
    from types import SimpleNamespace
    scenes = [SimpleNamespace(index=i, dialogue=None, motion="m",
                              visual_desc="v", ) for i in range(n_scenes)]
    return SimpleNamespace(scenes=scenes)


def test_retry_indices_selective(monkeypatch, tmp_path):
    # при retry_indices=[1] трогаем только сцену 1, сцена 0 сохраняется
    monkeypatch.setattr(media_nodes, "_download", _fake_download)
    monkeypatch.setattr(media_nodes.cfg, "MEDIA_DIR", tmp_path)
    kie = FakeKie()
    state = _base_state(_brief(2))
    state["retry_indices"] = [1]
    state["scene_videos"] = [
        {"index": 0, "path": "OLD0.mp4", "task_id": "t", "status": "ok", "muted": True},
        {"index": 1, "path": None, "task_id": None, "status": "failed", "muted": True},
    ]
    state["scene_attempts"] = {1: 1}
    out = asyncio.run(media_nodes.generate_videos_node(state, client=kie))
    by_idx = {v["index"]: v for v in out["scene_videos"]}
    assert by_idx[0]["path"] == "OLD0.mp4"          # не тронули
    assert by_idx[1]["path"] and by_idx[1]["path"] != "OLD0.mp4"  # перегенерили
    assert len(kie.calls) == 1                       # ровно одна генерация


def test_seed_varies_with_attempt(monkeypatch, tmp_path):
    monkeypatch.setattr(media_nodes, "_download", _fake_download)
    monkeypatch.setattr(media_nodes.cfg, "MEDIA_DIR", tmp_path)
    kie = FakeKie()
    state = _base_state(_brief(1))
    state["retry_indices"] = [0]
    state["scene_attempts"] = {0: 2}
    asyncio.run(media_nodes.generate_videos_node(state, client=kie))
    assert "seed" in kie.calls[0]
```

Хелперы (добавить в файл теста, если ещё нет):

```python
async def _fake_download(url, dest):
    from pathlib import Path
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    Path(dest).write_bytes(b"x")


def _base_state(brief):
    return {
        "storyboard_id": "sb-1", "niche": "test", "topic": "",
        "video_provider": "veo", "subtitles_enabled": False, "brief": brief,
        "scene_prompts": [], "scene_voices": [], "ref_frames": {},
        "scene_frames": [], "scene_videos": [], "music_path": None,
        "final_video_path": None, "draft_id": None, "errors": [],
        "scene_scores": [], "qa_retry_budget": 4, "retry_indices": [],
        "scene_attempts": {},
    }
```

- [ ] **Step 2: Запустить — падает**

Run: `python -m pytest tests/test_generator_retry.py -k "retry_indices or seed_varies" -v`
Expected: FAIL (узел не знает про retry_indices/seed).

- [ ] **Step 3: Реализовать selective retry + seed в generate_videos_node**

В `media_nodes.py` добавить хелперы над `generate_videos_node`:

```python
def _base_seed(storyboard_id: str | None, index: int) -> int:
    """Детерминированный seed от (storyboard_id, index) → воспроизводимость."""
    import zlib
    return zlib.crc32(f"{storyboard_id}:{index}".encode()) % 100000


_JITTER = ", clean anatomy, stable motion, no distortion"
```

В `generate_videos_node`, в начале (после `errors = list(...)`), добавить фильтр и сохранить старые видео:

```python
    retry_set = set(state.get("retry_indices") or [])
    prev_videos = {v["index"]: v for v in state.get("scene_videos", [])}
    attempts = state.get("scene_attempts") or {}
```

В цикле `for sc in brief.scenes:` первой строкой:

```python
        if retry_set and sc.index not in retry_set:
            # не в списке на перегенерацию — сохраняем прежний результат
            if sc.index in prev_videos:
                videos.append(prev_videos[sc.index])
            # continuity: прежнее немое видео остаётся источником last-frame
            old = prev_videos.get(sc.index)
            if old and old.get("muted") and old.get("path"):
                prev_silent_path = old["path"]
            continue
```

В ветке немой сцены (`else:` где `payload = {...}`), после сборки `payload`, добавить seed+джиттер:

```python
                attempt = attempts.get(sc.index, 0)
                payload["seed"] = _base_seed(state["storyboard_id"], sc.index) + attempt
                if attempt >= 1:
                    payload["prompt"] = payload.get("prompt", "") + _JITTER
```

Заменить путь сохранения дубля (`dest = cfg.MEDIA_DIR / ... / f"scene_{sc.index}.mp4"`) на take-суффикс:

```python
            attempt = attempts.get(sc.index, 0)
            dest = cfg.MEDIA_DIR / state["niche"] / f"scene_{sc.index}_take{attempt}.mp4"
```

- [ ] **Step 4: Запустить тесты — проходят**

Run: `python -m pytest tests/test_generator_retry.py -k "retry_indices or seed_varies" -v`
Expected: PASS.

- [ ] **Step 5: Регресс — существующие тесты генератора**

Run: `python -m pytest tests/ -k "generator or media_nodes or content" -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/factory/media_nodes.py tests/test_generator_retry.py
git commit -m "feat(content-factory): selective retry по retry_indices + seed/джиттер в generate_videos

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 5: qa_scene_node + _route_after_qa + выбор лучшего дубля

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py` (новые `qa_scene_node`, `_route_after_qa`)
- Test: `tests/test_qa_scene_node.py`

**Interfaces:**
- Consumes: `judge_scene`, `extract_frames`, `frames_to_b64` из `qa_judge` (Task 2); `cfg.QA_*`; `GeneratorState`.
- Produces:
  - `async qa_scene_node(state, *, judge=qa_judge.judge_scene, extract=qa_judge.extract_frames) -> dict` — оценивает НЕМЫЕ сцены с `path`, копит `scene_scores`, обновляет `scene_attempts`, выставляет `retry_indices` (бракованные с остатком попыток), декрементит `qa_retry_budget`, финализирует лучший дубль в `scene_videos` для сцен без retry. При `QA_ENABLED=False` — passthrough.
  - `_route_after_qa(state) -> str` — `"generate_videos"` если `retry_indices` непусто, иначе `"generate_music"`.

- [ ] **Step 1: Написать падающие тесты (routing + best-take + passthrough)**

```python
# tests/test_qa_scene_node.py
import asyncio
from backend.agents.content.factory import media_nodes


def _state(scene_videos, budget=4, scores=None, attempts=None):
    return {
        "storyboard_id": "sb", "niche": "test", "topic": "", "video_provider": "veo",
        "subtitles_enabled": False, "brief": None, "scene_prompts": [],
        "scene_voices": [], "ref_frames": {}, "scene_frames": [],
        "scene_videos": scene_videos, "music_path": None, "final_video_path": None,
        "draft_id": None, "errors": [], "scene_scores": scores or [],
        "qa_retry_budget": budget, "retry_indices": [], "scene_attempts": attempts or {},
    }


def test_qa_rejects_and_sets_retry(monkeypatch):
    async def fake_judge(frames, **kw):
        return {"score": 3, "verdict": "reject", "reasons": ["морфинг"]}
    monkeypatch.setattr(media_nodes.qa_judge, "extract_frames", lambda p, n: ["f.png"])
    monkeypatch.setattr(media_nodes.qa_judge, "frames_to_b64", lambda p: ["QUJD"])
    state = _state([{"index": 0, "path": "s0_take0.mp4", "task_id": "t",
                     "status": "ok", "muted": True}])
    out = asyncio.run(media_nodes.qa_scene_node(state, judge=fake_judge))
    assert 0 in out["retry_indices"]            # забракована → в retry
    assert out["qa_retry_budget"] == 3          # бюджет декрементнут
    assert out["scene_attempts"][0] == 1
    assert media_nodes._route_after_qa({**state, **out}) == "generate_videos"


def test_qa_ok_routes_to_music(monkeypatch):
    async def fake_judge(frames, **kw):
        return {"score": 9, "verdict": "ok", "reasons": []}
    monkeypatch.setattr(media_nodes.qa_judge, "extract_frames", lambda p, n: ["f.png"])
    monkeypatch.setattr(media_nodes.qa_judge, "frames_to_b64", lambda p: ["QUJD"])
    state = _state([{"index": 0, "path": "s0_take0.mp4", "task_id": "t",
                     "status": "ok", "muted": True}])
    out = asyncio.run(media_nodes.qa_scene_node(state, judge=fake_judge))
    assert out["retry_indices"] == []
    assert media_nodes._route_after_qa({**state, **out}) == "generate_music"


def test_qa_budget_exhausted_picks_best_take(monkeypatch):
    # бюджет 0: не отправляем в retry, берём лучший дубль по score
    async def fake_judge(frames, **kw):
        return {"score": 4, "verdict": "reject", "reasons": ["x"]}
    monkeypatch.setattr(media_nodes.qa_judge, "extract_frames", lambda p, n: ["f.png"])
    monkeypatch.setattr(media_nodes.qa_judge, "frames_to_b64", lambda p: ["QUJD"])
    state = _state(
        [{"index": 0, "path": "s0_take1.mp4", "task_id": "t", "status": "ok", "muted": True}],
        budget=0,
        scores=[{"index": 0, "take": 0, "score": 7, "verdict": "reject",
                 "reasons": [], "path": "s0_take0.mp4"}],
    )
    out = asyncio.run(media_nodes.qa_scene_node(state, judge=fake_judge))
    assert out["retry_indices"] == []                       # бюджета нет
    by_idx = {v["index"]: v for v in out["scene_videos"]}
    assert by_idx[0]["path"] == "s0_take0.mp4"              # take0(7) > take1(4)
    assert any("qa[0]" in e for e in out["errors"])         # аудит-запись


def test_qa_disabled_passthrough(monkeypatch):
    monkeypatch.setattr(media_nodes.cfg, "QA_ENABLED", False)
    state = _state([{"index": 0, "path": "s0.mp4", "task_id": "t",
                     "status": "ok", "muted": True}])
    out = asyncio.run(media_nodes.qa_scene_node(state))
    assert out.get("retry_indices", []) == []
    assert media_nodes._route_after_qa({**state, **out}) == "generate_music"


def test_qa_skips_talking_scenes(monkeypatch):
    called = {"n": 0}
    async def fake_judge(frames, **kw):
        called["n"] += 1
        return {"score": 3, "verdict": "reject", "reasons": []}
    monkeypatch.setattr(media_nodes.qa_judge, "extract_frames", lambda p, n: ["f.png"])
    monkeypatch.setattr(media_nodes.qa_judge, "frames_to_b64", lambda p: ["QUJD"])
    state = _state([{"index": 0, "path": "s0.mp4", "task_id": "t",
                     "status": "ok", "muted": False}])   # говорящая
    out = asyncio.run(media_nodes.qa_scene_node(state, judge=fake_judge))
    assert called["n"] == 0                                # судью не звали
    assert out["retry_indices"] == []
```

- [ ] **Step 2: Запустить — падает**

Run: `python -m pytest tests/test_qa_scene_node.py -v`
Expected: FAIL (`qa_scene_node`/`_route_after_qa` не существуют).

- [ ] **Step 3: Импортировать qa_judge в media_nodes**

В шапку `media_nodes.py` (рядом с `from ... import media_config as cfg`):

```python
from backend.agents.content.factory import qa_judge
```

- [ ] **Step 4: Реализовать qa_scene_node и _route_after_qa**

Добавить в `media_nodes.py` (после `generate_videos_node`):

```python
def _best_take(scores: list[dict], index: int, current: dict) -> dict:
    """Возвращает scene_video-запись с максимальным score среди дублей сцены.

    Args:
        scores: накопленные scene_scores.
        index: индекс сцены.
        current: текущая (последняя) scene_video-запись сцены.

    Returns:
        scene_video-dict лучшего дубля (path/score).
    """
    takes = [s for s in scores if s["index"] == index and s.get("path")]
    if not takes:
        return current
    best = max(takes, key=lambda s: s.get("score", -1))
    return {**current, "path": best["path"]}


async def qa_scene_node(
    state: GeneratorState, *,
    judge=qa_judge.judge_scene,
    extract=qa_judge.extract_frames,
) -> dict:
    """VLM-QA немых сцен: оценка → retry бракованных → финал лучшего дубля.

    Только НЕМЫЕ (muted=True) сцены с path. При QA_ENABLED=False — passthrough.
    Graceful: сбой судьи трактуется как ok (внутри judge_scene).

    Args:
        state: GeneratorState.
        judge: инъектируемый судья (тест подменяет).
        extract: инъектируемый извлекатель кадров.

    Returns:
        dict с scene_scores, retry_indices, qa_retry_budget, scene_attempts,
        scene_videos (финализированные), errors.
    """
    errors = list(state["errors"])
    if not cfg.QA_ENABLED:
        return {"retry_indices": [], "errors": errors}

    scores = list(state["scene_scores"])
    attempts = dict(state["scene_attempts"])
    budget = state["qa_retry_budget"]
    videos = {v["index"]: v for v in state["scene_videos"]}
    reject_pending: list[int] = []

    for idx, v in videos.items():
        if v.get("muted") is not True or not v.get("path"):
            continue  # говорящие / failed — не оцениваем
        frames = qa_judge.frames_to_b64(extract(v["path"], cfg.QA_FRAMES_PER_SCENE))
        verdict = asyncio.run(judge()
            frames, router=_qa_router(), scene_desc=state["niche"],
            threshold=cfg.QA_SCORE_THRESHOLD,
        )
        attempt = attempts.get(idx, 0)
        scores.append({"index": idx, "take": attempt, "score": verdict["score"],
                       "verdict": verdict["verdict"], "reasons": verdict["reasons"],
                       "path": v["path"]})
        if verdict["verdict"] == "reject":
            can_retry = budget > 0 and attempt + 1 < cfg.QA_MAX_ATTEMPTS_PER_SCENE
            if can_retry:
                reject_pending.append(idx)
                attempts[idx] = attempt + 1
                budget -= 1
            else:
                # исчерпали — берём лучший дубль, пишем аудит
                best = _best_take(scores, idx, v)
                videos[idx] = best
                errors.append(
                    f"qa[{idx}]: принят дубль score={max(s['score'] for s in scores if s['index']==idx)}"
                    f" после {attempt+1} попыток (порог {cfg.QA_SCORE_THRESHOLD} не достигнут)")
        else:
            videos[idx] = _best_take(scores, idx, v)  # ok — тоже лучший из имеющихся

    return {
        "scene_scores": scores, "scene_attempts": attempts,
        "qa_retry_budget": budget, "retry_indices": reject_pending,
        "scene_videos": list(videos.values()), "errors": errors,
    }


def _route_after_qa(state: GeneratorState) -> str:
    """Развилка после QA: есть что перегенерить → generate_videos, иначе music."""
    return "generate_videos" if state.get("retry_indices") else "generate_music"
```

Добавить хелпер создания роутера для судьи (рядом с `_load_kie_client` в graph — но роутер нужен в узле; создаём в media_nodes):

```python
def _qa_router():
    """LLMRouter для судьи (ленивый импорт — не тянуть в модульный уровень)."""
    from backend.core.llm_router import LLMRouter
    return LLMRouter()
```

- [ ] **Step 5: Запустить тесты — проходят**

Run: `python -m pytest tests/test_qa_scene_node.py -v`
Expected: PASS (5 тестов).

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/factory/media_nodes.py tests/test_qa_scene_node.py
git commit -m "feat(content-factory): qa_scene_node + _route_after_qa + выбор лучшего дубля

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 6: Вплести qa_scene в граф (оба билдера) + E2E-smoke

**Files:**
- Modify: `backend/agents/content/factory/generator_graph.py` (`_build_graph` и `_build_full_graph`)
- Test: `tests/test_generator_retry.py` (E2E happy-path с одним retry)

**Interfaces:**
- Consumes: `qa_scene_node`, `_route_after_qa` (Task 5).
- Produces: оба графа гоняют `generate_videos → qa_scene ⇄ generate_music`.

- [ ] **Step 1: Написать падающий E2E-тест (мок-судья бракует 1 раз)**

```python
# tests/test_generator_retry.py — ДОБАВИТЬ
def test_graph_one_retry_then_music(monkeypatch, tmp_path):
    """qa бракует сцену на take0, пропускает на take1 → music достигнут."""
    from backend.agents.content.factory import generator_graph, media_nodes

    monkeypatch.setattr(media_nodes, "_download", _fake_download)
    monkeypatch.setattr(media_nodes.cfg, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(media_nodes.qa_judge, "extract_frames", lambda p, n: ["f.png"])
    monkeypatch.setattr(media_nodes.qa_judge, "frames_to_b64", lambda p: ["QUJD"])

    seen = {"n": 0}
    async def fake_judge(frames, **kw):
        seen["n"] += 1
        # первый вызов — reject, дальше ok
        return ({"score": 3, "verdict": "reject", "reasons": ["x"]}
                if seen["n"] == 1 else {"score": 9, "verdict": "ok", "reasons": []})
    # подменяем дефолт узла через partial в билдере — проще пропатчить сам symbol
    monkeypatch.setattr(media_nodes.qa_judge, "judge_scene", fake_judge)

    # стабы для всех прочих узлов, чтобы граф дошёл до qa
    # (load_storyboard/voices/frames — мок через session_factory + FakeKie)
    # ... собирается через generator_graph.run() с client=FakeKie, session_factory=stub
    # см. существующий tests/test_content_graph.py как образец мокинга графа
    assert seen["n"] >= 1  # плейсхолдер-ассерт, заменить на реальный прогон
```

> **Примечание исполнителю:** этот E2E опирается на существующий способ мокинга графа в `tests/test_content_graph.py` — ПЕРЕД реализацией открой его и повтори паттерн подмены `session_factory`/`client` и стабов узлов. Реальный ассерт: `result` содержит `music_path` (или дошёл до `generate_music`), а `scene_scores` содержит записи take0 (reject) и take1 (ok). Замени плейсхолдер-ассерт.

- [ ] **Step 2: Запустить — падает**

Run: `python -m pytest tests/test_generator_retry.py::test_graph_one_retry_then_music -v`
Expected: FAIL (qa_scene ещё не в графе; conditional edge отсутствует).

- [ ] **Step 3: Вплести qa_scene в `_build_graph`**

В `_build_graph`, заменить строку `g.add_edge("generate_videos", "generate_music")` на:

```python
    g.add_node("qa_scene", partial(nodes.qa_scene_node,
                                   judge=nodes.qa_judge.judge_scene,
                                   extract=nodes.qa_judge.extract_frames))
    g.add_edge("generate_videos", "qa_scene")
    g.add_conditional_edges("qa_scene", nodes._route_after_qa,
                            {"generate_videos": "generate_videos",
                             "generate_music": "generate_music"})
```

- [ ] **Step 4: Вплести qa_scene в `_build_full_graph`**

В `_build_full_graph`, аналогично заменить `g.add_edge("generate_videos", "generate_music")` на тот же блок из Step 3.

- [ ] **Step 5: Реализовать реальный E2E (по образцу test_content_graph.py)**

Заменить плейсхолдер-ассерт из Step 1 на реальный прогон `generator_graph.run(...)` с моками (FakeKie, stub session_factory), проверив: результат достиг `generate_music` (есть ключи music-фазы), `scene_scores` содержит take0=reject и take1=ok, `seen["n"] == 2`.

- [ ] **Step 6: Запустить E2E + весь фабричный набор**

Run: `python -m pytest tests/test_generator_retry.py tests/test_qa_scene_node.py tests/test_qa_judge.py tests/test_router_vision.py -v`
Expected: PASS (все).

Run: `python -m pytest tests/ -k "content or factory or generator or router" -v`
Expected: PASS (регресс зелёный).

- [ ] **Step 7: Commit**

```bash
git add backend/agents/content/factory/generator_graph.py tests/test_generator_retry.py
git commit -m "feat(content-factory): qa_scene + условное ребро retry в оба билдера графа B2

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Self-Review

**Spec coverage:**
- VLM-судья немых сцен → Task 2 (qa_judge) + Task 5 (узел). ✓
- Извлечение кадров со смещением к движению → Task 2 `extract_frames`. ✓
- Vision-роутер аддитивно → Task 1. ✓
- Retry seed + джиттер + двухуровневый guard (budget/attempts) → Task 4 + Task 5. ✓
- Выбор лучшего дубля по score → Task 5 `_best_take`. ✓
- Аудит-запись в errors → Task 5. ✓
- Граф оба билдера + условное ребро → Task 6. ✓
- QA_ENABLED passthrough → Task 5 (тест `test_qa_disabled_passthrough`). ✓
- Конфиг-дефолты → Task 2. ✓
- Все 7 тест-целей спеки покрыты (parsing, routing, best-take, selective retry, vision payload, chain-exhausted graceful, E2E). ✓

**Placeholder scan:** E2E-тест в Task 6 содержит осознанный плейсхолдер-ассерт с явной инструкцией заменить его по образцу `test_content_graph.py` (реальный мокинг графа зависит от существующего паттерна, который исполнитель должен прочитать). Все остальные шаги — полный код.

**Type consistency:** `judge_scene(frames_b64, *, router, scene_desc, threshold)` — сигнатура одинакова в Task 2 (определение), Task 5 (вызов), тестах. `_route_after_qa(state) -> str` возвращает строго `"generate_videos"`/`"generate_music"` — совпадает с ключами `add_conditional_edges` в Task 6. `scene_scores`-запись `{index, take, score, verdict, reasons, path}` — одинакова в Task 5 и тестах Task 5. `_best_take(scores, index, current)` — согласовано. ✓
