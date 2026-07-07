# Content Factory B2b — Монтаж Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Построить B2b — монтажёр: собрать из сгенерированных B2a ассетов (scene_videos, scene_voices, music_path) готовый вертикальный Reels через ffmpeg (обобщение `assemble_reel.sh` под N сцен), проверить яркость, наполнить prompt_library, сохранить черновик в content_drafts, замкнуть storyboard на produced.

**Architecture:** Модуль `assembler.py` строит `filter_complex` детерминированно по N сценам (нормализация+pad, xfade+acrossfade с вычисляемыми offset, sidechain-ducking музыки, notify-SFX, ASS-субтитры по тумблеру, bt709-кодирование). Узлы B2b (`assemble → qa_brightness → persist_prompts → persist_draft`) продолжают граф B2a в один связный `content_factory_graph`. Тесты монтажа проверяют ПОСТРОЕНИЕ команды (детерминированную строку), не запуск бинарника; реальный ffmpeg — только в ручном E2E.

**Tech Stack:** Python 3.11, ffmpeg/ffprobe (subprocess), SQLAlchemy 2.0, LangGraph, pytest, loguru.

**Спека:** [docs/superpowers/specs/2026-07-06-content-factory-b2-production-design.md](../specs/2026-07-06-content-factory-b2-production-design.md)
**Предыдущий план (реализован):** [2026-07-06-content-factory-b2a-generator.md](2026-07-06-content-factory-b2a-generator.md)

## Global Constraints

- Type hinting + docstrings Google Style (правило CLAUDE.md).
- try-except вокруг subprocess (ffmpeg/ffprobe); assemble — фатал при отсутствии видео, но собирает из уцелевших сцен и пишет деградацию в errors; qa/persist_prompts — graceful.
- Логирование каждого узла через `loguru`.
- Все файлы B2b — под `backend/agents/content/factory/`.
- Интерпретатор строго `.venv/bin/python` / `.venv/bin/pytest` (НЕ `venv/`).
- **assembler тестируется на ПОСТРОЕНИЕ ffmpeg-команды** (детерминированная строка/список аргументов), НЕ на запуск бинарника — реальный ffmpeg только в ручном E2E (Task 6).
- **Не трогаем готовый B2a:** узлы media_nodes.py, generator_graph.py, media_state.py менять НЕЛЬЗЯ, кроме явных добавлений (поля состояния уже есть: final_video_path, draft_id). Тесты фабрики (tests/test_factory_*.py, tests/test_b2a_*.py) должны остаться зелёными.
- **Готовые зависимости от B2a (переиспользуем, не создаём заново):**
  - `GeneratorState` (media_state.py) — несёт scene_videos [{index, path|None, task_id, status, muted}], scene_voices [{index, path|None}], music_path, subtitles_enabled, brief (VideoBrief со сценами: subtitle_ru, sfx, duration_sec, dialogue), scene_prompts, storyboard_id, final_video_path (пустое под выход), draft_id.
  - `storyboard_repo.mark_produced(*, session_factory, storyboard_id, draft_id)` — УЖЕ существует (B2a Task 2), замыкает storyboard на produced.
  - `media_config` (cfg): MEDIA_DIR, DEFAULT_VIDEO_PROVIDER.
  - `ContentDraft` (backend/db/models.py) — существующая модель. NOT NULL поля: rubric, niche, post_text, video_status. persist_draft ОБЯЗАН их заполнить (иначе INSERT падает).
- Приёмы монтажа доказаны `media/reels_demo/assemble_reel.sh` (untracked R&D) и памятью project_content_video_grok_pipeline. Ключевые константы: XF=0.5 (xfade/acrossfade), PAD=0.6 (tpad+apad стоп-кадр+тишина в конце сцены), TARGET="scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p".

---

## File Structure

- `backend/agents/content/factory/assembler.py` (create) — построение ffmpeg-команд монтажа (чистые функции, без запуска).
- `backend/agents/content/factory/assembly_nodes.py` (create) — 4 узла B2b (assemble, qa_brightness, persist_prompts, persist_draft).
- `backend/agents/content/factory/generator_graph.py` (modify) — расширить граф до полного B2 (B2a + B2b) ИЛИ создать отдельную сборку полного графа; см. Task 6.
- Тесты: `tests/test_b2b_assembler.py`, `tests/test_b2b_assembly_nodes.py`, `tests/test_b2b_graph.py`.

---

## Task 1: assembler — нормализация + склейка (xfade/acrossfade)

**Files:**
- Create: `backend/agents/content/factory/assembler.py`
- Test: `tests/test_b2b_assembler.py`

**Interfaces:**
- Produces:
  - `NORM_TARGET: str` — константа фильтра нормализации (scale/pad/fps/format).
  - `XF = 0.5`, `PAD = 0.6` — константы переходов и стоп-кадра.
  - `build_norm_cmd(src: str, dest: str, *, muted: bool) -> list[str]` — ffmpeg-аргументы нормализации одной сцены: scale+pad+fps+format, tpad(стоп-кадр PAD)+apad(тишина PAD); при muted=True звук заменяется тишиной (anullsrc) на уровне клипа.
  - `compute_offsets(durations: list[float]) -> list[float]` — offset'ы xfade: O_k = Σ(d[0..k]) − (k+1)·XF для k из 0..N-2.
  - `build_concat_cmd(norm_paths: list[str], durations: list[float], dest: str) -> list[str]` — filter_complex: видео xfade-цепочка + аудио acrossfade-цепочка (НЕ adelay+amix), fade-in/out на краях, кодирование bt709 + main profile.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_b2b_assembler.py
from backend.agents.content.factory import assembler as asm


def test_norm_cmd_has_target_and_pad():
    cmd = asm.build_norm_cmd("in.mp4", "out.mp4", muted=False)
    joined = " ".join(cmd)
    assert "scale=720:1280" in joined
    assert "tpad=stop_mode=clone" in joined       # стоп-кадр в конце
    assert "apad" in joined                        # тишина в конце
    assert "anullsrc" not in joined                # звук клипа сохраняется


