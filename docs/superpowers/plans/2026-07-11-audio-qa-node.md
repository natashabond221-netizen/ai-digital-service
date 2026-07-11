# Audio-QA Node Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ловить бракованную TTS-озвучку («каша/пение») STT-сверкой до отправки в дорогой Kling Avatar, с точечным retry голоса.

**Architecture:** Новый узел `audio_qa_node` между `generate_voices` и `ensure_ref_frames` в графе B2a. Гибридный STT (`stt_client.transcribe`): faster-whisper оффлайн основной + OpenRouter `gemini-2.5-flash` фолбэк. Судья `audio_qa.judge_voice` сверяет транскрипт с `sc.dialogue` через `difflib.ratio` (порог 0.6). Reject → петля retry на `generate_voices` (по образцу VLM-QA `qa_scene_node`/`_route_after_qa`). Всё graceful: сбой STT → сцена ok, ролик не блокируется.

**Tech Stack:** Python 3.11, LangGraph, faster-whisper (CPU int8), httpx (OpenRouter), difflib (stdlib), pytest.

## Global Constraints

- Типизация (type hints) + Google-style docstrings на всех новых функциях (CLAUDE.md).
- try-except на все сетевые вызовы (OpenRouter-фолбэк); graceful — сбой STT никогда не роняет ролик.
- Хирургично: НЕ трогать `qa_scene_node`, `qa_judge`, `voice_casting`, голоса в `media_config`.
- Порог `difflib.SequenceMatcher.ratio` < `0.6` → брак. Нормализация: `lower()` + убрать пунктуацию + схлопнуть пробелы.
- Отдельные поля state (`audio_scores`, `audio_qa_budget`, `audio_retry_indices`, `audio_scene_attempts`) — НЕ переиспользовать видео-QA поля.
- Тесты: инъекция STT-функции (мок), `asyncio.run(...)`, `monkeypatch` — по образцу `tests/test_qa_scene_node.py`. Без реальной сети/whisper в pytest.
- Порядок мержа: аудио-QA ПЕРВЫМ, multi-line адаптируется (конфликт по `generate_voices_node`/`dialogue`). НЕ мержить самому — мержит Михаил.

---

### Task 1: Конфиг аудио-QA (media_config.py)

**Files:**
- Modify: `backend/agents/content/factory/media_config.py` (добавить блок в конец, после VLM-QA блока `QA_*`)
- Test: `tests/test_media_config_env.py` (существует; добавить проверку)

**Interfaces:**
- Produces: `cfg.AUDIO_QA_ENABLED: bool`, `cfg.AUDIO_QA_THRESHOLD: float`, `cfg.AUDIO_QA_RETRY_BUDGET: int`, `cfg.AUDIO_QA_MAX_ATTEMPTS_PER_SCENE: int`, `cfg.WHISPER_MODEL: str`, `cfg.WHISPER_DEVICE: str`, `cfg.WHISPER_COMPUTE: str`, `cfg.WHISPER_LANGUAGE: str`, `cfg.AUDIO_QA_STT_FALLBACK_MODEL: str`.

- [ ] **Step 1: Написать тест-проверку значений конфига**

Добавить в `tests/test_media_config_env.py`:

```python
def test_audio_qa_config_defaults():
    from backend.agents.content.factory import media_config as cfg
    assert cfg.AUDIO_QA_ENABLED is True
    assert cfg.AUDIO_QA_THRESHOLD == 0.6
    assert cfg.AUDIO_QA_RETRY_BUDGET == 3
    assert cfg.AUDIO_QA_MAX_ATTEMPTS_PER_SCENE == 2
    assert cfg.WHISPER_MODEL == "small"
    assert cfg.WHISPER_LANGUAGE == "ru"
    assert cfg.AUDIO_QA_STT_FALLBACK_MODEL == "google/gemini-2.5-flash"
```

- [ ] **Step 2: Запустить тест — убедиться, что падает**

Run: `python3 -m pytest tests/test_media_config_env.py::test_audio_qa_config_defaults -v`
Expected: FAIL с `AttributeError: module ... has no attribute 'AUDIO_QA_ENABLED'`

- [ ] **Step 3: Добавить блок конфига**

В конец `backend/agents/content/factory/media_config.py`:

