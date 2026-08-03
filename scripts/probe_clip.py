"""Отладочный прогон клипа на РЕАЛЬНОМ API: 2 сцены вместо всех.

Тратит ~100 кредитов вместо ~410 (сцена по новой схеме — 6.5 за кадр
seedream плюс 45 за 15 секунд Grok). Запускать только по готовности,
с подтверждения владельца ключа.

Использование:
    .venv/bin/python scripts/probe_clip.py <draft_id> <фото_героя> [фото_гостя ...]
"""
from __future__ import annotations

import asyncio
import os
import sys

from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv()

from backend.agents.content.factory.clip_job import (  # noqa: E402
    create_clip_job, run_clip_job)


async def main() -> None:
    """Гоняет конвейер на двух сценах и печатает итог."""
    draft_id = sys.argv[1]
    # Первое фото — герой, остальные гости: тот же порядок ролей, что шлёт
    # форма. Оригиналы не пострадают — в задачу лягут копии.
    photos = [(sys.argv[2], "hero", 0)]
    photos += [(p, "guest", i) for i, p in enumerate(sys.argv[3:])]
    job_id = create_clip_job(draft_id, contact="@probe",
                             contact_kind="telegram", photos=photos)
    print(f"job: {job_id}")
    await run_clip_job(job_id, draft_id, debug_scenes=2)
    print("готово — проверь clip_path в БД и сам файл")


if __name__ == "__main__":
    asyncio.run(main())
