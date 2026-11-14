"""Бот ассистента в чате Михаила (этап 1): уведомления одним ботом, справка, отчёт по слову.

14.11 Михаил написал боту «что ты умеешь» — тишина: разговорной части на этапе 1 не было,
а сообщения ассистента приходили от двух ботов (разборы с кнопками — бот Студии, «Письмо
готово» и отчёт — бот алертов). Теперь всё — ботом Студии в чат `alerts_telegram_chat_id`
(там же кнопки разборов), и на сообщение Михаила бот отвечает. Задачи голосом и текстом —
этап 2 спеки docs/superpowers/specs/2026-11-13-assistant-design.md.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from loguru import logger

from backend.core.settings import settings
from backend.db.session import SessionLocal
from backend.services.morning_report import build_morning_report
from backend.services.notify import send_telegram_alert, send_telegram_message, studio_bot_token
from backend.services.prospect_tracking import MSK

PANEL_URL = "https://app.aidigitalservice.ru/"
REPORT_WORDS = ("отчёт", "отчет", "за вчера", "воронк")
HELP = (
    "Я ассистент продаж. Сейчас умею:\n"
    "• присылать разборы компаний с кнопками «1+А» — нажмёте, и через пару минут письмо и КП "
    "лежат в карточке, придёт «✍️ Письмо готово»;\n"
    "• утром в 08:00 МСК присылать отчёт; напишите «отчёт» — пришлю за вчера сейчас;\n"
    "• сообщать, если не справился с задачей.\n\n"
    "Отправка письма — только ваша, кнопкой в панели: " + PANEL_URL + "\n"
    "Панель спрашивает логин и пароль: если в Telegram пусто — откройте ссылку в Safari "
    "(⋯ → «Открыть в браузере»).\n\n"
    "Задачи голосом и текстом («найди 30 мебельных в Казани…») — следующий этап, пока не умею."
)


def admin_chat() -> str:
    """Чат Михаила — тот же, куда приходят кнопки разборов."""
    return str(settings.alerts_telegram_chat_id or "")


async def notify_mikhail(text: str, buttons: list[list[dict]] | None = None) -> bool:
    """Сообщение Михаилу ботом Студии; нет бота или чата — служебным алертом.

    Returns:
        True — ушло ботом Студии.
    """
    chat = admin_chat()
    if chat and studio_bot_token() and await send_telegram_message(chat, text, buttons=buttons):
        return True
    await send_telegram_alert(text)
    return False


async def handle_admin_message(msg: dict) -> bool:
    """Отвечает Михаилу в его чате. True — сообщение было из чата Михаила и обработано.

    Args:
        msg: объект message из апдейта Telegram.
    """
    chat = str((msg.get("chat") or {}).get("id") or "")
    if not chat or chat != admin_chat():
        return False
    text = (msg.get("text") or "").strip().lower()
    if msg.get("voice") or msg.get("audio"):
        answer = "Голосовые пока не понимаю — это следующий этап. Сейчас могу так:\n\n" + HELP
    elif any(w in text for w in REPORT_WORDS):
        yesterday = datetime.now(MSK).date() - timedelta(days=1)
        try:
            with SessionLocal() as db:
                answer = build_morning_report(db, yesterday)
        except Exception as exc:  # noqa: BLE001 — ответ важнее, чем точная причина
            logger.warning("ассистент: отчёт по запросу не собран: {}", exc)
            answer = "Не смог собрать отчёт — посмотрю журнал. Цифры есть в панели: " + PANEL_URL
    else:
        answer = HELP
    await send_telegram_message(chat, answer)
    return True
