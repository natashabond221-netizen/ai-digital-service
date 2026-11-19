"""Приём входящих от Telegram: deep link `/start <токен>` → доставка клипа.

Зачем. Прод 03.09.2026: клип собрался, 791 кр. списан, а ссылка ушла в
служебный чат админа — заказчик не получил ничего. Адресовать сообщение по
@username Telegram НЕ позволяет: нужен `chat_id`, и отдать его может только
сам человек, написав боту первым. Deep link `t.me/<бот>?start=<токен>`
ровно это и делает — нажатие открывает бота и шлёт нам `/start <токен>`,
откуда мы и берём `chat_id`.

Без aiogram намеренно: нужен один вебхук с одной командой, а фреймворк
тянет свой event loop и роутер поверх уже работающего FastAPI.
"""
from __future__ import annotations

import asyncio
import hmac

import httpx

from fastapi import APIRouter, Header, HTTPException, Request
from loguru import logger
from sqlalchemy import select

from backend.core import clip_signing
from backend.core.settings import settings
from backend.db.models import ClipJob
from backend.db.session import SessionLocal
from backend.services.notify import (send_telegram_message,
                                     studio_bot_token, telegram_client)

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


async def _deliver_by_deeplink(token: str, chat_id: int) -> str:
    """Запоминает чат и отдаёт ссылку на клип, если он готов.

    Задача ищется по хешу токена из deep link, а не по job_id (аудит
    02.10.2026): id задачи светится в адресах Studio, и кто его знал —
    перезаписывал чат доставки и получал ссылку на чужой клип. Уже
    привязанный чат НЕ перезаписывается: другой чат с тем же токеном
    (переслали ссылку) ни ссылки, ни доставки не получает.

    Args:
        token: токен из deep link.
        chat_id: чат, из которого пришла команда.

    Returns:
        Текст ответа пользователю.
    """
    with SessionLocal() as db:
        job = db.execute(select(ClipJob).where(
            ClipJob.tg_token_hash == clip_signing.tg_token_hash(token))
        ).scalars().first()
        if job is None:
            return "Не узнаю эту ссылку. Клип всегда лежит в разделе «Мои клипы»."
        if job.tg_chat_id and job.tg_chat_id != str(chat_id):
            logger.warning("telegram: клип {} уже привязан к другому чату",
                           job.id)
            return ("Этот клип уже привязан к другому чату. Он всегда "
                    "лежит в разделе «Мои клипы» в Студии.")
        # Чат запоминаем, даже если клип ещё в работе: досборка
        # закончится позже, и доставка должна знать, куда писать.
        job.tg_chat_id = str(chat_id)
        db.commit()
        ready = job.status == "done"
        job_id = str(job.id)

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
    await handle_update(update)
    return {"ok": True}


async def handle_update(update: dict) -> None:
    """Апдейт Telegram: ответ уходит в ту тему группы Михаила, откуда пришёл (спека 2026-11-19-bot-topics).

    `/id` в группе от Михаила — id группы для ASSISTANT_CHAT_ID.
    """
    from backend.services import tg_topics
    src = update.get("message") or (update.get("callback_query") or {}).get("message") or {}
    thread = src.get("message_thread_id") if src.get("is_topic_message") else None
    token = tg_topics.incoming.set(thread)
    try:
        msg = update.get("message") or {}
        chat = msg.get("chat") or {}
        if ((msg.get("text") or "").strip().split("@")[0] == "/id" and chat.get("type") in ("group", "supergroup")
                and str((msg.get("from") or {}).get("id") or "") == tg_topics.mikhail_id()):
            await send_telegram_message(
                chat["id"], f"id этой группы: {chat['id']}\n\nДобавьте в /etc/ai-sdr/.env строку "
                            f"ASSISTANT_CHAT_ID={chat['id']} и пересоздайте backend — я создам темы сам.")
            return
        await _handle_update(update)
    finally:
        tg_topics.incoming.reset(token)