```python
# ── Аудио-QA озвучки (STT-сверка до Kling Avatar) ──────────────────────
AUDIO_QA_ENABLED = True              # мастер-выключатель; False → passthrough
AUDIO_QA_THRESHOLD = 0.6             # difflib ratio < порога → брак → retry голоса
AUDIO_QA_RETRY_BUDGET = 3            # глобальный лимит перегенераций голоса на ролик
AUDIO_QA_MAX_ATTEMPTS_PER_SCENE = 2  # лимит попыток на одну сцену
WHISPER_MODEL = "small"              # faster-whisper: баланс качество/размер (~484МБ)
WHISPER_DEVICE = "cpu"               # VPS без GPU
WHISPER_COMPUTE = "int8"             # квантизация под CPU
WHISPER_LANGUAGE = "ru"              # язык распознавания (= TTS_LANGUAGE)
# OpenRouter-фолбэк, когда whisper-компонент недоступен (probe 2026-07-11: audio
# через chat/completions input_audio → 200, русский распознан)
AUDIO_QA_STT_FALLBACK_MODEL = "google/gemini-2.5-flash"
```

- [ ] **Step 4: Запустить тест — убедиться, что проходит**

Run: `python3 -m pytest tests/test_media_config_env.py::test_audio_qa_config_defaults -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/media_config.py tests/test_media_config_env.py
git commit -m "feat(audio-qa): конфиг аудио-QA (порог, бюджет, whisper, фолбэк)"
```

---

### Task 2: Гибридный STT-клиент (stt_client.py)

**Files:**
- Create: `backend/agents/content/factory/stt_client.py`
- Test: `tests/test_stt_client.py`

**Interfaces:**
- Consumes: `cfg.WHISPER_MODEL/DEVICE/COMPUTE/LANGUAGE`, `cfg.AUDIO_QA_STT_FALLBACK_MODEL` (Task 1).
- Produces:
  - `transcribe(audio_path: str, *, whisper=_whisper_transcribe, fallback=_openrouter_transcribe) -> str | None` — гибрид, инъектируемые каналы.
  - `_whisper_transcribe(audio_path: str) -> str` — faster-whisper (бросает при недоступности).
  - `_openrouter_transcribe(audio_path: str) -> str` — OpenRouter chat/completions (бросает при сбое).

- [ ] **Step 1: Написать тесты гибридной логики**

`tests/test_stt_client.py`:

```python
from backend.agents.content.factory import stt_client


def test_whisper_used_when_available():
    called = {"fb": 0}
    def fb(p):
        called["fb"] += 1
        return "fallback"
    out = stt_client.transcribe("a.mp3", whisper=lambda p: "виспер текст", fallback=fb)
    assert out == "виспер текст"
    assert called["fb"] == 0                       # фолбэк не звали


def test_fallback_to_openrouter_when_whisper_unavailable():
    def broken_whisper(p):
        raise ImportError("faster_whisper not installed")
    out = stt_client.transcribe("a.mp3", whisper=broken_whisper,
                                fallback=lambda p: "опенроутер текст")
    assert out == "опенроутер текст"


def test_both_unavailable_returns_none():
    def broken(p):
        raise RuntimeError("down")
    out = stt_client.transcribe("a.mp3", whisper=broken, fallback=broken)
    assert out is None
```

- [ ] **Step 2: Запустить тесты — убедиться, что падают**

Run: `python3 -m pytest tests/test_stt_client.py -v`
Expected: FAIL с `ModuleNotFoundError: No module named '...stt_client'`

- [ ] **Step 3: Реализовать stt_client.py**

