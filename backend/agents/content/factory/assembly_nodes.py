"""Узлы монтажа B2b: assemble → qa_brightness → persist_prompts → persist_draft.

assemble обобщает assemble_reel.sh под N уцелевших сцен. Фатал без единого видео,
иначе graceful-деградация (собираем из имеющихся, errors+). qa_brightness —
дешёвый программный гейт (signalstats YAVG) против «чёрного ролика».
"""
from __future__ import annotations

import json
import subprocess
import uuid

from loguru import logger

from backend.agents.content.factory import assembler as asm
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.media_state import GeneratorState
from backend.agents.content.factory.storyboard_repo import mark_produced
from backend.db.models import ContentDraft, PromptLibrary
from backend.db.session import get_session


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
    aspect = state.get("aspect_ratio", "9:16")
    for v in survived:
        dest = str(workdir / f"norm_{v['index']}.mp4")
        run(asm.build_norm_cmd(v["path"], dest, muted=bool(v.get("muted")), aspect_ratio=aspect))
        norm_paths.append(dest)
        durations.append(probe(dest))

    # аутро: PNG-эмблема → mp4 → нормализация → последняя muted-сцена в concat.
    # НЕ пост-проход: так total (для -shortest музыки и -t voice-over) включает аутро.
    if cfg.OUTRO_ENABLED and cfg.OUTRO_EMBLEM_PATH.exists():
        outro_raw = str(workdir / "outro_raw.mp4")
        run(asm.build_outro_cmd(str(cfg.OUTRO_EMBLEM_PATH), cfg.OUTRO_DURATION_SEC, aspect, outro_raw))
        outro_norm = str(workdir / "outro_norm.mp4")
        run(asm.build_norm_cmd(outro_raw, outro_norm, muted=True, aspect_ratio=aspect))
        norm_paths.append(outro_norm)
        durations.append(probe(outro_norm))
    elif cfg.OUTRO_ENABLED:
        errors.append(f"assemble: аутро включено, но нет эмблемы {cfg.OUTRO_EMBLEM_PATH} — ролик без аутро")

    # 2) склейка видео+голос
    concat_dest = str(workdir / "concat.mp4")
    run(asm.build_concat_cmd(norm_paths, durations, concat_dest))
    total = round(sum(durations) - (len(durations) - 1) * asm.XF, 3)
    current = concat_dest

    # offs/scene_starts нужны и voice-over-блоку, и музыке — считаем один раз здесь.
    offs = asm.compute_offsets(durations)
    # УПРОЩЕНИЕ (осознанное, НЕ баг): начало сцены ≈ её xfade-offset. Из-за нахлёста
    # переходов реальное начало на ~XF раньше, но для короткого notify-«пиу» и
    # подписей смещение ±0.5с незаметно. Точный тайминг — в бэклоге, не чинить на E2E.
    scene_starts = [0.0] + offs   # приблизительное начало каждой сцены во времени финала

    # 2.5) voice-over: закадровые реплики поверх видео (ДО музыки — музыка duck'ается
    # под весь голос). Все реплики идут закадром (липсинк отключен), offset последователен.
    vo_events = _voiceover_events(state["scene_voices"], survived, scene_starts, probe)
    if vo_events:
        vo_dest = str(workdir / "voiceover.mp4")
        run(asm.build_voiceover_mix_cmd(current, vo_events, vo_dest))
        current = vo_dest

    # 3) музыка (ducking) + SFX — отдельным проходом, если есть музыка.
    # SFX синтезируется (notify-тон), sc.sfx — флаг/описание, НЕ путь к файлу.
    sfx_events: list[tuple[str, float]] = []
    for pos, v in enumerate(survived):
        sc = _scene_by_index(state, v["index"])
        if sc and sc.sfx:
            sfx_path = str(workdir / f"sfx_{v['index']}.mp3")
            run(asm.build_sfx_synth_cmd(sfx_path))   # синтез notify-тона
            sfx_events.append((sfx_path, scene_starts[pos] if pos < len(scene_starts) else 0.0))
    if state["music_path"]:
        mixed = str(workdir / "mixed.mp4")
        if state.get("mode") == "music_clip":
            # клип: трек — основная дорожка на полной громкости, без ducking
            run(asm.build_music_overlay_cmd(current, state["music_path"], total, mixed))
        else:
            run(asm.build_music_mix_cmd(current, state["music_path"], sfx_events, total, mixed))
        current = mixed
    elif sfx_events:
        errors.append("assemble: есть SFX, но нет музыки — SFX-проход пропущен")

    # 4) субтитры по тумблеру
    if state["subtitles_enabled"]:
        ass_scenes = _subtitle_scenes(state, survived, scene_starts, durations, probe)
        ass_path = str(workdir / "subs.ass")
        with open(ass_path, "w", encoding="utf-8") as fh:
            fh.write(asm.build_ass(ass_scenes))
        subbed = str(workdir / "final_subbed.mp4")
        run(asm.build_subtitles_cmd(current, ass_path, subbed))
        current = subbed

    logger.info("assemble: final={} scenes={}/{}", current, len(survived),
                len(state["scene_videos"]))
    return {"final_video_path": current, "errors": errors}


