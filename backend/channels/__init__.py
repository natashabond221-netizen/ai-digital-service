"""
Channel-адаптеры для outreach.

Принцип: каждый канал реализует общий интерфейс `OutreachChannel`. Outreach-узел
(`backend/agents/outreach/runner.py`) выбирает канал по имени и зовёт `send`.

В Sprint 3 есть `manual` (фиктивный канал для разработки и e2e без реальной
отправки). Канал TenChat подключается отдельной веткой после POC и реализуется
как ещё один файл в этом пакете — Outreach-узел не меняется.
"""
from __future__ import annotations

from backend.channels.base import (
    ChannelRecipient,
    OutreachChannel,
    SendResult,
    SendStatus,
)
from backend.channels.email_unisender import EmailUnisenderChannel
from backend.channels.manual import ManualChannel
from backend.channels.registry import get_channel, register_channel

__all__ = [
    "ChannelRecipient",
    "OutreachChannel",
    "SendResult",
    "SendStatus",
    "EmailUnisenderChannel",
    "ManualChannel",
    "get_channel",
    "register_channel",
]
