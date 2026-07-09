# Kling немые сцены — план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Перевести видео-генерацию немых (b-roll) сцен контент-фабрики с Veo3 Fast на Kling v2.5 Turbo image→video, починив ДЕФЕКТ 1 (этничность) и подняв надёжность генерации.

**Architecture:** Немая ветка `generate_videos_node` больше не зовёт `generate_video_veo`, а идёт через существующий `KieClient.create_and_wait` (его контракт уже совпадает с Kling — доказано smoke-ом). Обязательный `image_url` немой сцены генерится лёгким Nano-Banana кадром прямо в узле; continuity — через `tail_image_url` вместо veo-костыля со стартовым кадром.

**Tech Stack:** Python 3, LangGraph-узлы, httpx (KieClient), pytest + unittest.mock, KIE jobs-API.

## Global Constraints

- Изоляция: работать ТОЛЬКО в worktree `.claude/worktrees/feat+kling-silent-scenes`, ветка `feat/kling-silent-scenes`. НЕ трогать главное дерево и ветку `feat/background-produce` (зона job-агента: `screenwriter.py`/backend job-слой). НЕ мержить в main.
- Прогон тестов: venv gitignored, живёт в главном дереве. Команда из worktree:
  `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest <путь> -v`
- Контракт Kling (выверен smoke 2026-07-09): model `kling/v2-5-turbo-image-to-video-pro`, input `{prompt, image_url(обяз), tail_image_url(опц), duration:"5", negative_prompt, cfg_scale:0.5}`. Ответ ложится на `KieClient` (state generating/success/fail, resultJson-строка). Цена 42 кр/5с, время ~302с.
- Говорящую ветку (Kling Avatar), `generate_scene_frames_node`, TTS/ref-узлы, `generate_video_veo` в media_clients.py — НЕ трогать (veo оставляем как мёртвый код по CLAUDE.md §3).
- CLAUDE.md: типизация, Google-style docstrings, try-except на сетевые вызовы, graceful посценно.

---

### Task 1: Конфиг Kling (media_config.py)

**Files:**
- Modify: `backend/agents/content/factory/media_config.py`
- Modify: `backend/.env.example`
- Test: `tests/test_b2a_media_nodes.py`

**Interfaces:**
- Produces: `cfg.KIE_SILENT_VIDEO_MODEL: str`, `cfg.KLING_NEGATIVE_PROMPT: str`, `cfg.KLING_CFG_SCALE: float`, `cfg.VIDEO_MAX_WAIT: int` (из env `VIDEO_MAX_WAIT_S`, дефолт 600), `cfg.DEFAULT_VIDEO_PROVIDER == "kling"`.

- [ ] **Step 1: Написать падающий тест**

Добавить в `tests/test_b2a_media_nodes.py` после `test_media_config_has_models` (строка 17):

```python
def test_media_config_has_kling_silent_model():
    assert mc.KIE_SILENT_VIDEO_MODEL == "kling/v2-5-turbo-image-to-video-pro"
    assert isinstance(mc.KLING_NEGATIVE_PROMPT, str) and mc.KLING_NEGATIVE_PROMPT
    assert 0.0 <= mc.KLING_CFG_SCALE <= 1.0
    assert mc.DEFAULT_VIDEO_PROVIDER == "kling"


def test_video_max_wait_from_env(monkeypatch):
    monkeypatch.setenv("VIDEO_MAX_WAIT_S", "777")
    import importlib
    importlib.reload(mc)
    assert mc.VIDEO_MAX_WAIT == 777
    monkeypatch.delenv("VIDEO_MAX_WAIT_S", raising=False)
    importlib.reload(mc)
    assert mc.VIDEO_MAX_WAIT == 600
```

- [ ] **Step 2: Запустить тест — убедиться что падает**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_b2a_media_nodes.py::test_media_config_has_kling_silent_model tests/test_b2a_media_nodes.py::test_video_max_wait_from_env -v`
Expected: FAIL (`AttributeError: KIE_SILENT_VIDEO_MODEL` / `DEFAULT_VIDEO_PROVIDER == "veo"`).

- [ ] **Step 3: Правка media_config.py**

Добавить `import os` в начало (если нет). Заменить строку `DEFAULT_VIDEO_PROVIDER = "veo"` (строка 19) на блок:

```python
# Немые (b-roll) сцены: Kling v2.5 Turbo image→video (контракт выверен smoke
# 2026-07-09 — model на jobs/createTask, ответ ложится на KieClient). Anima-
# ирует НАШ старт-кадр → чинит этничность (veo генерил людей с нуля).
KIE_SILENT_VIDEO_MODEL = "kling/v2-5-turbo-image-to-video-pro"
KLING_NEGATIVE_PROMPT = "blurry, distorted, low quality, deformed, extra limbs"
KLING_CFG_SCALE = 0.5