def test_norm_cmd_muted_uses_anullsrc():
    cmd = asm.build_norm_cmd("in.mp4", "out.mp4", muted=True)
    joined = " ".join(cmd)
    assert "anullsrc" in joined                     # немой клип глушится на уровне клипа
    assert "tpad=stop_mode=clone" in joined         # стоп-кадр всё равно есть


def test_compute_offsets():
    # 3 сцены по 3.0с, XF=0.5 → O0=3-0.5=2.5, O1=6-1.0=5.0
    offs = asm.compute_offsets([3.0, 3.0, 3.0])
    assert offs == [2.5, 5.0]


def test_concat_cmd_uses_xfade_and_acrossfade_not_amix():
    cmd = asm.build_concat_cmd(["n0.mp4", "n1.mp4"], [3.0, 3.0], "final.mp4")
    joined = " ".join(cmd)
    assert "xfade=transition=fade" in joined
    assert "acrossfade" in joined
    assert "adelay" not in joined and "amix" not in joined   # голоса ТОЛЬКО acrossfade
    assert "bt709" in joined                                  # против чёрного QuickTime
    assert "profile:v" in joined and "main" in joined
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2b_assembler.py -v`
Expected: FAIL — `ModuleNotFoundError: ...factory.assembler`

- [ ] **Step 3: Создать assembler.py (нормализация + склейка)**

```python
# backend/agents/content/factory/assembler.py
"""Построение ffmpeg-команд монтажа Reels (обобщение assemble_reel.sh под N сцен).

Чистые функции: строят список аргументов ffmpeg, НЕ запускают его (тестируемость).
Приёмы доказаны R&D 2026-07-02 (media/reels_demo/assemble_reel.sh):
- нормализация 720x1280 + tpad стоп-кадр + apad тишина в конце сцены (реплики не
  наползают при acrossfade);
- немые сцены глушатся на уровне клипа (anullsrc), не на финале (иначе чужая
  музыка Veo лезет поверх Suno);
- склейка xfade (видео) + acrossfade (аудио, НЕ adelay+amix — иначе звук
  обрывается после первой сцены);
- финал bt709 + main profile (иначе QuickTime рисует чёрное).
"""
from __future__ import annotations

XF = 0.5    # длительность xfade/acrossfade перехода, сек
PAD = 0.6   # стоп-кадр+тишина в конце каждой сцены, сек
NORM_TARGET = (
    "scale=720:1280:force_original_aspect_ratio=decrease,"
    "pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p"
)


def build_norm_cmd(src: str, dest: str, *, muted: bool) -> list[str]:
    """Строит ffmpeg-команду нормализации одной сцены.

    Args:
        src: путь к исходному mp4 сцены.
        dest: путь для нормализованного клипа.
        muted: True → звук клипа заменяется тишиной (немая Veo/Seedance-сцена).

    Returns:
        Список аргументов ffmpeg (без запуска).
    """
    vf = f"{NORM_TARGET},tpad=stop_mode=clone:stop_duration={PAD}"
    if muted:
        # немой клип: видео + сгенерированная тишина, звук исходника выкинут
        return [
            "ffmpeg", "-y", "-i", src, "-f", "lavfi",
            "-i", "anullsrc=r=48000:cl=stereo",
            "-vf", vf, "-map", "0:v", "-map", "1:a", "-shortest",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k", dest,
        ]
    return [
        "ffmpeg", "-y", "-i", src,
        "-vf", vf, "-af", f"apad=pad_dur={PAD}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k", dest,
    ]


def compute_offsets(durations: list[float]) -> list[float]:
    """Вычисляет xfade-offset'ы из фактических длительностей клипов.

    Args:
        durations: длительности нормализованных клипов (ffprobe), по сценам.

    Returns:
        Список offset'ов длиной N-1: O_k = Σ(d[0..k]) − (k+1)·XF.
    """
    offsets: list[float] = []
    running = 0.0
    for k in range(len(durations) - 1):
        running += durations[k]
        offsets.append(round(running - (k + 1) * XF, 3))
    return offsets


def build_concat_cmd(
    norm_paths: list[str], durations: list[float], dest: str,
) -> list[str]:
    """Строит ffmpeg-команду склейки N нормализованных клипов.

    Видео — цепочка xfade; аудио — цепочка acrossfade (НЕ adelay+amix). Края —
    fade-in/out. Кодирование bt709 + main profile (против чёрного в QuickTime).

    Args:
        norm_paths: пути нормализованных клипов по порядку сцен.
        durations: их длительности (для offset'ов и общего хронометража).
        dest: путь финального mp4.

    Returns:
        Список аргументов ffmpeg.
    """
    offs = compute_offsets(durations)
    total = round(sum(durations) - len(offs) * XF, 3)
    inputs: list[str] = []
    for p in norm_paths:
        inputs += ["-i", p]

    # видео xfade-цепочка
    vparts: list[str] = []
    prev = "[0:v]"
    for i, off in enumerate(offs):
        label = f"[v{i+1}]"
        vparts.append(f"{prev}[{i+1}:v]xfade=transition=fade:duration={XF}:offset={off}{label}")
        prev = label
    # fade-in/out на финальном видео-лейбле
    vfinal = f"{prev}fade=t=in:st=0:d=0.5,fade=t=out:st={round(total-0.5,3)}:d=0.5[vout]"
    vparts.append(vfinal)

    # аудио acrossfade-цепочка
    aparts: list[str] = []
    prev_a = "[0:a]"
    for i in range(len(offs)):
        label = f"[a{i+1}]" if i < len(offs) - 1 else "[aout]"
        aparts.append(f"{prev_a}[{i+1}:a]acrossfade=d={XF}{label}")
        prev_a = label

    filter_complex = "; ".join(vparts + aparts)
    return [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", filter_complex,
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-profile:v", "main", "-level", "3.1",
        "-pix_fmt", "yuv420p",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", dest,
    ]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2b_assembler.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/assembler.py tests/test_b2b_assembler.py
git commit -m "feat(content-factory): assembler — нормализация + xfade/acrossfade склейка

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 2: assembler — музыка (ducking) + SFX + субтитры

