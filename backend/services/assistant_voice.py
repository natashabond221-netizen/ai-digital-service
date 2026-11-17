"""Ответы ассистента голосом (этап 4, блок Б): ElevenLabs → OGG/Opus → Telegram sendVoice.

Опция, по умолчанию текст; включает Михаил командой боту («отвечай голосом / текстом»).
Озвучивается только суть — первые 1–2 предложения, до 300 знаков; полный текст всегда
приходит сообщением. Потолок — ASSISTANT_VOICE_DAILY_CHARS знаков в сутки МСК (решение
17.11: 1000; котёл кредитов ElevenLabs общий с рилсами). Любой сбой — молча остаётся текст.

Озвучка — транспорт бота (как Whisper на входе), а не инструмент агента: шаг пишется в
assistant_steps (node=voice, знаки, оценка цены). План: docs/superpowers/plans/2026-11-17-assistant-stage4.md.
"""
from __future__ import annotations

import asyncio
import re
import subprocess
import tempfile
import time
import uuid
from datetime import datetime, time as dtime, timezone
from pathlib import Path
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session

import backend.db.session as session_module
from backend.core.settings import settings
from backend.db.models import AssistantSetting, AssistantStep
from backend.services.prospect_tracking import MSK

KEY = "voice_replies"
MAX_SPEECH = 300
# Оценка: тариф Creator $22 за 100 000 кредитов, до 1 кредита на знак (multilingual_v2).
# Кредиты оплачены подпиской — это доля котла, а не отдельный счёт.
USD_PER_CHAR = 22 / 100_000
LIMIT_NOTE = "Лимит голоса на сегодня исчерпан — дальше отвечаю текстом до полуночи МСК."


def voice_on(db: Session) -> bool:
    """Включены ли ответы голосом (по умолчанию нет)."""
    row = db.get(AssistantSetting, KEY)
    return bool(row and (row.value or {}).get("on"))


def set_voice(db: Session, on: bool) -> None:
    """Включает или выключает ответы голосом."""
    row = db.get(AssistantSetting, KEY)
    if row is None:
        db.add(AssistantSetting(key=KEY, value={"on": on}))
    else:
        row.value = {"on": on}
    db.commit()


def speech_text(reply: str) -> str:
    """Суть ответа для озвучки: без строки «Понял: …», ссылок и значков, 1–2 предложения ≤300 знаков."""
    lines = [ln for ln in reply.splitlines() if ln.strip()]
    if len(lines) > 1 and lines[0].startswith("Понял"):
        lines = lines[1:]
    text = re.sub(r"https?://\S+", "", " ".join(lines))
    text = re.sub(r"[^\w\s.,:;!?()«»\"'%+\-–—₽$/]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    out = ""
    for sent in re.split(r"(?<=[.!?])\s+", text)[:2]:
        if len(out) + len(sent) + 1 > MAX_SPEECH:
            break
        out = f"{out} {sent}".strip()
    if not out and text:   # первое предложение длиннее 300 — режем по слову
        out = text[:MAX_SPEECH].rsplit(" ", 1)[0] + "…"
    return out


def chars_today(db: Session, now: datetime) -> tuple[int, bool]:
    """Сколько знаков озвучено с полуночи МСК и было ли уже предупреждение о лимите."""
    start = datetime.combine(now.astimezone(MSK).date(), dtime(0), tzinfo=MSK)
    chars, warned = 0, False
    for out, at in db.execute(select(AssistantStep.output, AssistantStep.at).where(AssistantStep.node == "voice")):
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        if at >= start:
            chars += int((out or {}).get("chars", 0))
            warned = warned or bool((out or {}).get("limit"))
    return chars, warned


def _log(task_id: str, **kw: Any) -> None:
    with session_module.SessionLocal() as db:
        n = len(db.scalars(select(AssistantStep.n).where(AssistantStep.task_id == uuid.UUID(task_id))).all()) + 1
        db.add(AssistantStep(task_id=uuid.UUID(task_id), n=n, node="voice", **kw))
        db.commit()


def _synthesize_ogg(text: str) -> bytes:
    """Текст → mp3 (ElevenLabs) → OGG/Opus (ffmpeg): sendVoice принимает только OGG/Opus."""
    from backend.services.elevenlabs_client import ElevenLabsClient
    kw = {"voice_id": settings.assistant_voice_id} if settings.assistant_voice_id else {}
    client = ElevenLabsClient.from_env(**kw)
    with tempfile.TemporaryDirectory() as tmp:
        mp3, ogg = Path(tmp) / "a.mp3", Path(tmp) / "a.ogg"
        client.synthesize(text, str(mp3))
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3), "-c:a", "libopus", "-b:a", "32k",
                        str(ogg)], check=True, timeout=60)
        return ogg.read_bytes()


async def _send_voice(chat: str, ogg: bytes) -> None:
    from backend.services.notify import studio_bot_token, telegram_client
    url = f"{settings.telegram_base_url.rstrip('/')}/bot{studio_bot_token()}/sendVoice"
    async with telegram_client(60.0) as client:
        r = await client.post(url, data={"chat_id": chat}, files={"voice": ("answer.ogg", ogg, "audio/ogg")})
        r.raise_for_status()


async def maybe_send_voice(chat: str, task_id: str, reply: str) -> None:
    """Если голос включён и лимит не исчерпан — озвучивает суть ответа и шлёт голосовым.

    Args:
        chat: Чат Михаила.
        task_id: Задача ассистента — к ней пишется шаг voice.
        reply: Полный текст ответа (он уже ушёл сообщением).
    """
    from backend.services.notify import send_telegram_message
    with session_module.SessionLocal() as db:
        if not voice_on(db):
            return
        used, warned = chars_today(db, datetime.now(timezone.utc))
    text = speech_text(reply)
    if not text:
        return
    if used + len(text) > settings.assistant_voice_daily_chars:
        if not warned:
            _log(task_id, output={"chars": 0, "limit": True, "used": used})
            await send_telegram_message(chat, LIMIT_NOTE)
        return
    started = time.monotonic()
    try:
        ogg = await asyncio.to_thread(_synthesize_ogg, text)
        await _send_voice(chat, ogg)
    except Exception as exc:  # noqa: BLE001 — текст уже у Михаила, голос — необязательная добавка
        logger.warning("ассистент: голос не ушёл: {}", exc)
        _log(task_id, input={"text": text}, error=str(exc)[:500], output={"chars": 0},
             ms=int((time.monotonic() - started) * 1000))
        return
    _log(task_id, input={"text": text}, output={"chars": len(text)}, cost_usd=round(len(text) * USD_PER_CHAR, 5),
         ms=int((time.monotonic() - started) * 1000))
