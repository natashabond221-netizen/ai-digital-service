"""ffmpeg-хелперы B2a: извлечение last-frame для continuity (ViMax).

Все вызовы через subprocess с try-except: система не падает при сбое ffmpeg.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from loguru import logger


def extract_last_frame(video_path: str, dest: str) -> str | None:
    """Извлекает последний кадр видео в PNG (для continuity-стыковки).

    Args:
        video_path: путь к mp4 предыдущей сцены.
        dest: путь для сохранения PNG.

    Returns:
        Путь к кадру или None при сбое (graceful).
    """
    if not Path(video_path).exists():
        logger.warning("extract_last_frame: нет входа {}", video_path)
        return None
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    try:
        # -sseof -0.1: за 0.1с до конца; -update 1: перезаписать один кадр
        subprocess.run(
            ["ffmpeg", "-y", "-sseof", "-0.1", "-i", video_path,
             "-update", "1", "-q:v", "2", dest],
            check=True, capture_output=True, timeout=30)
        return dest if Path(dest).exists() else None
    except (subprocess.SubprocessError, OSError) as e:
        logger.warning("extract_last_frame failed: {}", e)
        return None