**Files:**
- Modify: `backend/agents/content/factory/assembler.py`
- Test: `tests/test_b2b_assembler.py` (дополнить)

**Interfaces:**
- Consumes: `XF`, `compute_offsets` (Task 1).
- Produces:
  - `build_music_mix_cmd(video: str, music: str, sfx_events: list[tuple[str, float]], total: float, dest: str) -> list[str]` — отдельный проход поверх склеенного видео: фон-музыка через `sidechaincompress` (ducking под речь), каждый SFX через `adelay` на offset события; `amix` музыки+речи+sfx с `duration=longest` (НЕ first — иначе фонограмма обрежется по короткому голосу, музыка пропадёт на хвостовых немых сценах). Музыка зациклена `aloop` + `atrim` до total, громкость 0.25.
  - `build_subtitles_cmd(video: str, ass_path: str, dest: str) -> list[str]` — прожиг ASS-субтитров (`subtitles=ass_path`).
  - `build_ass(scenes: list[dict]) -> str` — генерит ASS-контент из [{start, end, text}] по таймингам сцен.
  - `build_sfx_synth_cmd(dest: str) -> list[str]` — СИНТЕЗ notify-тона через ffmpeg (два `sine` 1568+2093Hz, ~0.3с) в mp3. Источник SFX = синтез, НЕ готовый файл и НЕ elevenlabs (сломан). `Scene.sfx` — это флаг/описание («звук уведомления»), не путь; наличие непустого `sfx` → синтезируем notify.

- [ ] **Step 1: Write the failing test (дополнить)**

```python
# tests/test_b2b_assembler.py — добавить
def test_music_mix_ducking_and_sfx():
    cmd = asm.build_music_mix_cmd(
        "vv.mp4", "music.mp3", [("notify.mp3", 2.5)], total=10.0, dest="final.mp4")
    joined = " ".join(cmd)
    assert "sidechaincompress" in joined       # ducking музыки под речь
    assert "aloop" in joined                    # музыка зациклена
    assert "adelay=2500" in joined              # sfx на offset 2.5с → 2500мс
    assert "amix" in joined
    # duration=longest, НЕ first: иначе музыка обрежется по короткому голосу
    assert "duration=longest" in joined and "duration=first" not in joined


def test_music_mix_no_sfx_ok():
    cmd = asm.build_music_mix_cmd("vv.mp4", "music.mp3", [], total=8.0, dest="f.mp4")
    joined = " ".join(cmd)
    assert "sidechaincompress" in joined
    assert "adelay" not in joined               # sfx нет → без adelay


def test_build_ass_has_dialogue_lines():
    ass = asm.build_ass([{"start": 0.0, "end": 2.5, "text": "Привет"},
                         {"start": 2.5, "end": 5.0, "text": "Готово"}])
    assert "Привет" in ass and "Готово" in ass
    assert "Dialogue:" in ass and "[Events]" in ass


def test_subtitles_cmd_burns_ass():
    cmd = asm.build_subtitles_cmd("in.mp4", "subs.ass", "out.mp4")
    joined = " ".join(cmd)
    assert "subtitles=" in joined and "subs.ass" in joined


def test_sfx_synth_uses_sine_tones():
    cmd = asm.build_sfx_synth_cmd("notify.mp3")
    joined = " ".join(cmd)
    assert "sine=frequency=1568" in joined      # синтез, не файл
    assert "sine=frequency=2093" in joined
    assert "notify.mp3" in joined
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2b_assembler.py -v -k "music or ass or subtitles"`
Expected: FAIL — функции не найдены.

- [ ] **Step 3: Дополнить assembler.py**

```python
# добавить в assembler.py

def build_music_mix_cmd(
    video: str, music: str, sfx_events: list[tuple[str, float]],
    total: float, dest: str,
) -> list[str]:
    """Наложение фон-музыки (ducking) и SFX отдельным проходом.

    Args:
        video: склеенное видео+голос (из build_concat_cmd).
        music: путь к фон-музыке (Suno).
        sfx_events: список (путь_sfx, offset_сек) для notify-звуков.
        total: общий хронометраж (для atrim музыки).
        dest: финальный mp4.

    Returns:
        Список аргументов ffmpeg.
    """
    inputs = ["-i", video, "-i", music]
    for sfx_path, _ in sfx_events:
        inputs += ["-i", sfx_path]

    parts = [
        f"[1:a]aloop=loop=-1:size=2e+09,atrim=0:{total},volume=0.25[mus]",
        "[mus][0:a]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=300[dm]",
    ]
    mix_labels = ["[0:a]", "[dm]"]
    for i, (_, off) in enumerate(sfx_events):
        ms = int(off * 1000)
        idx = 2 + i          # входы sfx идут после video(0) и music(1)
        parts.append(f"[{idx}:a]adelay={ms}|{ms},volume=0.8[n{i}]")
        mix_labels.append(f"[n{i}]")
    # duration=longest (НЕ first): first обрезал бы фонограмму по длине ГОЛОСА
    # ([0:a]), а голос короче ролика на хвостовые немые сцены — музыка бы обрывалась.
    # Музыка уже подрезана atrim до total, поэтому longest = точно длина ролика.
    parts.append("".join(mix_labels) + f"amix=inputs={len(mix_labels)}:duration=longest:normalize=0[aout]")

    return [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", "; ".join(parts),
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart", "-shortest", dest,
    ]


def build_ass(scenes: list[dict]) -> str:
    """Генерит ASS-субтитры из таймингов сцен.

    Args:
        scenes: список [{start: float, end: float, text: str}].

    Returns:
        Содержимое .ass файла (строка).
    """
    def _ts(sec: float) -> str:
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s = sec % 60
        return f"{h}:{m:02d}:{s:05.2f}"

    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 720\nPlayResY: 1280\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, "
        "BorderStyle, Outline, Shadow, Alignment, MarginV\n"
        "Style: Default,Arial,48,&H00FFFFFF,&H00000000,1,3,1,2,120\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Text\n"
    )
    lines = [
        f"Dialogue: 0,{_ts(sc['start'])},{_ts(sc['end'])},Default,{sc['text']}"
        for sc in scenes if sc.get("text")
    ]
    return header + "\n".join(lines) + "\n"


def build_subtitles_cmd(video: str, ass_path: str, dest: str) -> list[str]:
    """Прожигает ASS-субтитры в видео.

    Args:
        video: входное видео.
        ass_path: путь к .ass файлу.
        dest: выходной mp4.

    Returns:
        Список аргументов ffmpeg.
    """
    return [
        "ffmpeg", "-y", "-i", video,
        "-vf", f"subtitles={ass_path}",
        "-c:v", "libx264", "-profile:v", "main", "-pix_fmt", "yuv420p",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-c:a", "copy", "-movflags", "+faststart", dest,
    ]


def build_sfx_synth_cmd(dest: str) -> list[str]:
    """Синтезирует notify-тон (два sine 1568+2093Hz) в mp3 через ffmpeg.

    Источник SFX = синтез (доказано R&D: ElevenLabs sound-effect-v2 сломан).
    Дефолтный notify-«пиу»; SFX-профиль ниши — в бэклоге.

    Args:
        dest: путь для mp3 с тоном.

    Returns:
        Список аргументов ffmpeg.
    """
    return [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "sine=frequency=1568:duration=0.15",
        "-f", "lavfi", "-i", "sine=frequency=2093:duration=0.15",
        "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1[out]",
        "-map", "[out]", "-c:a", "libmp3lame", dest,
    ]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2b_assembler.py -v`
