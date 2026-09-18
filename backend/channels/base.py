"""
Базовый интерфейс канала outreach.

Любой канал (TenChat, Email, WhatsApp) реализует `OutreachChannel`. Контракт
намеренно минимальный — Outreach-узел общается с каналом ТОЛЬКО через эти
типы, чтобы каналы можно было подменять без правок воронки.

Возврат `SendResult` (а не raise при ошибке) — потому что Outreach-узлу нужно
различать сценарии «отправилось», «попробуем ещё раз», «навсегда не доставится»
и логировать их в `enrichment.outreach_log`. Бросать исключение допустимо
только при программной ошибке (неправильный конфиг и т.п.).
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol


class SendStatus(str, Enum):
    """Исход одной попытки отправки.

    - SENT — успех, лиду переходим в stage=SENT.
    - RETRY — временная ошибка (rate limit, сеть, 5xx). Outreach-узел
      ставит retry_after с экспоненциальным бэкоффом.
    - PERMANENT_FAILURE — каналу пытаться нет смысла (получатель невалиден,
      аккаунт заблокирован, явный 4xx по этому конкретному адресату).
      Лид остаётся в PITCHED, выставляется флаг outreach_failed_permanently.
    """
    SENT = "sent"
    RETRY = "retry"
    PERMANENT_FAILURE = "permanent_failure"


@dataclass(frozen=True)
class ChannelRecipient:
    """Кому слать. Канал сам решит, какие поля ему нужны.

    Например, TenChat использует `tenchat_handle` или `name + inn` для поиска
    карточки компании. Email — `email`. Мы не знаем заранее, поэтому передаём
    весь набор и канал берёт нужное.
    """
    # ИНН и название — из B2B-ветки, где получатель это компания. У
    # клиента Studio (частное лицо) их нет, поэтому оба поля со
    # значением по умолчанию: без этого `ChannelRecipient(email=...)`
    # падал TypeError — на нём же падала доставка готового клипа почтой.
    inn: str = ""
    name: str = ""
    email: str | None = None
    phone: str | None = None
    tenchat_handle: str | None = None  # @username или URL карточки
    fio_director: str | None = None


@dataclass(frozen=True)
class SendResult:
    """Результат одной попытки отправки.

    `provider_message_id` — id сообщения у провайдера, используется для
    последующего матчинга ответов (Replies-агент).
    """
    status: SendStatus
    provider_message_id: str | None = None
    error: str | None = None  # текст ошибки, кладётся в outreach_log


class OutreachChannel(Protocol):
    """Контракт всех каналов. Имя `name` — ключ в реестре каналов."""

    name: str

    async def send(
        self,
        recipient: ChannelRecipient,
        subject: str,
        body: str,
    ) -> SendResult:
        """Отправить одно сообщение.

        Не должен бросать исключения для бизнес-ошибок — только возвращать
        SendResult. Программные ошибки (например, не задан токен в .env) —
        исключение допустимо, Outreach-узел поймает и пометит RETRY.
        """
        ...
