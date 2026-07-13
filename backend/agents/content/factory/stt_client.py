"""Гибридный STT для аудио-QA: faster-whisper (оффлайн) → OpenRouter фолбэк.

Основной канал — локальный faster-whisper (без сети, без ТСПУ-риска). При
недоступности whisper-компонента (пакет/модель/инференс) — фолбэк на OpenRouter
gemini-2.5-flash через chat/completions (input_audio). Оба упали → None.
Любой сбой graceful: судья трактует None как ok (ролик не блокируется).
"""
from __future__ import annotations

import base64
from pathlib import Path

import httpx
from loguru import logger

from backend.agents.content.factory import media_config as cfg
from backend.core.settings import settings

_model = None  # ленивый singleton faster-whisper на процесс


def _whisper_transcribe(audio_path: str) -> str:
    """Распознаёт речь локальным faster-whisper. Бросает при недоступности.

    Args:
        audio_path: путь к mp3.

    Returns:
        Распознанный текст.

    Raises:
        ImportError: faster-whisper не установлен.
        Exception: модель не загрузилась / сбой инференса.
    """
    global _model
    if _model is None:
        from faster_whisper import WhisperModel  # ленивый импорт (может отсутствовать)
        _model = WhisperModel(cfg.WHISPER_MODEL, device=cfg.WHISPER_DEVICE,
                              compute_type=cfg.WHISPER_COMPUTE)
    segments, _info = _model.transcribe(audio_path, language=cfg.WHISPER_LANGUAGE)
    return "".join(s.text for s in segments).strip()


def _openrouter_transcribe(audio_path: str) -> str:
    """Распознаёт речь через OpenRouter chat/completions (input_audio). Бросает при сбое.

    Args:
        audio_path: путь к mp3.

    Returns:
        Распознанный текст.

    Raises:
        RuntimeError: нет ключа OpenRouter.
        httpx.HTTPError: сетевой сбой / не-200 (в т.ч. 403 ТСПУ-волной).
    """
    if not settings.openrouter_api_key:
        raise RuntimeError("OPENROUTER_API_KEY не задан")
    audio_b64 = base64.b64encode(Path(audio_path).read_bytes()).decode()
    body = {
        "model": cfg.AUDIO_QA_STT_FALLBACK_MODEL,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": "Транскрибируй аудио дословно, только текст без пояснений."},
            {"type": "input_audio", "input_audio": {"data": audio_b64, "format": "mp3"}},
        ]}],
        "max_tokens": 300,
    }
    headers = {"Authorization": f"Bearer {settings.openrouter_api_key}",
               "Content-Type": "application/json"}
    with httpx.Client(timeout=90.0) as c:
        r = c.post(f"{settings.openrouter_base_url}/chat/completions",
                   headers=headers, json=body)
        r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"].strip()


def transcribe(
    audio_path: str, *,
    whisper=_whisper_transcribe, fallback=_openrouter_transcribe,
) -> str | None:
    """Гибридное распознавание: whisper → OpenRouter-фолбэк → None. Graceful.

    При cfg.WHISPER_ENABLED=False whisper НЕ вызывается вовсе (иначе он потянет
    модель с недоступного HF и повиснет по таймауту на РФ-VPS) — сразу фолбэк.

    Args:
        audio_path: путь к mp3.
        whisper: основной STT-канал (инъекция для тестов).
        fallback: резервный STT-канал (инъекция для тестов).

    Returns:
        Распознанный текст, либо None если оба канала недоступны.
    """
    if cfg.WHISPER_ENABLED:
        try:
            return whisper(audio_path)
        except Exception as e:  # noqa: BLE001 — whisper недоступен → фолбэк
            logger.warning("stt whisper недоступен ({}), пробую OpenRouter-фолбэк", e)
    try:
        return fallback(audio_path)
    except Exception as e:  # noqa: BLE001 — оба канала мертвы → graceful None
        logger.warning("stt OpenRouter-фолбэк упал ({}), сцена пройдёт как ok", e)
        return None