def _line_events(scene_voices, survived, scene_starts, probe=_probe_duration) -> list[dict]:
    """Per-line события с АБСОЛЮТНЫМ временем финала, реплики сцены встык.

    Все реплики с path включаются (фильтра on_screen нет — липсинка нет, весь
    звук идёт закадром). Внутри сцены реплики идут последовательно:
    start(i) = начало_сцены + Σ длительностей реплик [0..i-1]. text=None здесь;
    заполняется в _subtitle_scenes по brief. Единый источник таймингов для
    voice-over и субтитров — иначе рассинхрон.

    Args:
        scene_voices: [{index, lines:[{role,on_screen,path|None}]}].
        survived: уцелевшие scene_videos [{index, path}].
        scene_starts: начала сцен во времени финала (по позиции в survived).
        probe: ffprobe-длительность mp3 (тесты подменяют).

    Returns:
        [{index, path, text, start, end}] по порядку сцен и реплик.
    """
    by_index = {v["index"]: v for v in scene_voices}
    events: list[dict] = []
    # Глобальный непрерывный курсор: реплики идут ВСТЫК через все сцены, не
    # сбрасываются на границе сцены. Иначе при закадре, где реплика длиннее
    # своей сцены (напр. 21с голоса на 5с видео), голос следующей сцены стартует
    # поверх недоговорившей предыдущей → каша наложенных голосов. Реплика не может
    # начаться раньше появления своей сцены (иначе субтитр раньше кадра), но если
    # прошлая ещё звучит — ждёт её конца: start = max(начало_сцены, конец_прошлой).
    cursor = 0.0
    for pos, sv_video in enumerate(survived):
        scene_start = scene_starts[pos] if pos < len(scene_starts) else cursor
        sv = by_index.get(sv_video["index"])
        if not sv:
            continue
        cursor = max(cursor, scene_start)
        for ln in sv.get("lines", []):
            if not ln.get("path"):
                continue
            dur = probe(ln["path"])
            events.append({"index": sv_video["index"], "path": ln["path"],
                           "text": None, "start": cursor, "end": cursor + dur})
            cursor += dur
    return events


def _voiceover_events(scene_voices, survived, scene_starts, probe=_probe_duration) -> list[tuple[str, float]]:
    """(путь_voice, offset_сек) закадровых реплик — тонкая обёртка над _line_events."""
    return [(e["path"], e["start"])
            for e in _line_events(scene_voices, survived, scene_starts, probe)]


def _scene_by_index(state: GeneratorState, index: int):
    """Возвращает Scene из brief по index (или None)."""
    for sc in state["brief"].scenes:
        if sc.index == index:
            return sc
    return None


def _subtitle_scenes(state, survived, scene_starts, durations, probe=_probe_duration) -> list[dict]:
    """Собирает [{start, end, text}] для ASS.

    Приоритет — по репликам (новый формат): каждая озвученная Line → субтитр с
    таймингом её голоса (тот же offset+длительность, что voice-over → синхрон без
    STT). text = line.text дословно (что произнёс TTS). Fallback (старые
    storyboard без озвученных lines): одна подпись subtitle_ru на всю сцену.

    scene_voices["lines"] несёт {role, on_screen, path|None} — БЕЗ text (см.
    media_nodes._synthesize_voices_node). Но он строится 1:1 позиционно из
    brief.scenes[].lines (та же длина, тот же порядок, path=None не выбрасывает
    элемент — только помечает неудачу). Поэтому текст берём из sc.lines[li] по
    ТОЙ ЖЕ позиции li в scene_voices["lines"], на которой найден path — а не из
    отдельно re-индексированного списка "только озвученные". Так индекс не
    съезжает, если в сцене есть реплика без голоса (path=None) перед озвученной.
    """
    events = _line_events(state["scene_voices"], survived, scene_starts, probe)
    by_index = {sv["index"]: sv for sv in state["scene_voices"]}
    out: list[dict] = []
    cursor_by_scene: dict[int, int] = {}
    for ev in events:
        sv = by_index.get(ev["index"])
        sc = _scene_by_index(state, ev["index"])
        sv_lines = sv["lines"] if sv else []
        # ищем следующую (после cursor) позицию li в scene_voices["lines"] с этим path,
        # чтобы взять sc.lines[li].text той же позиции — синхронно с _line_events
        li = cursor_by_scene.get(ev["index"], 0)
        while li < len(sv_lines) and sv_lines[li].get("path") != ev["path"]:
            li += 1
        cursor_by_scene[ev["index"]] = li + 1
        if sc and li < len(sc.lines):
            full_text = sc.lines[li].text
            chunks = asm.split_into_chunks(full_text)
            total_words = sum(len(c.split()) for c in chunks)
            window = ev["end"] - ev["start"]
            cur = ev["start"]
            for ch in chunks:
                frac = len(ch.split()) / total_words if total_words else 0.0
                seg = window * frac
                out.append({"start": cur, "end": cur + seg, "text": ch})
                cur += seg
    if out:
        return out
    # fallback: старый формат subtitle_ru (одна подпись на сцену)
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
        errors.append(f"qa: низкая яркость по всей длине (YAVG max={max(yavg):.2f}) — вероятный брак")
        logger.warning("qa_brightness: dark video {}", path)
    return {"errors": errors}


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
    did = uuid.uuid4()
    draft.id = did
    with session_factory() as s:
        s.add(draft)
        s.commit()
    # локальный did, НЕ draft.id: после commit объект detached (expire-on-commit),
    # обращение к draft.id вне сессии = DetachedInstanceError (E2E 2026-07-07).
    draft_id = str(did)
    if state["storyboard_id"]:
        mark_produced(session_factory=session_factory,
                      storyboard_id=state["storyboard_id"], draft_id=draft_id)
    logger.info("persist_draft: {} storyboard={}", draft_id, state["storyboard_id"])
    return {"draft_id": draft_id}
