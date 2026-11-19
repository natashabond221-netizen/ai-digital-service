"""Бот ассистента в чате Михаила (этап 1): уведомления одним ботом, справка, отчёт по слову.

14.11 Михаил написал боту «что ты умеешь» — тишина: разговорной части на этапе 1 не было,
а сообщения ассистента приходили от двух ботов (разборы с кнопками — бот Студии, «Письмо
готово» и отчёт — бот алертов). Теперь всё — ботом Студии в чат `alerts_telegram_chat_id`
(там же кнопки разборов), и на сообщение Михаила бот отвечает. Задачи голосом и текстом —
этап 2 спеки docs/superpowers/specs/2026-11-13-assistant-design.md.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

import httpx
from loguru import logger
from sqlalchemy import select

import backend.db.session as session_module
from backend.agents.assistant import graph
from backend.core.settings import settings
from backend.db.models import AssistantTask
from backend.db.session import SessionLocal
from backend.services.morning_report import build_morning_report
from backend.services.notify import send_telegram_alert, send_telegram_message, studio_bot_token, telegram_client
from backend.services.prospect_telegram import _answer_callback
from backend.services.prospect_tracking import MSK
from backend.services.tg_topics import is_mikhail, work_chat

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


# Этап 2 (ASSISTANT_ENABLED): команды голосом и текстом → граф backend/agents/assistant.
HELP_V2 = (
    "Я ассистент продаж. Скажите голосом или напишите:\n"
    "• «найди 10 мебельных в Казани с сайтом» — посчитаю цену поиска и спрошу «утверждаю»;\n"
    "• «разбери 3 из Казани» — отмечу карточки очереди, разборы придут сюда с кнопками;\n"
    "• «отчёт за неделю» — письма и карточки за период;\n"
    "• «что в очереди» — что ждёт и чем занят исполнитель;\n"
    "• «проанализируй ниши в Москве, Казани и Нижнем» — исполнитель поищет спрос в открытых "
    "источниках (10–20 мин), пришлю ниши с кнопками «🔎 найти»;\n"
    "• или просто спросите: «что за ниши в очереди?», «что на биржах?», «кому написать первым?» — "
    "отвечу по нашим данным.\n"
    "Сам присылаю: заказы бирж с оценкой «брать / пропустить» (кнопка «✍️ Отклик»), дожимы — второе "
    "письмо тем, кто открыл и молчит.\n\n"
    "Платное запускаю только после «✅ Утверждаю» под планом (или ответьте на план словом "
    "«утверждаю»). Письма отправляете вы, кнопкой в панели: " + PANEL_URL
)
HELP_WORDS = ("умеешь", "помощь", "справк", "/help")
APPROVE_RE = re.compile(r"^\s*(утверждаю|утвердить|одобряю)\b")
TASK_TAG = re.compile(r"задача ([0-9a-f]{8})")
VOICE_MAX_S = 180


def admin_chat() -> str:
    """Рабочий чат Михаила: группа с темами (ASSISTANT_CHAT_ID) или личный — как раньше."""
    return work_chat()


async def notify_mikhail(text: str, buttons: list[list[dict]] | None = None, topic: str | None = None) -> bool:
    """Сообщение Михаилу ботом Студии; нет бота или чата — служебным алертом.

    Args:
        topic: тема группы (exchange/cold/instagram/assistant); ответ на действие Михаила
            сам уходит в тему, откуда спросили.

    Returns:
        True — ушло ботом Студии.
    """
    chat = admin_chat()
    if chat and studio_bot_token() and await send_telegram_message(chat, text, buttons=buttons, topic=topic):
        return True
    await send_telegram_alert(text)
    return False


async def handle_admin_message(msg: dict) -> bool:
    """Отвечает Михаилу в его чате. True — сообщение было из чата Михаила и обработано.

    Args:
        msg: объект message из апдейта Telegram.
    """
    chat = str((msg.get("chat") or {}).get("id") or "")
    if not chat or not is_mikhail((msg.get("from") or {}).get("id"), chat):
        return False
    if msg.get("document"):
        await _tz_document(chat, msg)
        return True
    from backend.services.ig_telegram import handle_caption_reply
    if await handle_caption_reply(msg):   # ответ на превью поста Instagram = новая подпись
        return True
    from backend.services.ig_kp import handle_reply as handle_kp_reply
    if await handle_kp_reply(msg):        # правки после созвона / к готовому КП
        return True
    from backend.services.ig_direct import handle_reply as handle_dm_reply
    if await handle_dm_reply(msg):        # ответ на черновик директа = новый текст ответа
        return True
    if settings.assistant_enabled:
        await _assistant_message(chat, msg)
        return True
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


async def _tz_document(chat: str, msg: dict) -> None:
    """Файл ТЗ ответом на заказ биржи → отклик с учётом ТЗ (18.11: бот не видит вложений бирж)."""
    from backend.services import exchange_watch as ew
    doc = msg["document"]
    # Ответом на заказ — или просто перетащенный в чат, если бот только что просил ТЗ (18.11).
    order_id = ew.order_from_reply(msg.get("reply_to_message") or {}) or ew.waiting_tz_order()
    if order_id is None:
        await send_telegram_message(chat, "Не понял, к какому заказу этот файл. Нажмите «✍️ Отклик» на заказе и "
                                          "сразу перетащите файл в чат — или пришлите его ответом на сообщение "
                                          "с заказом.")
        return
    if (doc.get("file_size") or 0) > ew.TZ_MAX_BYTES:
        await send_telegram_message(chat, "Файл больше 5 МБ — пришлите ТЗ текстом.")
        return
    try:
        text = ew.tz_text(doc.get("file_name") or "", await ew.download_file(doc["file_id"]))
    except ew.TzFileError as exc:
        await send_telegram_message(chat, str(exc))
        return
    except Exception as exc:  # noqa: BLE001 — сеть Telegram
        logger.warning("биржи: файл ТЗ не скачан: {}", exc)
        await send_telegram_message(chat, "Не смог скачать файл — пришлите ещё раз.")
        return
    note = (f"📄 ТЗ большое ({len(text)} знаков) — читаю начало и конец, середину пропускаю. Пишу отклик заново…"
            if len(text) > ew.TZ_MAX_CHARS else f"📄 Читаю ТЗ ({len(text)} знаков), пишу отклик заново…")
    await send_telegram_message(chat, note)
    await ew.make_draft(order_id, chat=chat, tz=text)


def find_waiting_task(tag: str) -> str | None:
    """Задача, ждущая утверждения, по метке «задача <8 знаков id>» из сообщения плана."""
    with session_module.SessionLocal() as db:
        for t in db.scalars(select(AssistantTask).where(AssistantTask.status == "waiting_approval")):
            if str(t.id).startswith(tag):
                return str(t.id)
    return None


def _http(timeout: float) -> httpx.AsyncClient:
    """Клиент для ProxyAPI (отдельно от Telegram-клиента — тот прибит к IPv4 и прокси)."""
    return httpx.AsyncClient(timeout=timeout)


async def transcribe_voice(file_id: str) -> str | None:
    """Голосовое из Telegram → текст (Whisper через ProxyAPI). Файл нигде не сохраняется.

    16.11: OpenRouter с прода отвечает 403, а gemini через ProxyAPI-маршрут OpenRouter — тоже,
    поэтому не stt_client Студии, а нативный OpenAI-маршрут ProxyAPI. Голосовое Telegram —
    OGG/Opus, Whisper принимает его без конвертации.

    Returns:
        Распознанный текст или None (сеть, ключ, распознавание — подробности в журнале).
    """
    token, base = studio_bot_token(), settings.telegram_base_url.rstrip("/")
    try:
        async with telegram_client(60.0) as client:
            r = await client.get(f"{base}/bot{token}/getFile", params={"file_id": file_id})
            r.raise_for_status()
            f = await client.get(f"{base}/file/bot{token}/{r.json()['result']['file_path']}")
            f.raise_for_status()
        async with _http(60.0) as client:
            resp = await client.post(
                f"{settings.proxyapi_openai_base_url.rstrip('/')}/audio/transcriptions",
                headers={"Authorization": f"Bearer {settings.openrouter_api_key}"},
                data={"model": "whisper-1", "language": "ru"},
                files={"file": ("voice.ogg", f.content, "audio/ogg")})
            resp.raise_for_status()
        return (resp.json().get("text") or "").strip() or None
    except Exception as exc:  # noqa: BLE001 — «не расслышал» лучше, чем молчание
        logger.warning("ассистент: голосовое не распознано: {}", exc)
        return None


def niche_from_job(job_id: str, index: int) -> tuple[str, list[str]] | None:
    """Ниша из итога анализа (кнопка «🔎») — запрос для 2ГИС и города анализа."""
    import uuid

    from backend.db.models import AssistantJob
    with session_module.SessionLocal() as db:
        job = db.get(AssistantJob, uuid.UUID(job_id))
        niches = ((job.result or {}).get("niches") or []) if job and job.kind == "niches" else []
        if not 0 <= index < len(niches):
            return None
        return niches[index]["query_2gis"], list((job.args or {}).get("cities") or [])


async def _send_plan(chat: str, out: dict, prefix: str = "") -> None:
    """Ответ графа; план, ждущий утверждения, — с меткой задачи и кнопками."""
    reply, buttons = prefix + out["reply"], None
    if out["approval"]:
        reply += f"\n(задача {out['task_id'][:8]})"
        buttons = _approval_buttons(out["task_id"])
    await send_telegram_message(chat, reply, buttons=buttons)


def _approval_buttons(task_id: str) -> list[list[dict]]:
    return [[{"text": "✅ Утверждаю", "callback_data": f"asst:ok:{task_id}"},
             {"text": "✖️ Отмена", "callback_data": f"asst:no:{task_id}"}]]


async def _assistant_message(chat: str, msg: dict) -> None:
    """Команда Михаила (этап 2): голос → текст → граф; «утверждаю» — только ответом на план."""
    text, heard = (msg.get("text") or "").strip(), None
    voice = msg.get("voice") or msg.get("audio")
    if voice:
        if (voice.get("duration") or 0) > VOICE_MAX_S:
            await send_telegram_message(chat, "Голосовое длинное (больше 3 минут) — скажите короче или напишите.")
            return
        heard = await transcribe_voice(voice["file_id"])
        if not heard:
            await send_telegram_message(chat, "Не расслышал — повторите или напишите текстом.")
            return
        text = heard
    prefix = f"🎙 «{heard}»\n" if heard else ""
    low = text.lower()
    try:
        if APPROVE_RE.match(low):
            m = TASK_TAG.search((msg.get("reply_to_message") or {}).get("text") or "")
            task_id = find_waiting_task(m.group(1)) if m else None
            if task_id is None:
                await send_telegram_message(chat, prefix + "Чтобы утвердить, ответьте «утверждаю» на сообщение "
                                                  "с планом или нажмите кнопку под ним.")
                return
            out = await graph.approve(task_id)
            await send_telegram_message(chat, prefix + out["reply"])
            return
        if not text or any(w in low for w in HELP_WORDS):
            await send_telegram_message(chat, HELP_V2)
            return
        out = await graph.handle_text(text, source="voice" if heard else "text")
    except Exception as exc:  # noqa: BLE001 — Михаил должен получить ответ
        logger.exception("ассистент: команда упала: {}", exc)
        await send_telegram_message(chat, prefix + "Не получилось — ошибка у меня, посмотрю журнал.")
        return
    await _send_plan(chat, out, prefix)
    if not out["approval"]:   # планы с кнопками — только текстом (этап 4)
        from backend.services.assistant_voice import maybe_send_voice
        try:
            await maybe_send_voice(chat, out["task_id"], out["reply"])
        except Exception as exc:  # noqa: BLE001 — текст уже ушёл, голос — добавка
            logger.warning("ассистент: голос не ушёл: {}", exc)


async def handle_assistant_callback(cb: dict) -> None:
    """Кнопки «✅ Утверждаю» / «✖️ Отмена» под планом. Только из чата Михаила."""
    from_id = str((cb.get("from") or {}).get("id") or "")
    msg_chat = str(((cb.get("message") or {}).get("chat") or {}).get("id") or "")
    if not is_mikhail(from_id, msg_chat):
        logger.warning("ассистент: кнопка не из чата Михаила ({})", from_id)
        await _answer_callback(cb.get("id", ""), "Нет доступа")
        return
    admin = admin_chat()
    parts = (cb.get("data") or "").split(":")
    if len(parts) == 4 and parts[1] == "nf" and parts[3].isdigit():
        await _niche_button(cb, admin, parts[2], int(parts[3]))
        return
    if len(parts) != 3 or parts[1] not in ("ok", "no"):
        await _answer_callback(cb.get("id", ""), "Кнопка устарела")
        return
    if parts[1] == "no":
        await _answer_callback(cb.get("id", ""), graph.cancel(parts[2]))
        return
    await _answer_callback(cb.get("id", ""), "Запускаю")
    try:
        out = await graph.approve(parts[2])
    except Exception as exc:  # noqa: BLE001
        logger.exception("ассистент: утверждение упало: {}", exc)
        out = {"reply": "Не получилось — ошибка у меня, посмотрю журнал."}
    await send_telegram_message(admin, out["reply"])


async def _niche_button(cb: dict, chat: str, job_id: str, index: int) -> None:
    """Кнопка «🔎 ниша» из анализа: план поиска в 2ГИС с ценой и разбором 3 найденных — запуск
    только после «утверждаю»."""
    try:
        found = niche_from_job(job_id, index)
    except ValueError:
        found = None
    if found is None:
        await _answer_callback(cb.get("id", ""), "Кнопка устарела")
        return
    query, cities = found
    await _answer_callback(cb.get("id", ""), "Считаю цену поиска")
    try:
        # 16.11 Михаил: «разбор по нише» — найти и сразу отдать 3 новые карточки на разбор.
        out = await graph.handle_intent("find_companies", {"niche": query, "cities": cities, "count": 30,
                                                           "only_site": True, "research_after": 3},
                                        raw_text=f"кнопка ниши: {query}")
    except Exception as exc:  # noqa: BLE001
        logger.exception("ассистент: кнопка ниши упала: {}", exc)
        await send_telegram_message(chat, "Не получилось — ошибка у меня, посмотрю журнал.")
        return
    await _send_plan(chat, out)


async def handle_exchange_callback(cb: dict) -> None:
    """«✍️ Отклик» под заказом биржи: черновик Sonnet (платный вызов — по кнопке Михаила)."""
    from_id = str((cb.get("from") or {}).get("id") or "")
    msg_chat = str(((cb.get("message") or {}).get("chat") or {}).get("id") or "")
    if not is_mikhail(from_id, msg_chat):
        logger.warning("биржи: кнопка не из чата Михаила ({})", from_id)
        await _answer_callback(cb.get("id", ""), "Нет доступа")
        return
    admin = admin_chat()
    parts = (cb.get("data") or "").split(":", 2)
    if len(parts) != 3 or parts[1] != "d" or not parts[2]:
        await _answer_callback(cb.get("id", ""), "Кнопка устарела")
        return
    from backend.services.exchange_watch import make_draft
    await _answer_callback(cb.get("id", ""), "Пишу отклик, 15–30 секунд…")
    try:
        await make_draft(parts[2], chat=admin)
    except Exception as exc:  # noqa: BLE001
        logger.exception("биржи: отклик упал: {}", exc)
        await send_telegram_message(admin, "Не получилось — ошибка у меня, посмотрю журнал.")
