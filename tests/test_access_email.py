"""Письмо со ссылкой на вход: получатель без ИНН и текст письма.

Живой отправки здесь нет — канал подменён. Иначе прогон тестов жёг бы
лимит UniSender и слал письма на выдуманные адреса.
"""
import asyncio
from unittest.mock import AsyncMock

from backend.channels.base import ChannelRecipient
from backend.core import access_email


def test_получатель_без_инн_создаётся():
    """Клиент Studio — частное лицо, ИНН у него нет.

    Контракт писался под B2B-лидов, где ИНН обязателен. На нём же падала
    доставка готового клипа почтой (clip_pipeline.deliver_clip).
    """
    r = ChannelRecipient(email="a@b.ru")
    assert r.email == "a@b.ru"
    assert r.inn == "", "ИНН пустой, а не отсутствующий"


def test_письмо_содержит_ссылку_и_имя():
    """Человек должен увидеть, куда нажимать, и своё имя."""
    channel = AsyncMock()
    asyncio.run(access_email.send_access_email(
        email="a@b.ru", name="Иван",
        link="https://studio.example.ru/auth/enter?token=abc",
        tariff="bundle", channel=channel))

    channel.send.assert_awaited_once()
    recipient, subject, body = channel.send.await_args.args
    assert recipient.email == "a@b.ru"
    assert "Иван" in body, "обращение по имени"
    assert "https://studio.example.ru/auth/enter?token=abc" in body
    assert "песн" in subject.lower() or "студи" in subject.lower()


def test_сбой_почты_не_роняет_вызывающий_код():
    """Оплата уже прошла — падать из-за письма нельзя.

    Деньги списаны, доступ в базе открыт. Исключение здесь откатило бы
    обработчик платежа, и платёжка прислала бы вебхук повторно.
    """
    channel = AsyncMock()
    channel.send.side_effect = RuntimeError("UniSender недоступен")

    ok = asyncio.run(access_email.send_access_email(
        email="a@b.ru", name="Иван", link="https://x/y", tariff="song",
        channel=channel))
    assert ok is False, "о сбое сообщаем возвратом, а не исключением"


def test_канал_выбирается_настройкой(monkeypatch):
    """EMAIL_CHANNEL решает, чем слать: своим ящиком или UniSender.

    Оба канала живут в коде: SMTP работает сегодня, UniSender остаётся
    на случай, если письма начнут падать в спам или упрёмся в лимит
    ящика. Переключение — одной строкой в .env, без правок кода.
    """
    from backend.core.settings import settings
    from backend.channels.email_smtp import EmailSmtpChannel
    from backend.channels.email_unisender import EmailUnisenderChannel

    monkeypatch.setattr(settings, "email_channel", "smtp", raising=False)
    assert isinstance(access_email.выбрать_канал(), EmailSmtpChannel)

    monkeypatch.setattr(settings, "email_channel", "unisender", raising=False)
    assert isinstance(access_email.выбрать_канал(), EmailUnisenderChannel)


def test_адрес_api_unisender_актуальный():
    """Письма уходят на goapi.unisender.ru, а не на старый go2.

    Прод 24.09: `go2.unisender.ru` перестал отвечать (соединение не
    устанавливается), и на ЛЮБОЙ ключ приходила ошибка 102 «Api key
    mismatch» — ключ сверялся не с той базой. Час ушёл на поиски
    несуществующей проблемы с ключами.
    """
    from backend.core.settings import settings
    assert "goapi.unisender.ru" in settings.unisender_go_base_url
    assert "go2." not in settings.unisender_go_base_url