```python
"""Гибридный STT для аудио-QA: faster-whisper (оффлайн) → OpenRouter фолбэк.

Основной канал — локальный faster-whisper (без сети, без ТСПУ-риска). При
недоступности whisper-компонента (пакет/модель/инференс) — фолбэк на OpenRouter
gemini-2.5-flash через chat/completions (input_audio). Оба упали → None.
Любой сбой graceful: судья трактует None как ok (ролик не блокируется).
"""
from __future__ import annotations

import base64
import os
from pathlib import Path

import httpx
from loguru import logger

from backend.agents.content.factory import media_config as cfg
from backend.core.settings import settings

_model = None  # ленивый singleton faster-whisper на процесс


def _whisper_transcribe(audio_path: str) -> str:
    """Распознаёт речь локальным faster-whisper. Бросает при недоступности.

    Args:
        audio_path: путь к mp3.

    Returns:
        Распознанный текст.

    Raises:
        ImportError: faster-whisper не установлен.
        Exception: модель не загрузилась / сбой инференса.
    """
    global _model
    if _model is None:
        from faster_whisper import WhisperModel  # ленивый импорт (может отсутствовать)
        _model = WhisperModel(cfg.WHISPER_MODEL, device=cfg.WHISPER_DEVICE,
                              compute_type=cfg.WHISPER_COMPUTE)
    segments, _info = _model.transcribe(audio_path, language=cfg.WHISPER_LANGUAGE)
    return "".join(s.text for s in segments).strip()


def _openrouter_transcribe(audio_path: str) -> str:
    """Распознаёт речь через OpenRouter chat/completions (input_audio). Бросает при сбое.

    Args:
        audio_path: путь к mp3.

    Returns:
        Распознанный текст.

    Raises:
        RuntimeError: нет ключа OpenRouter.
        httpx.HTTPError: сетевой сбой / не-200 (в т.ч. 403 ТСПУ-волной).
    """
    if not settings.openrouter_api_key:
        raise RuntimeError("OPENROUTER_API_KEY не задан")
    audio_b64 = base64.b64encode(Path(audio_path).read_bytes()).decode()
    body = {
        "model": cfg.AUDIO_QA_STT_FALLBACK_MODEL,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": "Транскрибируй аудио дословно, только текст без пояснений."},
            {"type": "input_audio", "input_audio": {"data": audio_b64, "format": "mp3"}},
        ]}],
        "max_tokens": 300,
    }
    headers = {"Authorization": f"Bearer {settings.openrouter_api_key}",
               "Content-Type": "application/json"}
    with httpx.Client(timeout=90.0) as c:
        r = c.post(f"{settings.openrouter_base_url}/chat/completions",
                   headers=headers, json=body)
        r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"].strip()


def transcribe(
    audio_path: str, *,
    whisper=_whisper_transcribe, fallback=_openrouter_transcribe,
) -> str | None:
    """Гибридное распознавание: whisper → OpenRouter-фолбэк → None. Graceful.

    Args:
        audio_path: путь к mp3.
        whisper: основной STT-канал (инъекция для тестов).
        fallback: резервный STT-канал (инъекция для тестов).

    Returns:
        Распознанный текст, либо None если оба канала недоступны.
    """
    try:
        return whisper(audio_path)
    except Exception as e:  # noqa: BLE001 — whisper недоступен → фолбэк
        logger.warning("stt whisper недоступен ({}), пробую OpenRouter-фолбэк", e)
    try:
        return fallback(audio_path)
    except Exception as e:  # noqa: BLE001 — оба канала мертвы → graceful None
        logger.warning("stt OpenRouter-фолбэк упал ({}), сцена пройдёт как ok", e)
        return None
```

- [ ] **Step 4: Запустить тесты — убедиться, что проходят**

Run: `python3 -m pytest tests/test_stt_client.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/stt_client.py tests/test_stt_client.py
git commit -m "feat(audio-qa): гибридный STT-клиент (whisper → OpenRouter фолбэк)"
```

---

### Task 3: Судья озвучки (audio_qa.py)

**Files:**
- Create: `backend/agents/content/factory/audio_qa.py`
- Test: `tests/test_audio_qa_judge.py`

**Interfaces:**
- Consumes: `cfg.AUDIO_QA_THRESHOLD` (Task 1); `stt_client.transcribe` (Task 2) — но передаётся инъекцией.
- Produces:
  - `normalize(text: str) -> str` — lower + убрать пунктуацию + схлопнуть пробелы.
  - `judge_voice(audio_path: str, expected_text: str, *, transcribe, threshold: float) -> dict` → `{"score": float, "verdict": "ok"|"reject", "transcript": str | None}`.

- [ ] **Step 1: Написать тесты судьи**

`tests/test_audio_qa_judge.py`:

```python
from backend.agents.content.factory import audio_qa


def test_normalize_strips_punctuation_and_case():
    assert audio_qa.normalize("Привет, МИР!!  ") == "привет мир"


def test_match_passes():
    v = audio_qa.judge_voice(
        "a.mp3", "Проверка связи, один два три.",
        transcribe=lambda p: "Проверка связи, один два три.", threshold=0.6)
    assert v["verdict"] == "ok"
    assert v["score"] >= 0.6


def test_mismatch_rejects():
    v = audio_qa.judge_voice(
        "a.mp3", "Проверка связи, один два три.",
        transcribe=lambda p: "ла ла ла мм ааа", threshold=0.6)
    assert v["verdict"] == "reject"
    assert v["score"] < 0.6


def test_stt_none_is_ok_graceful():
    v = audio_qa.judge_voice(
        "a.mp3", "любой текст", transcribe=lambda p: None, threshold=0.6)
    assert v["verdict"] == "ok"           # STT недоступен → не блокируем
    assert v["transcript"] is None
```

- [ ] **Step 2: Запустить тесты — убедиться, что падают**

Run: `python3 -m pytest tests/test_audio_qa_judge.py -v`
Expected: FAIL с `ModuleNotFoundError: ...audio_qa`

- [ ] **Step 3: Реализовать audio_qa.py**