Expected: PASS (все — Task 1 + Task 2)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/assembler.py tests/test_b2b_assembler.py
git commit -m "feat(content-factory): assembler — музыка ducking + SFX + ASS-субтитры

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 3: Узел assemble + qa_brightness

**Files:**
- Create: `backend/agents/content/factory/assembly_nodes.py`
- Test: `tests/test_b2b_assembly_nodes.py`

**Interfaces:**
- Consumes: `GeneratorState`, `assembler` (Task 1-2), `media_config` (MEDIA_DIR), ffmpeg/ffprobe через subprocess.
- Produces:
  - `_run(cmd: list[str]) -> None` — запуск ffmpeg-команды (subprocess, check=True), обёртка с логом.
  - `_probe_duration(path: str) -> float` — ffprobe длительность.
  - `assemble_node(state, *, run=_run, probe=_probe_duration) -> dict` — нормализует уцелевшие scene_videos (muted по флагу), склеивает, накладывает музыку+SFX, прожигает субтитры если subtitles_enabled; пишет final_video_path. Фатал если ни одной уцелевшей сцены; иначе собирает из имеющихся, деградацию в errors. `run`/`probe` инъектируемы для тестов.
  - `qa_brightness_node(state, *, probe_yavg=...) -> dict` — signalstats YAVG; яркость ~0 по всей длине → errors (брак); graceful.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_b2b_assembly_nodes.py
import pytest
from backend.agents.content.factory import assembly_nodes as an
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief


def _brief(scenes):
    hero = HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер")
    return VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                      style_preset="cinematic", cast=[hero], scenes=scenes)


def _scene(index, dialogue=None, sfx=None, subtitle=""):
    return Scene(index=index, visual_desc="v", motion="m", shot_type="общий",
                 duration_sec=3.0, dialogue=dialogue, sfx=sfx,
                 subtitle_ru=subtitle, cast_in_scene=["мастер"])


def _gstate(**over):
    base = dict(storyboard_id="sid", niche="sto", topic="ТО", video_provider="veo",
                subtitles_enabled=False, brief=None, scene_prompts=[],
                scene_voices=[], ref_frames={}, scene_frames=[], scene_videos=[],
                music_path=None, final_video_path=None, draft_id=None, errors=[])
    base.update(over)
    return base


def test_assemble_builds_final(monkeypatch):
    cmds = []
    brief = _brief([_scene(0, dialogue=None), _scene(1, dialogue=None)])
    st = _gstate(brief=brief, scene_videos=[
        {"index": 0, "path": "/m/s0.mp4", "task_id": "t0", "status": "ok", "muted": True},
        {"index": 1, "path": "/m/s1.mp4", "task_id": "t1", "status": "ok", "muted": True}],
        music_path="/m/music.mp3")
    out = an.assemble_node(st, run=lambda c: cmds.append(c),
                           probe=lambda p: 3.0)
    assert out["final_video_path"]              # финал собран
    assert len(cmds) >= 3                        # ≥ 2 norm + concat (+music)


def test_assemble_fatal_without_any_video():
    st = _gstate(brief=_brief([_scene(0)]), scene_videos=[
        {"index": 0, "path": None, "status": "failed", "muted": True}])
    with pytest.raises(Exception):
        an.assemble_node(st, run=lambda c: None, probe=lambda p: 3.0)


def test_assemble_skips_failed_scene(monkeypatch):
    cmds = []
    brief = _brief([_scene(0), _scene(1)])
    st = _gstate(brief=brief, scene_videos=[
        {"index": 0, "path": "/m/s0.mp4", "status": "ok", "muted": True},
        {"index": 1, "path": None, "status": "failed", "muted": True}])
    out = an.assemble_node(st, run=lambda c: cmds.append(c), probe=lambda p: 3.0)
    assert out["final_video_path"]
    assert any("scene" in e.lower() or "1" in e for e in out["errors"])  # деградация записана


def test_qa_brightness_flags_black(monkeypatch):
    st = _gstate(final_video_path="/m/final.mp4")
    # YAVG ~0 по всей длине → брак
    out = an.qa_brightness_node(st, probe_yavg=lambda p: [0.1, 0.2, 0.1])
    assert any("ярк" in e.lower() or "black" in e.lower() or "brightness" in e.lower()
               for e in out["errors"])


