"""Фоновые циклы бэкенда — в одном процессе из четырёх uvicorn (Dockerfile: --workers 4)."""
from __future__ import annotations

import asyncio

from backend.core.single_process import acquire_single_lock


def test_замок_берёт_только_один_процесс(tmp_path):
    lock = tmp_path / "x.lock"
    first = acquire_single_lock(lock)
    assert first is not None and acquire_single_lock(lock) is None
    first.close()
    assert acquire_single_lock(lock) is not None


def test_опрос_telegram_запускается_в_одном_процессе(tmp_path, monkeypatch):
    """Четыре процесса с одним ботом: getUpdates конфликтуют (409), нажатия теряют время."""
    import backend.main as main
    from backend.core import single_process
    from backend.core.settings import settings

    started = []

    async def fake_poll():
        started.append(1)
    monkeypatch.setattr(settings, "telegram_polling_enabled", True)
    monkeypatch.setattr(single_process, "LOCK_DIR", tmp_path)
    monkeypatch.setattr("backend.api.telegram.poll_updates", fake_poll)

    async def run_startups():
        for _ in range(4):  # четыре процесса
            main.app.state.tg_poll_task = None
            main.app.state.tg_poll_lock = None
            await main._start_telegram_polling()
            if main.app.state.tg_poll_task:
                await main.app.state.tg_poll_task
            if _ == 0:
                kept = main.app.state.tg_poll_lock   # первый процесс держит замок
        return kept
    kept = asyncio.run(run_startups())
    assert started == [1]
    kept.close()