```python
"""Судья аудио-QA: сверяет распознанную озвучку с исходной репликой.

STT-транскрипт нормализуется и сравнивается с ожидаемым текстом через
difflib.SequenceMatcher.ratio (порог из конфига). Ниже порога → reject (брак
озвучки — «каша/пение»). STT недоступен (transcribe → None) → ok (graceful,
ролик не блокируется). STT-функция инъектируется (тесты подменяют).
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from backend.agents.content.factory import stt_client

_PUNCT = re.compile(r"[^\w\s]", flags=re.UNICODE)
_SPACES = re.compile(r"\s+")


def normalize(text: str) -> str:
    """Нормализует текст для сравнения: lower, без пунктуации, один пробел.

    Args:
        text: исходная строка.

    Returns:
        Нормализованная строка.
    """
    t = _PUNCT.sub(" ", text.lower())
    return _SPACES.sub(" ", t).strip()


def judge_voice(
    audio_path: str, expected_text: str, *,
    transcribe=stt_client.transcribe, threshold: float,
) -> dict:
    """Оценивает озвучку сверкой с ожидаемой репликой. Graceful: STT None → ok.

    Args:
        audio_path: путь к voice_N.mp3.
        expected_text: исходная реплика сцены (sc.dialogue).
        transcribe: STT-функция audio_path → текст|None (инъекция).
        threshold: ratio ниже → reject.

    Returns:
        {"score": float, "verdict": "ok"|"reject", "transcript": str | None}.
    """
    transcript = transcribe(audio_path)
    if transcript is None:
        return {"score": threshold, "verdict": "ok", "transcript": None}
    score = SequenceMatcher(None, normalize(expected_text), normalize(transcript)).ratio()
    verdict = "reject" if score < threshold else "ok"
    return {"score": score, "verdict": verdict, "transcript": transcript}
```

- [ ] **Step 4: Запустить тесты — убедиться, что проходят**

Run: `python3 -m pytest tests/test_audio_qa_judge.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/audio_qa.py tests/test_audio_qa_judge.py
git commit -m "feat(audio-qa): судья озвучки (difflib-сверка транскрипта с репликой)"
```

---

### Task 4: State-поля аудио-QA (media_state.py)

**Files:**
- Modify: `backend/agents/content/factory/media_state.py` (добавить 4 поля в `GeneratorState`)

**Interfaces:**
- Produces: поля `audio_scores: list[dict]`, `audio_qa_budget: int`, `audio_retry_indices: list[int]`, `audio_scene_attempts: dict[int, int]` в `GeneratorState`.

Примечание: `GeneratorState` — `TypedDict`; узлы читают поля через `.get()`, поэтому отдельного теста на само объявление нет — поля покрываются тестами Task 5/6. Эта задача — чистое объявление типа, коммитится вместе с граф-инициализацией в Task 6. **Реализуется как первый шаг Task 6** (не отдельный коммит) — оставлено здесь для полноты карты файлов.

---

### Task 5: Узел audio_qa_node + роутер (media_nodes.py)

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py` (добавить `audio_qa_node`, `_route_after_audio_qa`; импорт `audio_qa`)
- Test: `tests/test_audio_qa_node.py`

**Interfaces:**
- Consumes: `audio_qa.judge_voice` (Task 3), `cfg.AUDIO_QA_*` (Task 1), `brief.scenes[*].dialogue/index`, `state["scene_voices"]` (`[{index, path|None}]`), state-поля Task 4.
- Produces:
  - `audio_qa_node(state, *, judge=audio_qa.judge_voice) -> dict` — возвращает `audio_scores`, `audio_scene_attempts`, `audio_qa_budget`, `audio_retry_indices`, `errors`.
  - `_route_after_audio_qa(state) -> str` — `"generate_voices"` если `audio_retry_indices` непуст, иначе `"ensure_ref_frames"`.

- [ ] **Step 1: Написать тесты узла**

`tests/test_audio_qa_node.py`:

```python
import asyncio
from backend.agents.content.factory import media_nodes as mn
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief


def _brief(scenes):
    hero = HeroProfile(role="мастер", gender="male", age="adult",
                       appearance="a", voice_id="Adam")
    return VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                      style_preset="cinematic", cast=[hero], scenes=scenes)


def _scene(index, dialogue=None):
    return Scene(index=index, visual_desc="v", motion="m", shot_type="общий",
                 duration_sec=2.0, dialogue=dialogue, cast_in_scene=["мастер"])