def test_qa_brightness_ok_when_bright(monkeypatch):
    st = _gstate(final_video_path="/m/final.mp4")
    out = an.qa_brightness_node(st, probe_yavg=lambda p: [120.0, 130.0, 110.0])
    assert out.get("errors", []) == st["errors"]  # без новых ошибок
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2b_assembly_nodes.py -v`
Expected: FAIL — `ModuleNotFoundError: ...factory.assembly_nodes`

- [ ] **Step 3: Создать assembly_nodes.py (assemble + qa)**

```python
# backend/agents/content/factory/assembly_nodes.py
"""Узлы монтажа B2b: assemble → qa_brightness → persist_prompts → persist_draft.

assemble обобщает assemble_reel.sh под N уцелевших сцен. Фатал без единого видео,
иначе graceful-деградация (собираем из имеющихся, errors+). qa_brightness —
дешёвый программный гейт (signalstats YAVG) против «чёрного ролика».
"""
from __future__ import annotations

import json
import subprocess

from loguru import logger

from backend.agents.content.factory import assembler as asm
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.media_state import GeneratorState


def _run(cmd: list[str]) -> None:
    """Запускает ffmpeg-команду (subprocess, check=True)."""
    subprocess.run(cmd, check=True, capture_output=True, timeout=600)