async def _handle_update(update: dict) -> None:
    """Обрабатывает один апдейт: `/start` с параметром и без.

    Вынесено из вебхука, чтобы тем же кодом работал long polling — на
    прод-VPS вебхук недоступен (Telegram не может достучаться до
    российского IP, «Connection timed out» в getWebhookInfo 03.09.2026).

    Args:
        update: тело апдейта Telegram.
    """
    if (update.get("callback_query") or {}).get("data", "").startswith("ex:"):
        # Кнопка «✍️ Отклик» под заказом биржи (этап 3).
        from backend.services.assistant_bot import handle_exchange_callback
        await handle_exchange_callback(update["callback_query"])
        return
    if (update.get("callback_query") or {}).get("data", "").startswith("igkp:"):
        # Кнопки КП по ТЗ в директ: «📄 КП по ТЗ» / «✅ Отправить в директ» (спека 2026-11-19-instagram-kp).
        from backend.services.ig_kp import handle_callback as handle_igkp_callback
        await handle_igkp_callback(update["callback_query"])
        return
    if (update.get("callback_query") or {}).get("data", "").startswith("igdm:"):
        # Кнопки ответа в директ Instagram: «✅ Отправить» / «✖️ Пропустить» (спека 2026-11-19).
        from backend.services.ig_direct import handle_callback as handle_igdm_callback
        await handle_igdm_callback(update["callback_query"])
        return
    if (update.get("callback_query") or {}).get("data", "").startswith("ig:"):
        # Кнопки поста Instagram: «✅ Опубликовать» / «✖️ Отмена» (спека 2026-11-18).
        from backend.services.ig_telegram import handle_ig_callback
        await handle_ig_callback(update["callback_query"])
        return
    if (update.get("callback_query") or {}).get("data", "").startswith("asst:"):
        # Кнопки утверждения плана ассистента (этап 2).
        from backend.services.assistant_bot import handle_assistant_callback
        await handle_assistant_callback(update["callback_query"])
        return
    if update.get("callback_query"):
        # Кнопки разборов заказчиков (prospects) — Михаилу в Telegram.
        from backend.services.prospect_telegram import handle_callback
        await handle_callback(update["callback_query"])
        return

    msg = update.get("message") or {}
    text = (msg.get("text") or "").strip()
    chat_id = (msg.get("chat") or {}).get("id")
    if chat_id and not text.startswith("/start"):
        # Чат Михаила: ассистент отвечает (справка, отчёт). Клиентам — по-прежнему тишина.
        from backend.services.assistant_bot import handle_admin_message
        await handle_admin_message(msg)
        return
    if not chat_id:
        return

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


async def poll_updates(*, stop: "asyncio.Event | None" = None) -> None:
    """Опрашивает Telegram в цикле (long polling) вместо вебхука.

    Зачем. Прод 03.09.2026: вебхук зарегистрирован, но Telegram не может
    достучаться до российского VPS — `getWebhookInfo` показывает
    «Connection timed out», апдейты копятся в очереди. Тот же сетевой
    фильтр, из-за которого LLM ходят через ProxyAPI. Исходящее направление
    при этом работает (алерты уходят), поэтому инициативу берём на себя:
    не Telegram стучится к нам, а мы спрашиваем его.

    Это штатный режим Bot API, не обходной путь. Вебхук-эндпоинт оставлен
    рабочим — пригодится, если сетевую доступность восстановят.

    Args:
        stop: событие остановки; без него цикл живёт до отмены задачи.
    """
    token = studio_bot_token()
    if not token:
        logger.info("telegram: токен не задан — polling не запускаю")
        return
    base = settings.telegram_base_url.rstrip("/")
    offset = 0
    # timeout=25 при HTTP-таймауте 35: соединение держит САМ Telegram и
    # отпускает по своему таймауту, поэтому наш обязан быть больше — иначе
    # рвём каждый пустой цикл и молотим API вхолостую.
    while stop is None or not stop.is_set():
        try:
            async with telegram_client(35.0) as client:
                r = await client.get(
                    f"{base}/bot{token}/getUpdates",
                    params={"offset": offset, "timeout": 25,
                            "allowed_updates": '["message", "callback_query"]'})
            if r.status_code != 200:
                logger.warning("telegram polling HTTP {}: {}",
                               r.status_code, r.text[:200])
                await asyncio.sleep(15)
                continue
            for upd in (r.json().get("result") or []):
                # offset двигаем ДО обработки: упавший апдейт не должен
                # повторяться вечно и блокировать очередь за собой.
                offset = max(offset, upd.get("update_id", 0) + 1)
                try:
                    await handle_update(upd)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("telegram: апдейт не обработан: {}", exc)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — цикл обязан пережить сбой
            logger.warning("telegram polling упал ({}), повтор через 15 с", exc)
            await asyncio.sleep(15)
