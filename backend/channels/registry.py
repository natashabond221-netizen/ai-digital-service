"""
Реестр каналов — точка единого выбора.

Outreach-узел зовёт `get_channel("tenchat")` и получает реализацию.
Когда добавится TenChat, регистрация делается в его модуле через
`register_channel(...)` без правок в Outreach-узле.
"""
from __future__ import annotations

from backend.channels.base import OutreachChannel
from backend.channels.email_unisender import get_email_channel
from backend.channels.manual import get_manual_channel

_REGISTRY: dict[str, OutreachChannel] = {
    "manual": get_manual_channel(),
    "email": get_email_channel(),
}


def register_channel(channel: OutreachChannel) -> None:
    """Регистрирует реализацию по `channel.name`. Дубль — overwrite (полезно
    для тестов: `register_channel(FakeChannel())`)."""
    _REGISTRY[channel.name] = channel


def get_channel(name: str) -> OutreachChannel:
    """Достать канал по имени. Падаем громко, если канал не зарегистрирован —
    это ошибка конфига, тихо подменять её на что-то другое опасно."""
    try:
        return _REGISTRY[name]
    except KeyError as exc:
        known = ", ".join(sorted(_REGISTRY)) or "<пусто>"
        raise ValueError(
            f"Канал '{name}' не зарегистрирован. Известные: {known}"
        ) from exc
