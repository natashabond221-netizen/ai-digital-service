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
