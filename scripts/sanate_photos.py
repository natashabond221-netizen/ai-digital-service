"""Ежедневная уборка фотографий и голосов: исполнение обещания политики.

С 02.10.2026 заодно убираются голосовые записи гостей и папки прогонов
клипа (копии фото, кэш сцен) — тот же срок 14 дней. Готовые клипы .mp4
не трогаются.

Политика на проде обещает удалить фотографии через 14 дней. Уборка на
старте FastAPI этого не гарантирует: контейнер работает месяцами, и
между перезапусками фото переживают срок. Поэтому — ещё и по расписанию,
раз в сутки (`deploy/cron.d/ai-sdr-photos`).

Запуск:

    python3 -m scripts.sanate_photos          # убрать по сроку политики
    python3 -m scripts.sanate_photos --dry-run  # только показать, сколько

⚠ Срок (14 дней) — не настройка, а публичное обещание. Он же подан в
уведомлении в Роскомнадзор. Менять его здесь нельзя: сначала меняется
политика, потом код.
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from backend.agents.content.factory.clip_job import (
    CLIP_UPLOAD_DIR, PHOTO_RETENTION_DAYS, SONG_PHOTO_DIR, SONG_VOICE_DIR,
    sanate_clip_run_dirs, sanate_song_photos, sanate_song_voices,
    sanate_uploaded_photos)


def _сосчитать(root: Path, дней: int) -> int:
    """Считает файлы старше срока, ничего не трогая.

    Args:
        root: папка с фотографиями.
        дней: срок хранения в сутках.

    Returns:
        Сколько файлов подлежит удалению.
    """
    if not root.is_dir():
        return 0
    порог = time.time() - дней * 86400
    return sum(1 for f in root.iterdir()
               if f.is_file() and f.stat().st_mtime < порог)


def main() -> int:
    """Убирает фотографии старше срока из обеих папок.

    Returns:
        Код возврата процесса: всегда 0 — уборка не должна ронять cron.
    """
    p = argparse.ArgumentParser(
        description="Удалить фотографии старше срока из политики")
    p.add_argument("--dry-run", action="store_true",
                   help="показать, сколько будет удалено, ничего не трогая")
    args = p.parse_args()

    print(f"Срок хранения по политике: {PHOTO_RETENTION_DAYS} дней")

    if args.dry_run:
        песни = _сосчитать(SONG_PHOTO_DIR, PHOTO_RETENTION_DAYS)
        клипы = _сосчитать(CLIP_UPLOAD_DIR, PHOTO_RETENTION_DAYS)
        голоса = _сосчитать(SONG_VOICE_DIR, PHOTO_RETENTION_DAYS)
        print(f"[проба] к удалению: фото песни {песни}, фото клипа {клипы}, "
              f"голоса гостей {голоса}")
        return 0

    песни = sanate_song_photos()
    клипы = sanate_uploaded_photos()
    голоса = sanate_song_voices()
    прогоны = sanate_clip_run_dirs()
    print(f"Удалено: фото песни {песни}, фото клипа {клипы}, "
          f"голоса гостей {голоса}, папки прогонов клипа {прогоны}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