def _state(brief, scene_voices, budget=3, scores=None, attempts=None):
    return {
        "storyboard_id": "sb", "niche": "test", "topic": "", "video_provider": "veo",
        "subtitles_enabled": False, "aspect_ratio": "9:16", "mode": "sales_reels",
        "brief": brief, "scene_prompts": [], "scene_voices": scene_voices,
        "ref_frames": {}, "scene_frames": [], "scene_videos": [], "music_path": None,
        "final_video_path": None, "draft_id": None, "errors": [],
        "scene_scores": [], "qa_retry_budget": 4, "retry_indices": [], "scene_attempts": {},
        "audio_scores": scores or [], "audio_qa_budget": budget,
        "audio_retry_indices": [], "audio_scene_attempts": attempts or {},
    }


def _judge(verdict, score=0.5):
    def j(audio_path, expected_text, **kw):
        return {"score": score, "verdict": verdict, "transcript": "x"}
    return j


def test_mismatch_marks_scene_for_retry():
    brief = _brief([_scene(0, dialogue="Привет мир")])
    state = _state(brief, [{"index": 0, "path": "voice_0.mp3"}])
    out = asyncio.run(mn.audio_qa_node(state, judge=_judge("reject", 0.2)))
    assert 0 in out["audio_retry_indices"]
    assert out["audio_qa_budget"] == 2
    assert out["audio_scene_attempts"][0] == 1
    assert mn._route_after_audio_qa({**state, **out}) == "generate_voices"


def test_match_passes():
    brief = _brief([_scene(0, dialogue="Привет мир")])
    state = _state(brief, [{"index": 0, "path": "voice_0.mp3"}])
    out = asyncio.run(mn.audio_qa_node(state, judge=_judge("ok", 0.9)))
    assert out["audio_retry_indices"] == []
    assert mn._route_after_audio_qa({**state, **out}) == "ensure_ref_frames"


def test_stt_unavailable_passthrough():
    # judge вернул ok со score=порог (STT None внутри judge_voice) → не блокируем
    brief = _brief([_scene(0, dialogue="Привет мир")])
    state = _state(brief, [{"index": 0, "path": "voice_0.mp3"}])
    out = asyncio.run(mn.audio_qa_node(state, judge=_judge("ok", 0.6)))
    assert out["audio_retry_indices"] == []


def test_budget_exhausted_accepts_with_audit():
    brief = _brief([_scene(0, dialogue="Привет мир")])
    state = _state(brief, [{"index": 0, "path": "voice_0.mp3"}], budget=0)
    out = asyncio.run(mn.audio_qa_node(state, judge=_judge("reject", 0.1)))
    assert out["audio_retry_indices"] == []                  # бюджета нет
    assert any("audio_qa[0]" in e for e in out["errors"])    # аудит-запись


def test_max_attempts_per_scene():
    brief = _brief([_scene(0, dialogue="Привет мир")])
    state = _state(brief, [{"index": 0, "path": "voice_0.mp3"}],
                   budget=3, attempts={0: 1})   # уже была 1 попытка (макс 2)
    out = asyncio.run(mn.audio_qa_node(state, judge=_judge("reject", 0.1)))
    assert out["audio_retry_indices"] == []                  # 1+1 == MAX → не ретраим
    assert any("audio_qa[0]" in e for e in out["errors"])


def test_disabled_passthrough(monkeypatch):
    monkeypatch.setattr(mn.cfg, "AUDIO_QA_ENABLED", False)
    brief = _brief([_scene(0, dialogue="Привет мир")])
    state = _state(brief, [{"index": 0, "path": "voice_0.mp3"}])
    out = asyncio.run(mn.audio_qa_node(state))
    assert out.get("audio_retry_indices", []) == []
    assert mn._route_after_audio_qa({**state, **out}) == "ensure_ref_frames"


def test_scene_without_dialogue_skipped():
    called = {"n": 0}
    def j(audio_path, expected_text, **kw):
        called["n"] += 1
        return {"score": 0.1, "verdict": "reject", "transcript": "x"}
    brief = _brief([_scene(0, dialogue=None)])
    state = _state(brief, [{"index": 0, "path": None}])
    out = asyncio.run(mn.audio_qa_node(state, judge=j))
    assert called["n"] == 0                                  # судью не звали
    assert out["audio_retry_indices"] == []


def test_missing_voice_path_skipped():
    called = {"n": 0}
    def j(audio_path, expected_text, **kw):
        called["n"] += 1
        return {"score": 0.1, "verdict": "reject", "transcript": "x"}
    brief = _brief([_scene(0, dialogue="Привет")])
    state = _state(brief, [{"index": 0, "path": None}])      # TTS упал ранее
    out = asyncio.run(mn.audio_qa_node(state, judge=j))
    assert called["n"] == 0
    assert out["audio_retry_indices"] == []