# Метка провайдера для prompt_library (на развилку генерации НЕ влияет)
DEFAULT_VIDEO_PROVIDER = "kling"
```

Заменить строку `VIDEO_MAX_WAIT = 300` (строка 40) на:

```python
# Kling генерит ~302с (smoke 2026-07-09) — 300с мало. 600с = 2× запас.
# env-настройка в едином стиле с job-агентом (ref/frame/video-таймауты в .env).
VIDEO_MAX_WAIT = int(os.environ.get("VIDEO_MAX_WAIT_S", "600"))
```

В `backend/.env.example` добавить строку:
```
VIDEO_MAX_WAIT_S=600
```

- [ ] **Step 4: Запустить тест — убедиться что проходит**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_b2a_media_nodes.py::test_media_config_has_kling_silent_model tests/test_b2a_media_nodes.py::test_video_max_wait_from_env -v`
Expected: PASS.

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/content/factory/media_config.py backend/.env.example tests/test_b2a_media_nodes.py
git commit -m "feat(factory): конфиг Kling для немых сцен + VIDEO_MAX_WAIT из env"
```

---

### Task 2: Helper `_silent_start_frame` (Nano старт-кадр немой сцены)

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py`
- Test: `tests/test_b2a_media_nodes.py`

**Interfaces:**
- Consumes: `cfg.KIE_REF_MODEL`, `cfg.FRAME_MAX_WAIT`, `cfg.FRAME_POLL`, `cfg.MEDIA_DIR`, `upload_file`, `_download`, `client.create_and_wait`.
- Produces: `async def _silent_start_frame(client, prompt: str, niche: str, index: int) -> str` — генерит Nano text→image кадр по промпту, скачивает, грузит, возвращает публичный URL для `image_url`.

- [ ] **Step 1: Написать падающий тест**

Добавить в `tests/test_b2a_media_nodes.py`:

```python
def test_silent_start_frame_generates_and_uploads(monkeypatch):
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/f.png", "t-f")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/start.png"))
    url = asyncio.run(mn._silent_start_frame(client, "заезд машины", "sto", 3))
    assert url == "https://cdn/start.png"
    call = client.create_and_wait.call_args
    assert call.kwargs["model"] == mn.cfg.KIE_REF_MODEL
    assert call.kwargs["input"]["prompt"] == "заезд машины"
    assert call.kwargs["input"]["output_format"] == "png"
```

- [ ] **Step 2: Запустить тест — убедиться что падает**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_b2a_media_nodes.py::test_silent_start_frame_generates_and_uploads -v`
Expected: FAIL (`AttributeError: _silent_start_frame`).

- [ ] **Step 3: Реализация helper в media_nodes.py**

Добавить функцию перед `generate_videos_node` (перед строкой 230):

```python
async def _silent_start_frame(client, prompt: str, niche: str, index: int) -> str:
    """Старт-кадр немой сцены: Nano-Banana text→image по промпту сцены.

    Kling image→video требует обязательный image_url, а немым сценам кадр не
    генерят (generate_scene_frames_node — только dialogue). Лёгкий кадр (~4 кр)
    по provider_prompt → анимируем НАШ кадр (не veo с нуля).

    Args:
        client: KieClient.
        prompt: провайдер-промпт сцены.
        niche: ниша (папка ассетов).
        index: индекс сцены.

    Returns:
        Публичный URL кадра для image_url Kling.

    Raises:
        Exception: сбой генерации/скачивания/загрузки (ловит вызывающий узел).
    """
    url, _ = await client.create_and_wait(
        model=cfg.KIE_REF_MODEL,
        input={"prompt": prompt, "aspect_ratio": "9:16", "output_format": "png"},
        max_wait=cfg.FRAME_MAX_WAIT, poll_interval=cfg.FRAME_POLL)
    dest = cfg.MEDIA_DIR / niche / f"silent_start_{index}.png"
    await _download(url, dest)
    return await upload_file(str(dest))
```

- [ ] **Step 4: Запустить тест — убедиться что проходит**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_b2a_media_nodes.py::test_silent_start_frame_generates_and_uploads -v`
Expected: PASS.

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/content/factory/media_nodes.py tests/test_b2a_media_nodes.py
git commit -m "feat(factory): _silent_start_frame — Nano старт-кадр немой сцены для Kling"
```

---

### Task 3: Немая ветка на Kling через KieClient (замена generate_video_veo)

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py:309-336` (немая ветка `else` в `generate_videos_node`)
- Test: `tests/test_b2a_media_nodes.py:183-228` (переписать 3 теста)

