"""
Manual channel — заглушка для разработки и e2e-прогона до подключения TenChat.

Что делает: ничего не отправляет. Возвращает SendResult(SENT) и логирует, что
сообщение было «отправлено вручную». Используется как:

1. Default-канал в settings.outreach_channel, пока POC TenChat не закрыт.
   Outreach-узел всё равно обновляет stage=SENT и кладёт outreach_log —
   воронка движется, но реальной отправки нет.
2. Способ зафиксировать факт ручной отправки: пользователь сам отправил
   сообщение через интерфейс TenChat, а в Inbox жмёт «Отправлено» — мы
   фиксируем через manual-канал.

Никакой реальной интеграции тут НЕ должно быть. Если появится «email через
SMTP» — это отдельный модуль `email.py`, не правка manual.
"""
from __future__ import annotations

import uuid

from loguru import logger

from backend.channels.base import (
    ChannelRecipient,
    OutreachChannel,
    SendResult,
    SendStatus,
)


class ManualChannel:
    """Фиктивный канал — всегда успех, без реальной сети."""

    name = "manual"

    async def send(
        self,
        recipient: ChannelRecipient,
        subject: str,
        body: str,
    ) -> SendResult:
        # provider_message_id делаем uuid — чтобы в outreach_log это было
        # отличимо от реальных ID (у TenChat/Email будут другие форматы).
        message_id = f"manual-{uuid.uuid4().hex[:12]}"
        logger.info(
            "ManualChannel: лид {} ({}) — sent (нет реальной отправки), id={}",
            recipient.inn, recipient.name, message_id,
        )
        return SendResult(
            status=SendStatus.SENT,
            provider_message_id=message_id,
            error=None,
        )


# Удобный синглтон, чтобы не плодить инстансы. Канал stateless, потокобезопасен.
_manual_singleton: OutreachChannel = ManualChannel()


def get_manual_channel() -> OutreachChannel:
    return _manual_singleton
