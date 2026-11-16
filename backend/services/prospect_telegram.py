"""Разборы заказчиков в Telegram: резюме с кнопками выбора и ответы заказчиков.

Шлём через бот Студии: только он принимает апдейты (long polling, см.
backend/api/telegram.py), служебный бот алертов кнопки обработать не может.
Чат — админский (`alerts_telegram_chat_id`); нажатия принимаем только оттуда.
Схема: docs/superpowers/specs/2026-10-30-prospects-inbox-design.md.
"""
from __future__ import annotations

import uuid

from loguru import logger
from sqlalchemy import func, select

from backend.core.settings import settings
from backend.db.models import Prospect, ProspectStatus
from backend.db.session import SessionLocal
from backend.services.prospect_tracking import record
from backend.services.notify import (send_telegram_alert, send_telegram_message,
                                     studio_bot_token, telegram_client)

PANEL_URL = "https://app.aidigitalservice.ru/"
_PREFIX = "pr"  # callback_data: pr:<uuid>:<hooks через запятую>:<заход> | pr:<uuid>:skip


def build_summary(p: Prospect) -> tuple[str, list[list[dict]]]:
    """Текст резюме и кнопки выбора для одного разбора.

    Кнопки: каждая зацепка × рекомендованный заход, затем те же зацепки ×
    второй заход, затем «Не писать» и ссылка на панель. Зацепок — не больше трёх.

    Args:
        p: Разбор.

    Returns:
        Текст сообщения и inline-клавиатура.
    """
    rz = p.razbor or {}
    from backend.api.prospects import numbered_hooks
    hooks = [{**h, "n": n} for n, h in numbered_hooks(rz)][:3]
    codes = [a.get("code") for a in rz.get("approaches", []) if a.get("code")] or ["А"]   # без заходов — «А»
    if rz.get("recommended") in codes:
        codes.remove(rz["recommended"])
        codes.insert(0, rz["recommended"])
    lines = [f"🧭 Разбор: {p.name}" + (f", {p.city}" if p.city else ""), "", p.summary or ""]
    # 16.11: корень уже в резюме («Корень (гипотеза): …») — второй раз не печатаем.
    if rz.get("root") and not (p.summary or "").lower().lstrip().startswith("корень"):
        lines += ["", f"Корень: {rz['root']}"]
    lines += [""] + [f"{h['n']}. {h.get('title', '')}" for h in hooks]
    for a in rz.get("approaches", []):
        mark = " (рекомендую)" if a.get("code") == rz.get("recommended") else ""
        lines.append(f"Заход {a.get('code')}{mark}: {a.get('first_line', '')}")
    buttons = [[{"text": f"{h['n']}+{code}", "callback_data": f"{_PREFIX}:{p.id}:{h['n']}:{code}"}
                for h in hooks] for code in codes[:2]]
    buttons.append([{"text": "Не писать", "callback_data": f"{_PREFIX}:{p.id}:skip"},
                    {"text": "Открыть в панели", "url": PANEL_URL}])
    return "\n".join(lines).strip(), [row for row in buttons if row]


async def notify_new_prospect(prospect_id: uuid.UUID) -> None:
    """Шлёт Михаилу резюме нового разбора с кнопками; без кнопок — служебным ботом.

    Args:
        prospect_id: id разбора.
    """
    with SessionLocal() as db:
        p = db.get(Prospect, prospect_id)
        if p is None:
            return
        text, buttons = build_summary(p)
    chat = settings.alerts_telegram_chat_id
    if chat and studio_bot_token() and await send_telegram_message(chat, text, buttons=buttons):
        return
    # Бот Студии не настроен или Михаил ему не писал — хотя бы резюме без кнопок.
    await send_telegram_alert(text + f"\n\nВыбор — во вкладке «🧭 Разборы»: {PANEL_URL}")


async def _answer_callback(callback_id: str, text: str) -> None:
    """Гасит «часики» на кнопке и показывает короткий ответ."""
    token = studio_bot_token()
    if not token:
        return
    try:
        async with telegram_client(10.0) as client:
            await client.post(f"{settings.telegram_base_url.rstrip('/')}/bot{token}/answerCallbackQuery",
                              json={"callback_query_id": callback_id, "text": text})
    except Exception as exc:  # noqa: BLE001 — ответ на кнопку не критичен
        logger.warning("prospect telegram: answerCallbackQuery упал: {}", exc)


async def handle_callback(cb: dict) -> bool:
    """Обрабатывает нажатие кнопки разбора. True — апдейт был наш.

    Принимает только из админского чата: кнопки уходят Михаилу, но
    callback_data может прислать кто угодно, кто знает формат.

    Args:
        cb: объект callback_query из апдейта Telegram.
    """
    data = cb.get("data") or ""
    if not data.startswith(f"{_PREFIX}:"):
        return False
    from_id = str((cb.get("from") or {}).get("id") or "")
    msg_chat = str(((cb.get("message") or {}).get("chat") or {}).get("id") or "")
    admin = str(settings.alerts_telegram_chat_id or "")
    # Служебный чат бывает группой: тогда совпадает чат сообщения, а не отправитель.
    if not admin or admin not in (from_id, msg_chat):
        logger.warning("prospect telegram: нажатие не из админского чата ({})", from_id)
        await _answer_callback(cb.get("id", ""), "Нет доступа")
        return True
    parts = data.split(":")
    try:
        pid = uuid.UUID(parts[1])
    except (IndexError, ValueError):
        await _answer_callback(cb.get("id", ""), "Кнопка устарела")
        return True
    from backend.api.prospects import apply_choice
    with SessionLocal() as db:
        p = db.get(Prospect, pid)
        if p is None:
            answer = "Разбор не найден"
        elif (p.letters or {}).get("sent"):
            answer = f"{p.name}: письмо уже отправлено — выбор не меняю"
        elif parts[2:] == ["skip"]:
            p.status = ProspectStatus.SKIPPED
            db.commit()
            answer = f"{p.name}: не пишем"
        elif len(parts) == 4 and parts[2].isdigit() and apply_choice(db, p, [int(parts[2])], parts[3]):
            answer = f"{p.name}: зацепка {parts[2]}, заход {parts[3]} — пишу письмо и КП"
        else:
            answer = "Такой зацепки или захода в разборе нет"
    await _answer_callback(cb.get("id", ""), answer)
    await send_telegram_message(settings.alerts_telegram_chat_id, "✅ " + answer)
    return True


async def notify_prospect_reply(email: str | None, text: str) -> bool:
    """Ответ заказчика на письмо: Telegram Михаилу и статус «replied». True — нашли разбор.

    Args:
        email: адрес отправителя ответа.
        text: текст ответа.
    """
    if not email:
        return False
    with SessionLocal() as db:
        p = db.scalars(select(Prospect).where(func.lower(Prospect.email) == email.strip().lower())).first()
        if p is None:
            return False
        p.status = ProspectStatus.REPLIED
        db.commit()
        record(db, p.id, "replied")
        name = p.name
    # 16.11: ботом Студии в чат Михаила, как всё остальное ассистента (было — бот алертов).
    from backend.services.assistant_bot import notify_mikhail
    await notify_mikhail(f"📩 Ответ от заказчика: {name} ({email})\n\n{text[:3000]}\n\nКарточка: {PANEL_URL}")
    return True