```

- [ ] **Step 2: Запустить тесты — убедиться, что падают**

Run: `python3 -m pytest tests/test_audio_qa_node.py -v`
Expected: FAIL с `AttributeError: module ... has no attribute 'audio_qa_node'`

- [ ] **Step 3: Реализовать audio_qa_node + _route_after_audio_qa**

Добавить импорт рядом с `qa_judge` в `media_nodes.py` (шапка импортов):

```python
from backend.agents.content.factory import audio_qa
```

Добавить узел и роутер (после `_route_after_qa`, по образцу `qa_scene_node`):

```python
async def audio_qa_node(state: GeneratorState, *, judge=audio_qa.judge_voice) -> dict:
    """Аудио-QA озвучки: STT-сверка voice_N.mp3 с репликой → retry брака.

    Только сцены с dialogue и готовым voice-path. При AUDIO_QA_ENABLED=False —
    passthrough. Graceful: judge трактует недоступность STT как ok.

    Args:
        state: GeneratorState.
        judge: инъектируемый судья озвучки (тест подменяет).

    Returns:
        dict с audio_scores, audio_scene_attempts, audio_qa_budget,
        audio_retry_indices, errors.
    """
    errors = list(state["errors"])
    if not cfg.AUDIO_QA_ENABLED:
        return {"audio_retry_indices": [], "errors": errors}

    brief = state["brief"]
    scores = list(state.get("audio_scores") or [])
    attempts = dict(state.get("audio_scene_attempts") or {})
    budget = state.get("audio_qa_budget", cfg.AUDIO_QA_RETRY_BUDGET)
    voices = {v["index"]: v for v in state["scene_voices"]}
    reject_pending: list[int] = []

    for sc in brief.scenes:
        if not sc.dialogue:
            continue
        v = voices.get(sc.index)
        if not v or not v.get("path"):
            continue  # TTS упал ранее — нечего проверять
        verdict = judge(v["path"], sc.dialogue, threshold=cfg.AUDIO_QA_THRESHOLD)
        attempt = attempts.get(sc.index, 0)
        scores.append({"index": sc.index, "take": attempt, "score": verdict["score"],
                       "verdict": verdict["verdict"], "transcript": verdict["transcript"],
                       "expected": sc.dialogue, "path": v["path"]})
        if verdict["verdict"] == "reject":
            can_retry = budget > 0 and attempt + 1 < cfg.AUDIO_QA_MAX_ATTEMPTS_PER_SCENE
            if can_retry:
                reject_pending.append(sc.index)
                attempts[sc.index] = attempt + 1
                budget -= 1
            else:
                errors.append(
                    f"audio_qa[{sc.index}]: озвучка принята после {attempt+1} попыток "
                    f"(score={verdict['score']:.2f} < порог {cfg.AUDIO_QA_THRESHOLD})")

    return {
        "audio_scores": scores, "audio_scene_attempts": attempts,
        "audio_qa_budget": budget, "audio_retry_indices": reject_pending,
        "errors": errors,
    }


def _route_after_audio_qa(state: GeneratorState) -> str:
    """Развилка после аудио-QA: есть брак → перегенерить голоса, иначе — дальше."""
    return "generate_voices" if state.get("audio_retry_indices") else "ensure_ref_frames"
```

- [ ] **Step 4: Запустить тесты — убедиться, что проходят**

Run: `python3 -m pytest tests/test_audio_qa_node.py -v`
Expected: PASS (8 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/media_nodes.py tests/test_audio_qa_node.py
git commit -m "feat(audio-qa): узел audio_qa_node + роутер retry-петли"
```

---

### Task 6: Точечный retry голосов + подключение в граф (generate_voices_node, media_state, generator_graph)

**Files:**
- Modify: `backend/agents/content/factory/media_state.py` (4 поля из Task 4)
- Modify: `backend/agents/content/factory/media_nodes.py:75-113` (`generate_voices_node` — уважать `audio_retry_indices`)
- Modify: `backend/agents/content/factory/generator_graph.py` (узел/рёбра в `_build_graph` и `_build_full_graph`; init state в `run`/`run_full`)
- Test: `tests/test_audio_qa_node.py` (добавить тест retry), `tests/test_b2a_generator.py` (граф)

**Interfaces:**
- Consumes: `audio_qa_node`, `_route_after_audio_qa` (Task 5); поля state (Task 4).
- Produces: `generate_voices_node` уважает `state["audio_retry_indices"]`; граф содержит узел `audio_qa` между `generate_voices` и `ensure_ref_frames`.

- [ ] **Step 1: Добавить поля в GeneratorState**

В `backend/agents/content/factory/media_state.py`, после блока `# QA-петля (video-artifacts)`:

