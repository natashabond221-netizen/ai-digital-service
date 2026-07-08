"""Персистентность content_scripts: 3 варианта под общим variant_group.

status: draft → chosen/discarded → lyrics_ready → in_production → produced.
После commit объект detached — логируем локальные значения (урок B2b).
"""
from __future__ import annotations

import uuid

from loguru import logger
from sqlalchemy import select

from backend.agents.content.factory.script_schemas import Script
from backend.db.models import ContentScript
from backend.db.session import get_session


def save_scripts(
    *, session_factory=get_session, mode: str, topic: str, scripts: list[Script],
) -> tuple[str, list[str]]:
    """Пишет варианты (status=draft) под общим variant_group.

    Args:
        session_factory: фабрика сессии.
        mode: режим.
        topic: тема.
        scripts: список Script (обычно 3).

    Returns:
        (variant_group как str, список script_id как str).
    """
    vg = uuid.uuid4()
    ids: list[str] = []
    with session_factory() as s:
        for sc in scripts:
            row = ContentScript(
                mode=mode, topic=topic, script=sc.model_dump(),
                variant_group=vg, status="draft")
            row.id = uuid.uuid4()
            s.add(row)
            ids.append(str(row.id))
        s.commit()
    logger.info("scripts saved: group={} n={}", vg, len(ids))
    return str(vg), ids


def effective_script(row) -> Script:
    """Возвращает актуальный Script: отредактированный (если есть) или исходный.

    Args:
        row: строка ContentScript.

    Returns:
        Script из script_edited, иначе из script.
    """
    data = row.script_edited if row.script_edited else row.script
    return Script.model_validate(data)


def choose_script(*, session_factory=get_session, variant_group: str, script_id: str) -> None:
    """Помечает выбранный вариант chosen, остальные в группе — discarded.

    Args:
        session_factory: фабрика сессии.
        variant_group: UUID группы вариантов.
        script_id: UUID выбранного варианта.
    """
    with session_factory() as s:
        rows = s.execute(
            select(ContentScript).where(
                ContentScript.variant_group == uuid.UUID(variant_group))
        ).scalars().all()
        for r in rows:
            r.status = "chosen" if str(r.id) == script_id else "discarded"
        s.commit()
    logger.info("script chosen: {} in group {}", script_id, variant_group)


def patch_script(*, session_factory=get_session, script_id: str, edits: dict) -> None:
    """Записывает ручные правки человека в script_edited (мержит поверх текущего).

    Args:
        session_factory: фабрика сессии.
        script_id: UUID варианта.
        edits: словарь изменённых полей Script (beats/logline/message/...).
    """
    with session_factory() as s:
        row = s.get(ContentScript, uuid.UUID(script_id))
        if row is None:
            return
        base = dict(row.script_edited or row.script)
        base.update(edits)
        row.script_edited = base
        s.commit()
    logger.info("script patched: {}", script_id)


def set_lyrics_final(*, session_factory=get_session, script_id: str, lyrics: str) -> None:
    """Фиксирует финальную лирику music_clip, статус → lyrics_ready.

    Args:
        session_factory: фабрика сессии.
        script_id: UUID варианта.
        lyrics: финальный текст песни (после ручной правки).
    """
    with session_factory() as s:
        row = s.get(ContentScript, uuid.UUID(script_id))
        if row is None:
            return
        row.lyrics_final = lyrics
        row.status = "lyrics_ready"
        s.commit()
    logger.info("lyrics_final set: {}", script_id)