**Interfaces:**
- Consumes: `_silent_start_frame` (Task 2), `cfg.KIE_SILENT_VIDEO_MODEL`, `cfg.KLING_NEGATIVE_PROMPT`, `cfg.KLING_CFG_SCALE` (Task 1), `client.create_and_wait`, `extract_last_frame`, `upload_file`.
- Produces: немая сцена → `scene_videos` запись `{index, path, task_id(реальный), status:"ok", muted:True}`.

- [ ] **Step 1: Переписать падающие тесты**

Заменить `test_videos_silent_uses_text_to_video` (строки 183-196) на:

```python
def test_videos_silent_uses_kling(monkeypatch):
    brief = _brief([_scene(0, dialogue=None)])
    client = AsyncMock()
    # немая сцена теперь идёт через KieClient.create_and_wait (Kling), НЕ veo
    client.create_and_wait.return_value = ("http://x/v0.mp4", "kling-t0")
    monkeypatch.setattr(mn, "_silent_start_frame",
                        AsyncMock(return_value="https://cdn/start0.png"))
    monkeypatch.setattr(mn, "_download", AsyncMock())
    st = _gstate(brief=brief, video_provider="kling",
                 scene_prompts=[{"index": 0, "provider_prompt": "P", "is_continuity": False}])
    out = asyncio.run(mn.generate_videos_node(st, client=client))
    v0 = _index(out["scene_videos"], 0)
    assert v0["muted"] is True                       # немая → muted
    assert v0["task_id"] == "kling-t0"               # Kling отдаёт реальный task_id
    call = client.create_and_wait.call_args
    assert call.kwargs["model"] == mn.cfg.KIE_SILENT_VIDEO_MODEL
    assert call.kwargs["input"]["image_url"] == "https://cdn/start0.png"
    assert "tail_image_url" not in call.kwargs["input"]   # нет continuity
    assert call.kwargs["input"]["duration"] == "5"
```

Заменить `test_videos_continuity_only_between_silent` (строки 212-228) на:

```python
def test_videos_continuity_uses_tail_image(monkeypatch):
    # обе сцены немые → continuity: last-frame сцены 0 идёт как tail_image_url сцены 1
    brief = _brief([_scene(0, dialogue=None), _scene(1, dialogue=None)])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/v.mp4", "kt")
    monkeypatch.setattr(mn, "_silent_start_frame",
                        AsyncMock(return_value="https://cdn/start.png"))
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/tail.png"))
    monkeypatch.setattr(mn, "extract_last_frame", lambda video, dest: "/tmp/last.png")
    st = _gstate(brief=brief, video_provider="kling", scene_prompts=[
        {"index": 0, "provider_prompt": "P0", "is_continuity": False},
        {"index": 1, "provider_prompt": "P1", "is_continuity": True}])
    out = asyncio.run(mn.generate_videos_node(st, client=client))
    # сцена 1 (continuity) должна получить tail_image_url
    inputs = [c.kwargs["input"] for c in client.create_and_wait.call_args_list]
    assert any(i.get("tail_image_url") == "https://cdn/tail.png" for i in inputs)
```

Проверить `test_videos_no_continuity_across_class_boundary` (строки 231+) — если он мокает `generate_video_veo`, заменить мок на `client.create_and_wait` + `_silent_start_frame`. (Прочитать текущее тело и адаптировать по образцу выше: заменить `monkeypatch.setattr(mn, "generate_video_veo", ...)` на `client.create_and_wait.return_value = (...)` и добавить мок `_silent_start_frame`.)

- [ ] **Step 2: Запустить тесты — убедиться что падают**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_b2a_media_nodes.py::test_videos_silent_uses_kling tests/test_b2a_media_nodes.py::test_videos_continuity_uses_tail_image -v`
Expected: FAIL (немая ветка ещё зовёт veo, нет tail_image_url).

- [ ] **Step 3: Правка немой ветки в generate_videos_node**

Заменить блок `else:` (строки 309-331, от `prompt_row = ...` до `muted = True`) на:

```python
            else:
                prompt_row = _by_index(state["scene_prompts"], sc.index) or {}
                prompt = prompt_row.get("provider_prompt", sc.visual_desc)
                # QA-retry: варьируем промпт микро-джиттером (Kling seed не берёт)
                if attempts.get(sc.index, 0) >= 1:
                    prompt = prompt + _JITTER
                # обязательный старт-кадр немой сцены (наш Nano-кадр → чинит этничность)
                start_url = await _silent_start_frame(
                    client, prompt, state["niche"], sc.index)
                kling_input: dict = {
                    "prompt": prompt, "image_url": start_url, "duration": "5",
                    "negative_prompt": cfg.KLING_NEGATIVE_PROMPT,
                    "cfg_scale": cfg.KLING_CFG_SCALE,
                }
                # continuity: last-frame ПРЕДЫДУЩЕЙ немой сцены → хвостовой кадр
                # (Kling tail_image_url, а не костыль veo со стартовым кадром)
                if prompt_row.get("is_continuity") and prev_silent_path:
                    frame_dest = str(cfg.MEDIA_DIR / state["niche"]
                                     / f"lastframe_{sc.index}.png")
                    last = extract_last_frame(prev_silent_path, frame_dest)
                    if last:
                        kling_input["tail_image_url"] = await upload_file(last)
                url, task_id = await client.create_and_wait(
                    model=cfg.KIE_SILENT_VIDEO_MODEL, input=kling_input,
                    max_wait=cfg.VIDEO_MAX_WAIT, poll_interval=cfg.VIDEO_POLL)
                muted = True
