"""Конвейер сборки клипа по готовой песне.

Раскадровка строится из текста песни напрямую, без Сценариста: слова уже
написаны, выдумывать три варианта не нужно. Готовый Script уходит в
production_graph.run(script=...).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

import httpx
from loguru import logger

from backend.channels.email_unisender import get_email_channel
from backend.channels.base import ChannelRecipient
from backend.core import clip_signing
from backend.core.settings import settings
from backend.services.notify import send_telegram_alert as send_telegram

from . import assembler as asm
from . import media_config as cfg
from backend.services.kie_client import KieClient

from .media_clients import upload_file
from .media_nodes import _silent_start_frame
from .script_schemas import Beat, Script

_MARKER = re.compile(r"^\s*\[[^\]]*\]\s*$")

# Ниша для папки ассетов кадров: у клипа ниши нет, но _silent_start_frame
# требует её как часть пути.
CLIP_NICHE = "clip"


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


def build_frame_prompt(tone: str, action: str) -> str:
    """Собирает промпт кадра: лицо героя неизменно, всё остальное — свободно.

    Промпт выверен пробами на живом API 2026-07-20, каждая строка закрывает
    свой дефект:
    - свобода одежды и обстановки заявлена явно: иначе seedream копирует
      референс буквально и тащит в застолье рабочий бейдж с рубашки;
    - строка песни подаётся как настроение, а не как сцена: «через огонь и
      лёд» модель поняла буквально и выдала фэнтези с костром и глыбой льда
      вместо тёплого кадра дружеской встречи;
    - запрет текста стоит ПОСЛЕДНИМ и в жёсткой форме. Строку песни модель
      приняла за подпись к кадру, перевела на английский и вписала
      заголовком. Мягкая формулировка («никакого текста… в кадре»)
      seedream игнорирует — проверено: кадр, сгенерированный уже с ней,
      всё равно нёс надпись. Работает только перечисление через
      «ЗАПРЕЩЕНО» и «БЕЗ ЕДИНОЙ БУКВЫ» (проба советника). Текст в кадре —
      брак: поверх него ляжет ещё и прожигаемый субтитр.

    Args:
        tone: тон клипа из раскадровки.
        action: строка песни — задаёт настроение кадра.

    Returns:
        Готовый промпт для image→image модели.
    """
    return (
        f"На референс-фото — герой клипа. Сохрани ЕГО ЛИЦО без изменений: "
        f"черты, возраст, причёску, форму головы — человек должен остаться "
        f"узнаваемым. Всё остальное перерисуй заново: одежду, позу, ракурс, "
        f"освещение и фон подбирай под настроение, не копируй их с фото. "
        f"Живая фотография из жизни, реалистичная, с живой обстановкой вокруг "
        f"героя. "
        f"Настроение кадра (НЕ изображай буквально, это строка песни): "
        f"«{action}». Стиль: {tone}. "
        f"ЗАПРЕЩЕНО: любой текст, надписи, титры, субтитры, слова, буквы, "
        f"логотипы в кадре. Кадр БЕЗ ЕДИНОЙ БУКВЫ."
    )


async def build_frames(script: Script, *, photo_path: str | None) -> list[dict]:
    """Готовит старт-кадры сцен с лицом героя.

    Каждый кадр идёт image→image от фото героя: без референса Nano рисует
    случайное лицо, и клип перестаёт быть поздравлением конкретному человеку.
    Grok принимает только публичные URL, поэтому локальный кадр
    выкладывается через upload_file.

    Args:
        script: раскадровка песни.
        photo_path: локальный путь к фото героя.

    Returns:
        Список `{"index", "prompt", "frame_url"}` по порядку сцен.
    """
    client = KieClient(base_url=cfg.KIE_BASE_URL,
                       api_key=os.environ["KIE_API_KEY"])

    async def one(beat: Beat) -> dict:
        prompt = build_frame_prompt(script.tone, beat.action)
        # image_provider задан ЯВНО: у OpenRouter-пути контракт image→image
        # не выверен и референс там игнорируется — смена умолчания молча
        # увела бы клип туда, и лицо героя пропало бы при «успешной» сборке.
        local = await _silent_start_frame(client, prompt, CLIP_NICHE,
                                          beat.index, ref_path=photo_path,
                                          image_provider="kie")
        url = local if local.startswith("http") else await upload_file(local)
        return {"index": beat.index, "prompt": prompt, "frame_url": url}

    frames = await asyncio.gather(*(one(b) for b in script.beats))
    return sorted(frames, key=lambda f: f["index"])


def build_still_scene_cmd(png: str, dur: float, dest: str) -> list[str]:
    """Делает видеофрагмент из одного кадра с медленным наездом.

    Нужен там, где генерация сцены не удалась: клип должен остаться
    целым, а не получить дыру или битый фрагмент.

    Args:
        png: путь к старт-кадру.
        dur: длительность фрагмента, секунды.
        dest: путь результата.

    Returns:
        Команда ffmpeg списком аргументов.
    """
    zoom = f"zoompan=z='min(zoom+0.0006,1.10)':d={int(dur * 25)}:s=720x1280:fps=25"
    return ["ffmpeg", "-y", "-loop", "1", "-i", png, "-t", f"{dur}",
            "-vf", zoom, "-c:v", "libx264", "-pix_fmt", "yuv420p", dest]


def _run_ffmpeg(cmd: list[str]) -> None:
    """Запускает ffmpeg-команду (подменяется в тестах)."""
    subprocess.run(cmd, check=True, capture_output=True, timeout=600)


async def _download(url: str, dest: str) -> str:
    """Скачивает сцену и оставляет в ней ровно одну видеодорожку.

    Grok отдаёт mp4 с вложенной обложкой-mjpeg рядом с видео и звуком.
    Монтаж берёт дорожки как `0:v`, что захватывает и обложку — фильтр
    падает с Invalid argument. Kling такого не отдавал, поэтому в
    контент-фабрике проблема не возникала; чиним у себя, не трогая общий
    assembler.

    Args:
        url: ссылка на готовый фрагмент.
        dest: куда положить файл.

    Returns:
        Локальный путь к очищенному файлу.
    """
    raw = f"{dest}.raw.mp4"
    async with httpx.AsyncClient(timeout=300) as http:
        resp = await http.get(url)
        resp.raise_for_status()
        Path(raw).write_bytes(resp.content)
    # -map 0:v:0 — первая видеодорожка; -map 0:a? — звук, если он есть.
    _run_ffmpeg(["ffmpeg", "-y", "-i", raw, "-map", "0:v:0", "-map", "0:a?",
                 "-c", "copy", dest])
    Path(raw).unlink(missing_ok=True)
    return dest


def _subtitle_scenes(script: Script) -> list[dict]:
    """Тайминги субтитров: строчка песни на сцену, равномерно."""
    sec = float(cfg.CLIP_SCENE_SEC)
    return [{"start": i * sec, "end": (i + 1) * sec, "text": b.line or ""}
            for i, b in enumerate(script.beats)]


async def assemble_clip(videos: list[dict], *, music_path: str | None,
                        script: Script, job_id: str) -> str:
    """Склеивает сцены в клип, кладёт трек и прожигает субтитры.

    Статичные сцены (`status="still"`) — это PNG, а не видео: они сперва
    превращаются в фрагмент с наездом, иначе склейка получит картинку там,
    где ждёт видео, и развалится именно на неудачной сцене.

    Args:
        videos: результаты render_scenes.
        music_path: путь к треку Suno; None — клип без музыки.
        script: раскадровка (нужна для субтитров).
        job_id: идентификатор задачи — имя файла, чтобы прогоны не затирались.

    Returns:
        Путь к готовому mp4.

    Raises:
        ValueError: не уцелело ни одной сцены.
    """
    if not videos:
        raise ValueError("ни одной сцены не собралось — клип не из чего собрать")

    workdir = cfg.MEDIA_DIR / "clip" / job_id
    workdir.mkdir(parents=True, exist_ok=True)
    scene_sec = float(cfg.CLIP_SCENE_SEC)

    norm_paths: list[str] = []
    durations: list[float] = []
    for v in videos:
        idx = v["index"]
        # Имя исходника несёт расширение (ffmpeg разбирает PNG-заглушку и mp4
        # разными фильтрами) и префикс индекса — KIE отдаёт разным сценам
        # одинаковые имена вроде 0.mp4, и без префикса они затрут друг друга.
        name = Path(v["path"]).name or "scene.mp4"
        src = await _download(v["path"], str(workdir / f"{idx}_{name}"))
        if v.get("status") == "still":
            still = str(workdir / f"still_{idx}.mp4")
            _run_ffmpeg(build_still_scene_cmd(src, scene_sec, still))
            src = still
        dest = str(workdir / f"norm_{idx}.mp4")
        _run_ffmpeg(asm.build_norm_cmd(src, dest, muted=True))
        norm_paths.append(dest)
        durations.append(scene_sec)

    # Аутро — последней немой сценой в concat (как в assembly_nodes), не
    # пост-проходом: иначе хронометраж музыки его не учтёт.
    if cfg.OUTRO_ENABLED and cfg.OUTRO_EMBLEM_PATH.exists():
        raw = str(workdir / "outro_raw.mp4")
        _run_ffmpeg(asm.build_outro_cmd(str(cfg.OUTRO_EMBLEM_PATH),
                                        cfg.OUTRO_DURATION_SEC, "9:16", raw))
        outro = str(workdir / "outro_norm.mp4")
        _run_ffmpeg(asm.build_norm_cmd(raw, outro, muted=True))
        norm_paths.append(outro)
        durations.append(cfg.OUTRO_DURATION_SEC)

    concat = str(workdir / "concat.mp4")
    _run_ffmpeg(asm.build_concat_cmd(norm_paths, durations, concat))
    total = round(sum(durations) - (len(durations) - 1) * asm.XF, 3)
    current = concat

    if music_path:
        with_music = str(workdir / "music.mp4")
        _run_ffmpeg(asm.build_music_overlay_cmd(current, music_path, total,
                                                with_music))
        current = with_music

    ass_path = workdir / "subs.ass"
    ass_path.write_text(asm.build_ass(_subtitle_scenes(script)),
                        encoding="utf-8")
    final = str(cfg.MEDIA_DIR / "clip" / f"{job_id}.mp4")
    _run_ffmpeg(asm.build_subtitles_cmd(current, str(ass_path), final))
    return final


async def deliver_clip(job_id: str, *, contact: str, kind: str) -> None:
    """Отправляет подписанную ссылку на клип в Telegram или почтой.

    Args:
        job_id: идентификатор ClipJob (он же идентификатор клипа).
        contact: адрес доставки.
        kind: "telegram" или "email".
    """
    link = f"{settings.api_base_url}{clip_signing.sign_clip_url(job_id)}"
    text = f"Клип готов! Скачать (ссылка живёт 3 дня): {link}"
    try:
        if kind == "email":
            await get_email_channel().send(
                ChannelRecipient(email=contact), "Ваш клип готов", text)
        else:
            await send_telegram(text)
    except Exception as exc:
        # Клип уже собран и лежит на диске — провал доставки не должен
        # ронять задачу: ссылку пользователь заберёт из Studio.
        logger.warning("не удалось доставить ссылку на клип {}: {}",
                       job_id, exc)
