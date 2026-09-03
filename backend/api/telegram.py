"""Приём входящих от Telegram: deep link `/start <job_id>` → доставка клипа.

Зачем. Прод 03.09.2026: клип собрался, 791 кр. списан, а ссылка ушла в
служебный чат админа — заказчик не получил ничего. Адресовать сообщение по
@username Telegram НЕ позволяет: нужен `chat_id`, и отдать его может только
сам человек, написав боту первым. Deep link `t.me/<бот>?start=<job_id>`
ровно это и делает — нажатие открывает бота и шлёт нам `/start <job_id>`,
откуда мы и берём `chat_id`.

Без aiogram намеренно: нужен один вебхук с одной командой, а фреймворк
тянет свой event loop и роутер поверх уже работающего FastAPI.
"""
from __future__ import annotations

import hmac

from fastapi import APIRouter, Header, HTTPException, Request
from loguru import logger
from sqlalchemy import select

from backend.core import clip_signing
from backend.core.settings import settings
from backend.db.models import ClipJob
from backend.db.session import SessionLocal
from backend.services.notify import send_telegram_message

router = APIRouter(prefix="/telegram", tags=["telegram"])

# Текст под клипом: подписка предлагается ПОСЛЕ выдачи, а не до неё.
# Требовать подписку до получения оплаченного подарка — верный способ
# испортить впечатление ровно в тот момент, когда оно лучше всего.
_CHANNEL_PITCH = ("\n\nМы делаем ИИ-инструменты для бизнеса и показываем их "
                  "в деле — заходите, если интересно.")


def _check_secret(token: str | None) -> None:
    """Пускает только Telegram: сверяет секрет вебхука.

    Секрет задаётся при setWebhook и приходит в заголовке. Без проверки
    любой желающий мог бы слать нам фальшивые апдейты и выманивать чужие
    ссылки на клипы, зная лишь job_id.

    Args:
        token: значение заголовка X-Telegram-Bot-Api-Secret-Token.

    Raises:
        HTTPException: 403, если секрет не совпал.
    """
    expected = settings.telegram_webhook_secret
    if not expected:
        raise HTTPException(status_code=503,
                            detail="TELEGRAM_WEBHOOK_SECRET не задан")
    if not token or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=403, detail="чужой запрос")


async def _deliver_by_deeplink(job_id: str, chat_id: int) -> str:
    """Запоминает чат и отдаёт ссылку на клип, если он готов.

    Args:
        job_id: идентификатор задачи из deep link.
        chat_id: чат, из которого пришла команда.

    Returns:
        Текст ответа пользователю.
    """
    import uuid
    try:
        jid = uuid.UUID(job_id)
    except ValueError:
        return "Не узнаю эту ссылку. Клип всегда лежит в разделе «Мои клипы»."

    with SessionLocal() as db:
        job = db.execute(
            select(ClipJob).where(ClipJob.id == jid)).scalars().first()
        if job is None:
            return "Клип не найден. Загляните в «Мои клипы» в Студии."
        # Чат запоминаем ВСЕГДА, даже если клип ещё в работе: досборка
        # закончится позже, и доставка должна знать, куда писать.
        job.tg_chat_id = str(chat_id)
        db.commit()
        ready = job.status == "done"

    if not ready:
        return ("Принято! Клип ещё собирается — пришлю ссылку сюда, "
                "как будет готов.")
    link = f"{settings.api_base_url}{clip_signing.sign_clip_url(job_id)}"
    return f"Ваш клип готов: {link}\n(ссылка живёт 3 дня)" + _CHANNEL_PITCH


@router.post("/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict:
    """Принимает апдейт от Telegram и отвечает на `/start`.

    Отвечаем всегда 200 и `{"ok": True}`: на ошибку Telegram повторяет
    доставку с нарастающей паузой, а нам от повторов пользы нет — сбой уже
    записан в лог, и клип в любом случае доступен в «Мои клипы».

    Args:
        request: HTTP-запрос с телом апдейта.
        x_telegram_bot_api_secret_token: секрет из заголовка.

    Returns:
        `{"ok": True}`.

    Raises:
        HTTPException: 403 — чужой запрос; 503 — секрет не настроен.
    """
    _check_secret(x_telegram_bot_api_secret_token)
    try:
        update = await request.json()
    except Exception:  # noqa: BLE001 — чужое тело не наша забота
        return {"ok": True}

    msg = update.get("message") or {}
    text = (msg.get("text") or "").strip()
    chat_id = (msg.get("chat") or {}).get("id")
    if not chat_id or not text.startswith("/start"):
        return {"ok": True}

    payload = text[len("/start"):].strip()
    if payload:
        answer = await _deliver_by_deeplink(payload, chat_id)
    else:
        answer = ("Здравствуйте! Здесь можно получить готовый клип — "
                  "нажмите кнопку в Студии, и он придёт сюда."
                  + _CHANNEL_PITCH)

    buttons = None
    if settings.telegram_channel_url:
        buttons = [[{"text": "📣 Новости и продукты",
                     "url": settings.telegram_channel_url}]]
    try:
        await send_telegram_message(chat_id, answer, buttons=buttons)
    except Exception as exc:  # noqa: BLE001 — ответ уже не спасти
        logger.warning("telegram: не ответили в чат {}: {}", chat_id, exc)
    return {"ok": True}
