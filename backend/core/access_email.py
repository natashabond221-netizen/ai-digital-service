"""Письмо со ссылкой на вход в Studio после оплаты.

Отправка вынесена из `backend/core/access.py` намеренно: тот модуль
только пишет в базу и не ходит в сеть. Здесь — единственное место, где
оплаченный доступ превращается в письмо человеку.

Канал — существующий `EmailUnisenderChannel`: он обкатан на рассылке
(mail-tester 10/10), умеет разбирать отказы провайдера и даёт
bounce-webhook. Заводить ради одного письма SMTP незачем.
"""
from __future__ import annotations

from loguru import logger

from backend.channels.base import ChannelRecipient
from backend.channels.email_smtp import get_smtp_channel
from backend.channels.email_unisender import get_email_channel
from backend.core.settings import settings

# Что человек купил — словами, для письма. Ключи совпадают с
# `backend.core.access.TARIFFS`.
TARIFF_WORDS: dict[str, str] = {
    "song": "песню",
    "bundle": "песню и клип",
    "clip": "клип к вашей песне",
    "host": "пакет для ведущих: 8 песен и 8 клипов в месяц",
}

SUBJECT = "Ваша студия открыта — можно делать песню"
# Бесплатная песня с лендинга и повторная ссылка — без слов об оплате:
# человек ничего не платил, и «оплата прошла» его бы только напугала.
SUBJECTS: dict[str, str] = {
    "free": "Ваша бесплатная песня — вход в студию",
    "login": "Вход в студию Studio Digital",
}


def build_body(*, name: str, link: str, tariff: str) -> str:
    """Собирает текст письма.

    Пишем коротко и без восклицаний: человек только что заплатил, ему
    нужна ссылка, а не поздравление. Ссылка отдельной строкой — почтовики
    рвут длинные строки и ломают кликабельность.

    Args:
        name: имя для обращения.
        link: одноразовая ссылка входа.
        tariff: ключ тарифа из `TARIFF_WORDS`.

    Returns:
        Текст письма в plain-виде; HTML канал соберёт сам.
    """
    greeting = f"{name}, здравствуйте." if name.strip() else "Здравствуйте."
    what = TARIFF_WORDS.get(tariff, "доступ в студию")
    if tariff == "free":
        lead = ("Одна песня — бесплатно. Расскажите о человеке, и студия "
                "напишет и споёт песню про него. Слушать её можно целиком "
                "сразу, а скачать без голосовой метки — после оплаты. "
                "Вот вход:")
    elif tariff == "login":
        lead = "Вы просили ссылку для входа в студию. Вот она:"
    else:
        lead = f"Оплата прошла, вы купили {what}. Студия открыта — вот вход:"
    return (
        f"{greeting}\n\n"
        f"{lead}\n\n"
        f"{link}\n\n"
        "Ссылка одноразовая и работает семь дней. После перехода студия "
        "останется открытой в этом браузере, повторно входить не нужно.\n\n"
        "Если ссылка перестала работать — ответьте на это письмо, "
        "пришлём новую.\n\n"
        "Studio Digital"
    )


def выбрать_канал():
    """Возвращает канал отправки по настройке `EMAIL_CHANNEL`.

    Два канала живут рядом намеренно: SMTP своего ящика работает сразу,
    а UniSender остаётся на случай, если письма начнут падать в спам или
    упрёмся в суточный лимит ящика. Переключение — строкой в `.env`,
    без правок кода и выката новой логики.

    Returns:
        Канал отправки: SMTP по умолчанию, UniSender при
        `EMAIL_CHANNEL=unisender`.
    """
    if (settings.email_channel or "").lower() == "unisender":
        return get_email_channel()
    return get_smtp_channel()


async def send_access_email(*, email: str, name: str, link: str,
                            tariff: str, channel=None) -> bool:
    """Отправляет письмо со ссылкой на вход.

    Исключения не пробрасываются наружу: к моменту вызова деньги уже
    списаны и доступ в базе открыт. Упасть здесь означало бы откатить
    обработчик платежа и получить от платёжки повторный вебхук — при
    том, что доступ на самом деле выдан.

    Args:
        email: адрес получателя.
        name: имя для обращения.
        link: одноразовая ссылка входа.
        tariff: ключ тарифа.
        channel: канал отправки (подменяется в тестах).

    Returns:
        True, если провайдер принял письмо; False при любом сбое.
    """
    channel = channel or выбрать_канал()
    body = build_body(name=name, link=link, tariff=tariff)
    try:
        result = await channel.send(
            ChannelRecipient(email=email, name=name),
            SUBJECTS.get(tariff, SUBJECT), body)
    except Exception as e:  # noqa: BLE001 — сбой почты не должен ронять оплату
        logger.error("доступ: письмо на {} не ушло: {}: {}",
                     email, type(e).__name__, e)
        return False

    status = getattr(result, "status", None)
    ok = getattr(status, "value", status) == "sent"
    if ok:
        logger.info("доступ: письмо со ссылкой отправлено на {}", email)
    else:
        logger.error("доступ: письмо на {} отклонено: {} {}", email, status,
                     getattr(result, "error", ""))
    return ok