```python
    # Аудио-QA петля (STT-сверка озвучки)
    audio_scores: list[dict]           # [{index, take, score, verdict, transcript, expected, path}]
    audio_qa_budget: int               # остаток перегенераций голоса на ролик
    audio_retry_indices: list[int]     # какие голоса перегенерить
    audio_scene_attempts: dict[int, int]  # index → номер попытки голоса
```

- [ ] **Step 2: Написать тест точечного retry голосов**

Добавить в `tests/test_audio_qa_node.py` (импорты AsyncMock вверх файла: `from unittest.mock import AsyncMock`):

```python
def test_voices_retry_only_marked_indices(monkeypatch):
    brief = _brief([_scene(0, dialogue="Первая"), _scene(1, dialogue="Вторая")])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/voice.mp3", "t")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    state = _state(brief, [{"index": 0, "path": "voice_0.mp3"},
                           {"index": 1, "path": "voice_1.mp3"}])
    state["audio_retry_indices"] = [1]                 # перегенерить только сцену 1
    out = asyncio.run(mn.generate_voices_node(state, client=client))
    assert client.create_and_wait.call_count == 1      # только сцена 1
    by_idx = {v["index"]: v for v in out["scene_voices"]}
    assert by_idx[0]["path"] == "voice_0.mp3"          # сцена 0 сохранена как была
```

- [ ] **Step 3: Запустить тест — убедиться, что падает**

Run: `python3 -m pytest tests/test_audio_qa_node.py::test_voices_retry_only_marked_indices -v`
Expected: FAIL — `call_count == 2` (сейчас узел генерит все голоса).

- [ ] **Step 4: Научить generate_voices_node уважать audio_retry_indices**

В `backend/agents/content/factory/media_nodes.py`, `generate_voices_node`, заменить тело цикла — добавить пропуск не-помеченных при retry (по образцу `generate_videos_node:296-301`). Текущее начало функции:

```python
    brief = state["brief"]
    errors = list(state["errors"])
    voices: list[dict] = []
    for sc in brief.scenes:
        if not sc.dialogue:
            voices.append({"index": sc.index, "path": None})
            continue
```

заменить на:

```python
    brief = state["brief"]
    errors = list(state["errors"])
    voices: list[dict] = []
    retry_set = set(state.get("audio_retry_indices") or [])
    prev_voices = {v["index"]: v for v in state.get("scene_voices", [])}
    for sc in brief.scenes:
        if retry_set and sc.index not in retry_set:
            voices.append(prev_voices.get(sc.index, {"index": sc.index, "path": None}))
            continue
        if not sc.dialogue:
            voices.append({"index": sc.index, "path": None})
            continue
```

- [ ] **Step 5: Запустить тест retry + весь файл узла**

Run: `python3 -m pytest tests/test_audio_qa_node.py -v`
Expected: PASS (9 passed)

Run регрессию существующих voice-тестов: `python3 -m pytest tests/test_b2a_media_nodes.py -v`
Expected: PASS (без изменений — retry_set пуст в старых тестах, ветка не срабатывает).

- [ ] **Step 6: Подключить узел в оба графа**

В `backend/agents/content/factory/generator_graph.py`. В `_build_graph` после строки с `generate_voices`:

```python
    g.add_node("audio_qa", partial(nodes.audio_qa_node, judge=nodes.audio_qa.judge_voice))
```

Заменить ребро `g.add_edge("generate_voices", "ensure_ref_frames")` на:

```python
    g.add_edge("generate_voices", "audio_qa")
    g.add_conditional_edges("audio_qa", nodes._route_after_audio_qa,
                            {"generate_voices": "generate_voices",
                             "ensure_ref_frames": "ensure_ref_frames"})
```

Те же 3 правки в `_build_full_graph` (там ребро `generate_voices → ensure_ref_frames` на строке ~125).

В `run()` и `run_full()` в `initial: GeneratorState = {...}` добавить (после `scene_attempts`):

```python
        "audio_scores": [], "audio_qa_budget": cfg.AUDIO_QA_RETRY_BUDGET,
        "audio_retry_indices": [], "audio_scene_attempts": {},
```

- [ ] **Step 7: Написать/прогнать тест графа**

Проверить существующий `tests/test_b2a_generator.py` на предмет теста структуры графа. Добавить:

```python
def test_route_after_audio_qa_retry_vs_forward():
    from backend.agents.content.factory import media_nodes as mn
    assert mn._route_after_audio_qa({"audio_retry_indices": [1]}) == "generate_voices"
    assert mn._route_after_audio_qa({"audio_retry_indices": []}) == "ensure_ref_frames"
```

Run: `python3 -m pytest tests/test_b2a_generator.py -v`
Expected: PASS (граф компилируется с новым узлом, роутер разводит корректно).

