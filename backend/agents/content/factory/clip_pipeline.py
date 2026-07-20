"""Конвейер сборки клипа по готовой песне.

Раскадровка строится из текста песни напрямую, без Сценариста: слова уже
написаны, выдумывать три варианта не нужно. Готовый Script уходит в
production_graph.run(script=...).
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Callable

from loguru import logger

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


# ЗАГЛУШКИ задачи 9 (кадры, сборка, доставка). Существуют, чтобы clip_job мог
# импортировать конвейер целиком уже сейчас; настоящая реализация — Task 9.
async def build_frames(script: Script, *, photo_path: str | None) -> list[dict]:
    """Старт-кадры сцен с лицом героя. Реализация — Task 9."""
    raise NotImplementedError("build_frames будет реализована в Task 9")


async def assemble_clip(videos: list[dict], *, music_path: str | None,
                        script: Script) -> str:
    """Склейка клипа с музыкой и субтитрами. Реализация — Task 9."""
    raise NotImplementedError("assemble_clip будет реализована в Task 9")


async def deliver_clip(job_id: str, *, contact: str, kind: str) -> None:
    """Доставка подписанной ссылки. Реализация — Task 9."""
    raise NotImplementedError("deliver_clip будет реализована в Task 9")