```

Убедиться, что строки 332-341 (attempt/dest/`_download`/`prev_silent_path = str(dest)`/append) остались нетронуты ниже.

- [ ] **Step 4: Запустить тесты — убедиться что проходят**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_b2a_media_nodes.py -v`
Expected: PASS (все, включая говорящую ветку и graceful).

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/content/factory/media_nodes.py tests/test_b2a_media_nodes.py
git commit -m "feat(factory): немые сцены на Kling image→video (KieClient) + tail_image continuity"
```

---

### Task 4: Обновить docstring узла + чистка неиспользуемого импорта veo

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py` (docstring `generate_videos_node`, импорт `generate_video_veo`)
- Test: `tests/test_b2a_media_nodes.py` (полный прогон)

**Interfaces:** нет новых.

- [ ] **Step 1: Проверить, остался ли `generate_video_veo` в использовании**

Run: `grep -n "generate_video_veo" backend/agents/content/factory/media_nodes.py`
Если единственное упоминание — строка импорта (строка 22), удалить его из импорта (осиротевший после Task 3 по CLAUDE.md §3 — «убрать импорты, ставшие неиспользуемыми после ВАШИХ изменений»). Функцию в `media_clients.py` НЕ трогать.

- [ ] **Step 2: Обновить docstring немой ветки**

В docstring `generate_videos_node` (строки 233-235) заменить строку про немую сцену:
```
    Говорящая (dialogue): Kling Avatar (публичные URL scene_frame + voice),
    звук вшит. Немая: Kling v2.5 Turbo image→video (Nano старт-кадр как
    image_url, continuity → last-frame предыдущей немой как tail_image_url), muted.
```

- [ ] **Step 3: Полный прогон тестов фабрики**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_b2a_media_nodes.py tests/test_b2a_generator.py tests/test_generator_retry.py tests/test_music_clip_lipsync.py tests/test_aspect_ratio.py -v`
Expected: PASS (регресс: retry-джиттер, music_clip, aspect не сломаны).

- [ ] **Step 4: Коммит**

```bash
git add backend/agents/content/factory/media_nodes.py
git commit -m "chore(factory): docstring немой ветки под Kling + чистка импорта veo"
```

---

## Self-Review

**Spec coverage:**
- Компонент 1 (старт-кадр Nano) → Task 2. ✓
- Компонент 2 (continuity tail_image_url) → Task 3 (тест `test_videos_continuity_uses_tail_image`). ✓
- Компонент 3 (Kling через KieClient) → Task 3. ✓
- Компонент 4 (конфиг: модель, negative, cfg, VIDEO_MAX_WAIT из env, DEFAULT_VIDEO_PROVIDER) → Task 1. ✓
- Тесты спеки 1-8 → покрыты Task 1/2/3 (говорящая ветка — регресс в Task 3 Step 4, muted — в silent-тесте, env — Task 1). ✓
- «Не трогаем» (veo-функция, scene_frames, avatar) → Global Constraints + Task 4 не трогает media_clients. ✓

**Placeholder scan:** нет TBD/TODO; весь код показан. Единственная адаптация «прочитать и заменить по образцу» — в Task 3 Step 1 для 3-го теста, где дан точный образец замены. ✓

**Type consistency:** `_silent_start_frame(client, prompt, niche, index) -> str` — одинаково в Task 2 (определение) и Task 3 (вызов). `KIE_SILENT_VIDEO_MODEL`, `KLING_NEGATIVE_PROMPT`, `KLING_CFG_SCALE` — согласованы Task 1 ↔ Task 3. `create_and_wait` возвращает `(url, task_id)` — как в существующей говорящей ветке. ✓
