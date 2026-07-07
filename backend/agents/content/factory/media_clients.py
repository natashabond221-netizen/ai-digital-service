"""Клиенты медиа-API B2a, чей контракт НЕ ложится на общий KieClient.

- upload_file: файловый хост kieai.redpandaai.co (публичный URL для Kling/Nano Pro).
- generate_music_suno: Suno на /api/v1/generate (иной эндпоинт, sunoData[].audioUrl).
Оба берут ключ из KIE_API_KEY. Контракты доказаны R&D 2026-07-02.
"""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import httpx
from loguru import logger

UPLOAD_URL = "https://kieai.redpandaai.co/api/file-stream-upload"
SUNO_GENERATE_URL = "https://api.kie.ai/api/v1/generate"
SUNO_RECORD_URL = "https://api.kie.ai/api/v1/generate/record-info"

# подменяется в тестах на httpx.MockTransport; None → реальная сеть
_transport_for_test: httpx.MockTransport | None = None


class MediaClientError(Exception):
    """Сбой upload или Suno-генерации."""


def _client(timeout: float = 120.0) -> httpx.AsyncClient:
    key = os.environ.get("KIE_API_KEY", "")
    kwargs = {"timeout": timeout, "headers": {"Authorization": f"Bearer {key}"}}
    if _transport_for_test is not None:
        kwargs["transport"] = _transport_for_test
    return httpx.AsyncClient(**kwargs)


async def upload_file(path: str, *, base: str = UPLOAD_URL) -> str:
    """Грузит локальный файл, возвращает публичный downloadUrl.

    Args:
        path: путь к локальному файлу (png/mp3).
        base: URL файлового хоста (по умолчанию redpandaai).

    Returns:
        Публичный URL загруженного файла.

    Raises:
        MediaClientError: файл не найден, сетевой сбой, нет downloadUrl.
    """
    p = Path(path)
    if not p.exists():
        raise MediaClientError(f"upload: файла нет {path}")
    try:
        async with _client() as c:
            with p.open("rb") as fh:
                r = await c.post(base, files={"file": (p.name, fh)})
            r.raise_for_status()
            url = ((r.json() or {}).get("data") or {}).get("downloadUrl")
    except httpx.HTTPError as e:
        raise MediaClientError(f"upload failed: {e}") from e
    if not url:
        raise MediaClientError(f"upload: нет downloadUrl в ответе {r.text[:200]}")
    logger.info("uploaded {} → {}", p.name, url)
    return url


async def generate_music_suno(
    prompt: str, *, callback_url: str, model: str,
    max_wait: int, poll_interval: int,
) -> str:
    """Генерит фон-музыку через Suno (/api/v1/generate) + polling record-info.

    Args:
        prompt: текстовый промпт музыки.
        callback_url: обязательная заглушка callBackUrl (без неё 422).
        model: версия Suno (например "V4").
        max_wait: максимум секунд ожидания.
        poll_interval: пауза между опросами.

    Returns:
        URL готового аудио (sunoData[0].audioUrl).

    Raises:
        MediaClientError: задача упала, таймаут, сетевой сбой, кривой ответ.
    """
    body = {"prompt": prompt, "customMode": False, "instrumental": True,
            "model": model, "callBackUrl": callback_url}
    try:
        async with _client() as c:
            r = await c.post(SUNO_GENERATE_URL, json=body)
            r.raise_for_status()
            task_id = ((r.json() or {}).get("data") or {}).get("taskId")
            if not task_id:
                raise MediaClientError(f"suno no taskId: {r.text[:200]}")
            start = time.monotonic()
            while True:
                if time.monotonic() - start > max_wait:
                    raise MediaClientError(f"suno {task_id} timeout {max_wait}s")
                rr = await c.get(SUNO_RECORD_URL, params={"taskId": task_id})
                rr.raise_for_status()
                data = (rr.json() or {}).get("data") or {}
                status = data.get("status")
                if status in ("SUCCESS", "FIRST_SUCCESS"):
                    items = ((data.get("response") or {}).get("sunoData") or [])
                    if items and items[0].get("audioUrl"):
                        return items[0]["audioUrl"]
                    raise MediaClientError("suno success but no audioUrl")
                if status in ("FAILED", "CREATE_TASK_FAILED", "SENSITIVE_WORD_ERROR"):
                    raise MediaClientError(f"suno failed: {status}")
                await asyncio.sleep(poll_interval)
    except httpx.HTTPError as e:
        raise MediaClientError(f"suno http error: {e}") from e
