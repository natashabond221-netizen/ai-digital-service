"""Голосовая метка «Studio Digital» поверх бесплатной песни.

Решение Михаила 06.10.2026: бесплатную песню слушают ЦЕЛИКОМ, но поверх
несколько раз звучит метка, а чистый файл открывается после оплаты.
Копия с меткой делается при первом прослушивании и кладётся рядом в
кэш: оригинал не трогается — после оплаты отдаётся именно он.

Под меткой музыка приглушается (sidechaincompress), иначе на громком
припеве её не слышно и метка перестаёт работать.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from loguru import logger

from . import media_config as cfg

# Записана один раз голосом Михаила (клон ElevenLabs) и едет в образе
# вместе с кодом: папка media на сервере — подключённый том, и ручной шаг
# «положить файл» при выкате забылся бы.
TAG_PATH = Path(__file__).resolve().parents[3] / "assets" / "watermark_studio_digital.mp3"
# Копии с меткой — отдельно от чистых песен: чистые закрыты от раздачи.
WM_DIR = cfg.MEDIA_DIR / "song_wm"
# Первая метка — на вступлении, дальше каждые 25 с: на любом отрывке,
# который захочется вырезать, метка обязательно попадётся.
FIRST_TAG_SEC = 8.0
TAG_EVERY_SEC = 25.0


def tag_times(duration: float) -> list[float]:
    """Секунды, на которых звучит метка.

    Args:
        duration: длина песни, секунды.

    Returns:
        Моменты начала метки, не позже чем за 3 с до конца трека.
    """
    out, t = [], FIRST_TAG_SEC
    while t <= duration - 3.0:
        out.append(t)
        t += TAG_EVERY_SEC
    return out


def probe_sec(path: str) -> float:
    """Длина аудио в секундах через ffprobe; 0.0 — не прочиталась."""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", path], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def build_watermark_cmd(src: str, tag: str, dest: str,
                        times: list[float]) -> list[str]:
    """Команда ffmpeg: метки по `times`, музыка под ними приглушается.

    Args:
        src: чистая песня.
        tag: запись метки.
        dest: куда писать копию с меткой (mp3).
        times: секунды начала меток.

    Returns:
        Аргументы ffmpeg.
    """
    n = len(times)
    split = "".join(f"[t{i}]" for i in range(n))
    delays = "".join(
        f"[t{i}]adelay={int(t * 1000)}|{int(t * 1000)}[d{i}];"
        for i, t in enumerate(times))
    tags = "".join(f"[d{i}]" for i in range(n))
    graph = (
        f"[1:a]aformat=channel_layouts=stereo,volume=1.6,asplit={n}{split};"
        f"{delays}"
        # apad: без хвоста тишины приглушение кончилось бы вместе с
        # последней меткой и обрезало песню (проверено тестом: 40 → 34.5 с).
        f"{tags}amix=inputs={n}:duration=longest:normalize=0,apad,"
        f"asplit=2[sc][vo];"
        f"[0:a][sc]sidechaincompress=threshold=0.03:ratio=6:attack=20:"
        f"release=400[duck];"
        f"[duck][vo]amix=inputs=2:duration=first:normalize=0[out]")
    return ["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-i", tag,
            "-filter_complex", graph, "-map", "[out]",
            "-c:a", "libmp3lame", "-b:a", "192k", dest]


def ensure_watermarked(track: str) -> str:
    """Возвращает копию песни с меткой, создавая её при первом обращении.

    Args:
        track: путь к чистой песне.

    Returns:
        Путь к копии с меткой.

    Raises:
        RuntimeError: ffmpeg не справился. Чистый файл вместо копии НЕ
            отдаётся — вызывающий отвечает ошибкой, иначе бесплатная
            песня утекла бы без метки.
    """
    dest = WM_DIR / f"{Path(track).stem}.mp3"
    if dest.exists():
        return str(dest)
    WM_DIR.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part.mp3")
    times = tag_times(probe_sec(track)) or [FIRST_TAG_SEC]
    r = subprocess.run(build_watermark_cmd(track, str(TAG_PATH), str(tmp),
                                           times),
                       capture_output=True, text=True)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        logger.error("метка: ffmpeg упал на {}: {}", track, r.stderr[-500:])
        raise RuntimeError("не удалось наложить метку")
    # Через временный файл: параллельный запрос не должен получить
    # недописанную копию.
    tmp.replace(dest)
    logger.info("метка: копия {} готова ({} меток)", dest.name, len(times))
    return str(dest)