- [ ] **Step 8: Прогнать весь фабричный набор тестов (регрессия)**

Run: `python3 -m pytest tests/test_b2a_generator.py tests/test_b2a_media_nodes.py tests/test_qa_scene_node.py tests/test_qa_judge.py tests/test_audio_qa_node.py tests/test_audio_qa_judge.py tests/test_stt_client.py tests/test_media_config_env.py -v`
Expected: PASS (все зелёные; VLM-QA не затронут).

- [ ] **Step 9: Commit**

```bash
git add backend/agents/content/factory/media_state.py backend/agents/content/factory/media_nodes.py backend/agents/content/factory/generator_graph.py tests/test_audio_qa_node.py tests/test_b2a_generator.py
git commit -m "feat(audio-qa): точечный retry голосов + подключение audio_qa в граф B2a"
```

---

### Task 7: Инфраструктура образа + live smoke

**Files:**
- Modify: `backend/requirements.txt` (добавить faster-whisper)
- Modify: `Dockerfile` (предзагрузка модели `small` при сборке)
- Create: `scripts/smoke_audio_qa.py` (live-проверка, не pytest)

**Interfaces:**
- Consumes: `stt_client.transcribe`, `audio_qa.judge_voice`, `cfg`.

- [ ] **Step 1: Добавить зависимость**

В `backend/requirements.txt` добавить строку (версию зафиксировать по probe — 1.2.1):

```
faster-whisper==1.2.1
```

- [ ] **Step 2: Предзагрузить модель в образ**

В `Dockerfile` после `RUN pip install ... requirements.txt` добавить слой, качающий модель на этапе сборки (иначе рантайм тянет ~484МБ с HF):

```dockerfile
# Предзагрузка faster-whisper small в образ (аудио-QA). Качается один раз при
# сборке; в рантайме грузится с диска (~1-2с), без сети — важно на РФ-VPS (ТСПУ).
RUN python3 -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')"
```

- [ ] **Step 3: Написать smoke-скрипт**

`scripts/smoke_audio_qa.py`:

```python
"""Live smoke аудио-QA: реальный faster-whisper на годном mp3 → ratio ≥ порог.

Не pytest (тянет модель + аудио). Запуск вручную/в CI с моделью:
    python scripts/smoke_audio_qa.py path/to/voice.mp3 "ожидаемый текст реплики"
"""
from __future__ import annotations

import sys

from backend.agents.content.factory import audio_qa, media_config as cfg
from backend.agents.content.factory import stt_client


def main() -> None:
    audio_path = sys.argv[1]
    expected = sys.argv[2]
    v = audio_qa.judge_voice(audio_path, expected,
                             transcribe=stt_client.transcribe,
                             threshold=cfg.AUDIO_QA_THRESHOLD)
    print(f"expected : {expected!r}")
    print(f"transcript: {v['transcript']!r}")
    print(f"score={v['score']:.2f} verdict={v['verdict']} (порог {cfg.AUDIO_QA_THRESHOLD})")
    sys.exit(0 if v["verdict"] == "ok" else 1)


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Прогнать smoke локально на реальном mp3**

Run (используя mp3 из R&D-сессии или свежесгенерённый TTS):
`python3 scripts/smoke_audio_qa.py <voice.mp3> "Проверка связи, один два три."`
Expected: `verdict=ok`, `score ≥ 0.6`, exit 0. Приложить вывод.

- [ ] **Step 5: Commit**

```bash
git add backend/requirements.txt Dockerfile scripts/smoke_audio_qa.py
git commit -m "feat(audio-qa): faster-whisper в образ (предзагрузка small) + live smoke"
```

---

## Инфраструктура для деплоя (действие Михаила, НЕ автоматизируется)

- Пересборка образа тянет `faster-whisper` + модель `small` (~484МБ) — размер образа вырастет.
- **RAM VPS 4ГБ впритык.** Если OOM: гибрид сам уводит на OpenRouter-фолбэк; либо понизить `WHISPER_MODEL="base"` в `media_config.py` (без правки кода).
- OpenRouter-фолбэк доп. инфры не требует — использует существующие `OPENROUTER_API_KEY`/`OPENROUTER_BASE_URL` (CF-прокси) из `/etc/ai-sdr/.env`.
- Мерж: аудио-QA ПЕРВЫМ, multi-line после.

## Критерий готовности

- Все тесты Task 1-6 зелёные + регрессия фабрики (Task 6 Step 8).
- Live smoke (Task 7 Step 4): faster-whisper распознаёт русский, verdict=ok, score ≥ 0.6 — с приложенным выводом.
- Граф: `audio_qa` между `generate_voices` и `ensure_ref_frames`, петля retry на `generate_voices`.
