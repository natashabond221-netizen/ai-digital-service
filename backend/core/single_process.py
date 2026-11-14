"""Фоновый цикл — в одном процессе из нескольких uvicorn.

Бэкенд работает в 4 процесса (Dockerfile: --workers 4), и каждый выполняет startup-события.
Без замка опрос Telegram шёл бы вчетвером (getUpdates конфликтуют — 409, нажатия кнопок
доходят с задержкой), а утренний отчёт приходил бы четыре раза. Процессы одного контейнера
делят /tmp, поэтому замок — flock на файл: держит тот, кто взял первым, пока жив.
"""
from __future__ import annotations

import fcntl
from pathlib import Path
from typing import IO

LOCK_DIR = Path("/tmp")


def acquire_single_lock(path: Path) -> IO | None:
    """Берёт замок на файл без ожидания.

    Замок держится, пока открыт файл (до конца процесса); умер процесс — замок свободен.

    Args:
        path: Файл замка.

    Returns:
        Открытый файл замка или None, если его уже держит другой процесс.
    """
    f = open(path, "a")  # noqa: SIM115 — держим открытым всю жизнь процесса
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def lock_for(name: str) -> IO | None:
    """Замок фонового цикла `name` в общей папке процессов контейнера."""
    return acquire_single_lock(LOCK_DIR / f"aisdr-{name}.lock")