def _probe_duration(path: str) -> float:
    """Возвращает длительность видео через ffprobe (сек)."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        check=True, capture_output=True, text=True, timeout=30)
    return float(out.stdout.strip())


def _probe_yavg(path: str) -> list[float]:
    """Возвращает YAVG кадров через signalstats (список средних яркостей)."""
    # путь в movie= — часть строки-фильтра: экранируем спецсимволы lavfi (':', '\'),
    # иначе ниша/путь с пробелом или двоеточием сломает парсинг фильтра
    safe = path.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-f", "lavfi",
         f"movie='{safe}',signalstats", "-show_entries", "frame_tags=lavfi.signalstats.YAVG",
         "-of", "json"], check=True, capture_output=True, text=True, timeout=120)
    data = json.loads(out.stdout or "{}")
    vals: list[float] = []
    for fr in data.get("frames", []):
        tag = (fr.get("tags") or {}).get("lavfi.signalstats.YAVG")
        if tag is not None:
            vals.append(float(tag))
    return vals


def assemble_node(
    state: GeneratorState, *, run=_run, probe=_probe_duration,
) -> dict:
    """Собирает финальный Reels из уцелевших сцен. Фатал без единого видео.

    Args:
        state: стейт (scene_videos, scene_voices, music_path, brief, subtitles_enabled).
        run: инъектируемый запускатель ffmpeg (тесты подменяют).
        probe: инъектируемый ffprobe-длительности.

    Returns:
        dict с final_video_path и errors.

    Raises:
        ValueError: ни одной уцелевшей сцены (нечего монтировать).
    """
    errors = list(state["errors"])
    survived = [v for v in state["scene_videos"] if v.get("path")]
    if not survived:
        raise ValueError("нет ни одной сгенерированной сцены — монтаж невозможен")
    if len(survived) != len(state["scene_videos"]):
        failed = [v["index"] for v in state["scene_videos"] if not v.get("path")]
        errors.append(f"assemble: пропущены упавшие сцены {failed}")

    workdir = cfg.MEDIA_DIR / state["niche"] / "assembly"
    workdir.mkdir(parents=True, exist_ok=True)

    # 1) нормализация уцелевших сцен
    norm_paths: list[str] = []
    durations: list[float] = []
    for v in survived:
        dest = str(workdir / f"norm_{v['index']}.mp4")
        run(asm.build_norm_cmd(v["path"], dest, muted=bool(v.get("muted"))))
        norm_paths.append(dest)
        durations.append(probe(dest))

    # 2) склейка видео+голос
    concat_dest = str(workdir / "concat.mp4")
    run(asm.build_concat_cmd(norm_paths, durations, concat_dest))
    total = round(sum(durations) - (len(durations) - 1) * asm.XF, 3)
    current = concat_dest

    # 3) музыка (ducking) + SFX — отдельным проходом, если есть музыка.
    # SFX синтезируется (notify-тон), sc.sfx — флаг/описание, НЕ путь к файлу.
    offs = asm.compute_offsets(durations)
    # УПРОЩЕНИЕ (осознанное, НЕ баг): начало сцены ≈ её xfade-offset. Из-за нахлёста
    # переходов реальное начало на ~XF раньше, но для короткого notify-«пиу» и
    # подписей смещение ±0.5с незаметно. Точный тайминг — в бэклоге, не чинить на E2E.
    scene_starts = [0.0] + offs   # приблизительное начало каждой сцены во времени финала
    sfx_events: list[tuple[str, float]] = []
    for pos, v in enumerate(survived):
        sc = _scene_by_index(state, v["index"])
        if sc and sc.sfx:
            sfx_path = str(workdir / f"sfx_{v['index']}.mp3")
            run(asm.build_sfx_synth_cmd(sfx_path))   # синтез notify-тона
            sfx_events.append((sfx_path, scene_starts[pos] if pos < len(scene_starts) else 0.0))
    if state["music_path"]:
        mixed = str(workdir / "mixed.mp4")
        run(asm.build_music_mix_cmd(current, state["music_path"], sfx_events, total, mixed))
        current = mixed
    elif sfx_events:
        errors.append("assemble: есть SFX, но нет музыки — SFX-проход пропущен")

    # 4) субтитры по тумблеру
    if state["subtitles_enabled"]:
        ass_scenes = _subtitle_scenes(state, survived, scene_starts, durations)
        ass_path = str(workdir / "subs.ass")
        with open(ass_path, "w", encoding="utf-8") as fh:
            fh.write(asm.build_ass(ass_scenes))
        subbed = str(workdir / "final_subbed.mp4")
        run(asm.build_subtitles_cmd(current, ass_path, subbed))
        current = subbed

    logger.info("assemble: final={} scenes={}/{}", current, len(survived),
                len(state["scene_videos"]))
    return {"final_video_path": current, "errors": errors}


def _scene_by_index(state: GeneratorState, index: int):
    """Возвращает Scene из brief по index (или None)."""
    for sc in state["brief"].scenes:
        if sc.index == index:
            return sc
    return None


def _subtitle_scenes(state, survived, scene_starts, durations) -> list[dict]:
    """Собирает [{start, end, text}] для ASS из subtitle_ru уцелевших сцен."""
    out: list[dict] = []
    for pos, v in enumerate(survived):
        sc = _scene_by_index(state, v["index"])
        if sc and sc.subtitle_ru:
            start = scene_starts[pos] if pos < len(scene_starts) else 0.0
            out.append({"start": start, "end": start + durations[pos],
                        "text": sc.subtitle_ru})
    return out


def qa_brightness_node(state: GeneratorState, *, probe_yavg=_probe_yavg) -> dict:
    """QA-гейт яркости: YAVG ~0 по всей длине → брак. Graceful.

    Args:
        state: стейт (final_video_path).
        probe_yavg: инъектируемый источник YAVG-значений.

    Returns:
        dict с errors (если брак) — final_video_path не меняется.
    """
    errors = list(state["errors"])
    path = state["final_video_path"]
    if not path:
        return {"errors": errors}
    try:
        yavg = probe_yavg(path)
    except Exception as e:  # noqa: BLE001 — QA graceful
        logger.warning("qa_brightness probe failed: {}", e)
        return {"errors": errors}
    if yavg and max(yavg) < 1.0:      # яркость около нуля по всей длине → чёрное
        errors.append(f"qa: ролик тёмный по всей длине (YAVG max={max(yavg):.2f}) — вероятный брак")
        logger.warning("qa_brightness: dark video {}", path)
    return {"errors": errors}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2b_assembly_nodes.py -v -k "assemble or qa"`
Expected: PASS (5 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/assembly_nodes.py tests/test_b2b_assembly_nodes.py
git commit -m "feat(content-factory): узлы assemble + qa_brightness (B2b)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 4: Узлы persist_prompts + persist_draft

**Files:**
- Modify: `backend/agents/content/factory/assembly_nodes.py`
- Test: `tests/test_b2b_assembly_nodes.py` (дополнить)

**Interfaces:**
- Consumes: `GeneratorState`, `PromptLibrary`/`ContentDraft` (models), `storyboard_repo.mark_produced` (существует).
- Produces:
  - `persist_prompts_node(state, *, session_factory) -> dict` — provider_prompt каждой СНЯТОЙ сцены → PromptLibrary (provider=video_provider, scene_type, prompt_template, rating=0, example_result=путь). Graceful.
  - `persist_draft_node(state, *, session_factory) -> dict` — создаёт ContentDraft (rubric из ниши, niche, post_text из topic, video_path=final, video_status=ok/failed, status=review, errors, kie_task_ids из scene_videos task_id), затем mark_produced(storyboard_id, draft_id). Возвращает draft_id.

- [ ] **Step 1: Write the failing test (дополнить)**

```python
# tests/test_b2b_assembly_nodes.py — добавить
from unittest.mock import MagicMock


def _factory():
    def _f():
        s = MagicMock()
        cm = MagicMock()
        cm.__enter__.return_value = s
        cm.__exit__.return_value = None
        return cm
    return _f


def test_persist_prompts_writes_survived(monkeypatch):
    brief = _brief([_scene(0), _scene(1)])
    st = _gstate(brief=brief, video_provider="veo",
                 scene_prompts=[{"index": 0, "provider_prompt": "P0"},
                                {"index": 1, "provider_prompt": "P1"}],
                 scene_videos=[
                     {"index": 0, "path": "/m/s0.mp4", "status": "ok", "muted": True},
                     {"index": 1, "path": None, "status": "failed", "muted": True}])
    added = []
    def _fac():
        s = MagicMock(); s.add = lambda o: added.append(o)
        cm = MagicMock(); cm.__enter__.return_value = s; cm.__exit__.return_value = None
        return cm
    out = an.persist_prompts_node(st, session_factory=_fac)
    assert len(added) == 1      # только снятая сцена 0


def test_persist_draft_creates_and_marks(monkeypatch):
    marks = {}
    monkeypatch.setattr(an, "mark_produced",
                        lambda **kw: marks.update(kw))
    brief = _brief([_scene(0)])
    st = _gstate(brief=brief, storyboard_id="sid-1", final_video_path="/m/final.mp4",
                 scene_videos=[{"index": 0, "path": "/m/s0.mp4", "task_id": "t0",
                                "status": "ok", "muted": True}])
    out = an.persist_draft_node(st, session_factory=_factory())
    assert out["draft_id"]
    assert marks["storyboard_id"] == "sid-1"
    assert marks["draft_id"] == out["draft_id"]


def test_persist_draft_video_status_failed_when_no_final(monkeypatch):
    monkeypatch.setattr(an, "mark_produced", lambda **kw: None)
    st = _gstate(brief=_brief([_scene(0)]), storyboard_id="sid",
                 final_video_path=None,
                 scene_videos=[{"index": 0, "path": None, "status": "failed", "muted": True}])
    out = an.persist_draft_node(st, session_factory=_factory())
    assert out["draft_id"]      # черновик создаётся даже при провале (на ревью)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2b_assembly_nodes.py -v -k "persist"`
Expected: FAIL — узлы не найдены.

- [ ] **Step 3: Дополнить assembly_nodes.py**

Добавить импорты вверху:
```python
import uuid
from backend.agents.content.factory.storyboard_repo import mark_produced
from backend.db.models import ContentDraft, PromptLibrary
from backend.db.session import get_session
```

Добавить узлы:
```python
def persist_prompts_node(
    state: GeneratorState, *, session_factory=get_session,
) -> dict:
    """Пишет provider-промпты снятых сцен в prompt_library (rating=0). Graceful.

    Args:
        state: стейт (scene_prompts, scene_videos, video_provider).
        session_factory: фабрика сессии.

    Returns:
        dict с errors (не критично при сбое).
    """
    errors = list(state["errors"])
    survived_idx = {v["index"] for v in state["scene_videos"] if v.get("path")}
    try:
        with session_factory() as s:
            for pr in state["scene_prompts"]:
                if pr["index"] not in survived_idx:
                    continue
                row = PromptLibrary(
                    provider=state["video_provider"], scene_type="scene",
                    prompt_template=pr.get("provider_prompt", ""), rating=0,
                    example_result=state["final_video_path"])  # связь промпт→результат
                row.id = uuid.uuid4()
                s.add(row)
            s.commit()
    except Exception as e:  # noqa: BLE001 — наполнение библиотеки не критично
        logger.warning("persist_prompts failed: {}", e)
        errors.append(f"persist_prompts: {e}")
    return {"errors": errors}


def persist_draft_node(
    state: GeneratorState, *, session_factory=get_session,
) -> dict:
    """Создаёт content_drafts (status=review) и замыкает storyboard на produced.

    Args:
        state: стейт (final_video_path, brief, storyboard_id, scene_videos, errors).
        session_factory: фабрика сессии.

    Returns:
        dict с draft_id.
    """
    brief = state["brief"]
    task_ids = {str(v["index"]): v.get("task_id")
                for v in state["scene_videos"] if v.get("task_id")}
    draft = ContentDraft(
        rubric=f"factory-{state['niche']}", niche=state["niche"],
        post_text=brief.topic if brief else state["topic"],
        image_path=None, video_path=state["final_video_path"],
        video_status="ok" if state["final_video_path"] else "failed",
        status="review", errors=state["errors"] or None,
        kie_task_ids=task_ids or None)
    draft.id = uuid.uuid4()
    with session_factory() as s:
        s.add(draft)
        s.commit()
    draft_id = str(draft.id)
    if state["storyboard_id"]:
        mark_produced(session_factory=session_factory,
                      storyboard_id=state["storyboard_id"], draft_id=draft_id)
    logger.info("persist_draft: {} storyboard={}", draft_id, state["storyboard_id"])
    return {"draft_id": draft_id}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2b_assembly_nodes.py -v`
Expected: PASS (все узлы B2b)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/assembly_nodes.py tests/test_b2b_assembly_nodes.py
git commit -m "feat(content-factory): узлы persist_prompts + persist_draft (B2b)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 5: Полный граф B2 (B2a + B2b)

**Files:**
- Modify: `backend/agents/content/factory/generator_graph.py`
- Test: `tests/test_b2b_graph.py`

**Interfaces:**
- Consumes: 6 узлов B2a + 4 узла B2b.
- Produces: `run_full(*, niche, storyboard_id=None, client=None, session_factory=None) -> dict` — прогон полного графа B2 (load_storyboard → … → generate_music → assemble → qa_brightness → persist_prompts → persist_draft). Существующий `run()` (только B2a) НЕ ломаем.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_b2b_graph.py
import asyncio
from unittest.mock import AsyncMock, MagicMock
from backend.agents.content.factory import generator_graph as gg
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief


def _brief():
    hero = HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер")
    return VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                      style_preset="cinematic", cast=[hero],
                      scenes=[Scene(index=0, visual_desc="v", motion="m",
                              shot_type="общий", duration_sec=3.0, dialogue=None,
                              cast_in_scene=["мастер"])])


def test_full_graph_registers_b2b_nodes():
    g = gg._build_full_graph(client=AsyncMock(), session_factory=MagicMock())
    for node in ("assemble", "qa_brightness", "persist_prompts", "persist_draft"):
        assert node in g.nodes


def test_full_run_reaches_draft(monkeypatch):
    from backend.agents.content.factory import media_nodes as mn
    from backend.agents.content.factory import assembly_nodes as an
    monkeypatch.setattr(mn, "load_approved", lambda **kw: {
        "id": "sid-1", "niche": "sto", "topic": "ТО", "video_provider": "veo",
        "subtitles_enabled": False, "brief": _brief(),
        "scene_prompts": [{"index": 0, "provider_prompt": "P", "is_continuity": False}]})
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "generate_music_suno", AsyncMock(return_value="http://x/m.mp3"))
    # монтаж на моках: не запускаем реальный ffmpeg
    monkeypatch.setattr(an, "_run", lambda c: None)
    monkeypatch.setattr(an, "_probe_duration", lambda p: 3.0)
    monkeypatch.setattr(an, "_probe_yavg", lambda p: [120.0])
    monkeypatch.setattr(an, "mark_produced", lambda **kw: None)
    client = AsyncMock(); client.create_and_wait.return_value = ("http://x/a.mp4", "t")
    out = asyncio.run(gg.run_full(
        niche="sto", client=client, session_factory=MagicMock()))
    assert out["final_video_path"]
    assert out["draft_id"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2b_graph.py -v`
Expected: FAIL — `_build_full_graph` / `run_full` не найдены.

- [ ] **Step 3: Расширить generator_graph.py**

Добавить импорт узлов B2b и функции полного графа (существующие `_build_graph`/`run` НЕ трогаем):
```python
from backend.agents.content.factory import assembly_nodes as bnodes


def _build_full_graph(*, client, session_factory):
    """Собирает полный граф B2 (B2a-генератор + B2b-монтаж).

    Args:
        client: KieClient.
        session_factory: фабрика сессии.

    Returns:
        Скомпилированный граф.
    """
    g = StateGraph(GeneratorState)
    # B2a
    g.add_node("load_storyboard", partial(nodes.load_storyboard_node, session_factory=session_factory))
    g.add_node("generate_voices", partial(nodes.generate_voices_node, client=client))
    g.add_node("ensure_ref_frames", partial(nodes.ensure_ref_frames_node, client=client, session_factory=session_factory))
    g.add_node("generate_scene_frames", partial(nodes.generate_scene_frames_node, client=client))
    g.add_node("generate_videos", partial(nodes.generate_videos_node, client=client))
    g.add_node("generate_music", nodes.generate_music_node)
    # B2b — assemble/qa через partial с ЯВНЫМИ run/probe/probe_yavg (ссылка на
    # модульные функции). Голый bnodes.assemble_node связал бы дефолт run=_run в
    # __kwdefaults__ при импорте, и monkeypatch(an._run) в тестах не подхватился
    # бы; partial(..., run=bnodes._run) резолвит имя при построении графа (внутри
    # run_full, уже ПОСЛЕ monkeypatch теста) — мок подхватывается.
    g.add_node("assemble", partial(bnodes.assemble_node, run=bnodes._run, probe=bnodes._probe_duration))
    g.add_node("qa_brightness", partial(bnodes.qa_brightness_node, probe_yavg=bnodes._probe_yavg))
    g.add_node("persist_prompts", partial(bnodes.persist_prompts_node, session_factory=session_factory))
    g.add_node("persist_draft", partial(bnodes.persist_draft_node, session_factory=session_factory))
    g.set_entry_point("load_storyboard")
    g.add_edge("load_storyboard", "generate_voices")
    g.add_edge("generate_voices", "ensure_ref_frames")
    g.add_edge("ensure_ref_frames", "generate_scene_frames")
    g.add_edge("generate_scene_frames", "generate_videos")
    g.add_edge("generate_videos", "generate_music")
    g.add_edge("generate_music", "assemble")
    g.add_edge("assemble", "qa_brightness")
    g.add_edge("qa_brightness", "persist_prompts")
    g.add_edge("persist_prompts", "persist_draft")
    g.add_edge("persist_draft", END)
    return g.compile()


async def run_full(
    *, niche: str, storyboard_id: str | None = None,
    client=None, session_factory=None,
) -> dict:
    """Прогоняет полный граф B2 (генерация + монтаж) до черновика.

    Args:
        niche: ниша.
        storyboard_id: явная раскадровка (None → первая approved).
        client: KieClient (None → из env).
        session_factory: фабрика сессии (None → get_session).

    Returns:
        Финальный GeneratorState как dict (final_video_path, draft_id).
    """
    client = client or _load_kie_client()
    session_factory = session_factory or get_session
    compiled = _build_full_graph(client=client, session_factory=session_factory)
    initial: GeneratorState = {
        "storyboard_id": storyboard_id, "niche": niche, "topic": "",
        "video_provider": "", "subtitles_enabled": False, "brief": None,
        "scene_prompts": [], "scene_voices": [], "ref_frames": {},
        "scene_frames": [], "scene_videos": [], "music_path": None,
        "final_video_path": None, "draft_id": None, "errors": [],
    }
    return await compiled.ainvoke(initial)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2b_graph.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Полный регресс фабрики (B1 + B2a + B2b)**

Run: `.venv/bin/pytest tests/test_factory_schemas.py tests/test_factory_validation.py tests/test_factory_memory_models.py tests/test_factory_planner.py tests/test_factory_b1_schemas.py tests/test_factory_b1_validation.py tests/test_factory_prompt_engineer.py tests/test_factory_production.py tests/test_b2a_storyboard_repo.py tests/test_b2a_media_clients.py tests/test_b2a_media_nodes.py tests/test_b2a_generator.py tests/test_b2b_assembler.py tests/test_b2b_assembly_nodes.py tests/test_b2b_graph.py -v`
Expected: PASS (вся фабрика зелёная)

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/factory/generator_graph.py tests/test_b2b_graph.py
git commit -m "feat(content-factory): полный граф B2 (генерация + монтаж) + run_full

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 6: E2E-прогон монтажа на реальном ffmpeg (ручной, вне TDD)

**Files:**
- Create: `scripts/e2e_assembly_smoke.py` (одноразовый smoke, не в suite)

**Цель:** доказать, что построенные assembler-командой ffmpeg-цепочки реально работают на локальном ffmpeg (не только строятся). Это единственное место с реальным бинарником.

- [ ] **Step 1: Написать smoke-скрипт**

```python
# scripts/e2e_assembly_smoke.py
"""Одноразовый smoke: собирает мини-ролик из 2 синтетических клипов через assembler.

Проверяет, что build_norm_cmd/build_concat_cmd реально исполняются ffmpeg.
Запуск: .venv/bin/python scripts/e2e_assembly_smoke.py
Требует установленный ffmpeg. НЕ входит в pytest-suite.
"""
import subprocess
import tempfile
from pathlib import Path

from backend.agents.content.factory import assembler as asm


def _make_clip(path: str, color: str, dur: float) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i",
         f"color=c={color}:s=640x360:d={dur}", "-f", "lavfi",
         "-i", f"sine=frequency=440:duration={dur}",
         "-shortest", "-c:v", "libx264", "-c:a", "aac", path],
        check=True, capture_output=True)


def main() -> None:
    d = Path(tempfile.mkdtemp())
    s0, s1 = str(d / "s0.mp4"), str(d / "s1.mp4")
    _make_clip(s0, "red", 3.0)
    _make_clip(s1, "blue", 3.0)
    n0, n1 = str(d / "n0.mp4"), str(d / "n1.mp4")
    subprocess.run(asm.build_norm_cmd(s0, n0, muted=False), check=True, capture_output=True)
    subprocess.run(asm.build_norm_cmd(s1, n1, muted=True), check=True, capture_output=True)
    final = str(d / "final.mp4")
    subprocess.run(asm.build_concat_cmd([n0, n1], [3.6, 3.6], final),
                   check=True, capture_output=True)
    assert Path(final).exists() and Path(final).stat().st_size > 0
    print(f"OK: собран {final} ({Path(final).stat().st_size} байт)")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Прогнать smoke**

Run: `.venv/bin/python scripts/e2e_assembly_smoke.py`
Expected: `OK: собран .../final.mp4 (...байт)` — реальный ffmpeg отработал assembler-цепочки. Если падает — цепочка фильтров содержит ошибку (чинить в assembler.py, не в smoke).

- [ ] **Step 3: Commit**

```bash
git add scripts/e2e_assembly_smoke.py
git commit -m "test(content-factory): E2E smoke монтажа на реальном ffmpeg

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Что НЕ входит в этот план (бэклог)

- Human-gate UI/CLI (апрув draft→approved, запуск run_full) — отдельный этап.
- Обновление рейтингов prompt_library по метрикам площадок (петля обучения).
- Восстановление storyboard из in_production при обрыве B2 (сейчас залипает — ручной ре-апрув; из финального ревью B2a Minor #3).
- Оценка duration_sec говорящих сцен по длине реплики в B1; реквизит-инвариант; параллельная музыка; SFX-профиль в конфиг ниши.
