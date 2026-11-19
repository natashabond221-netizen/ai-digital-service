"""Директ Instagram, этап 2 (спека docs/superpowers/specs/2026-11-19-instagram-direct-design.md).

Раз в минуту — новые сообщения через MCP `aids-instagram`:
- «АССИСТЕНТ» первым сообщением → утверждённое приветствие сразу (`ig_dm_greet`);
- любое другое сообщение клиента → ТЗ по боли и черновик ответа (Haiku) → проверка (код + Haiku,
  до 2 исправлений — урок откликов Kwork «не по ТЗ») → Михаилу с кнопками «✅ Отправить / ✖️ Пропустить»;
  правка — ответом на сообщение. Клиенту уходит только после кнопки (`ig_dm_send` берёт approved);
- клиент назвал время → «📞 Лид готов к созвону», напоминание за 15 минут.
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from loguru import logger
from sqlalchemy import select

import backend.db.session as session_module
from backend.core.settings import settings
from backend.db.models import IgDmCursor, IgDmDraft, IgDmThread
from backend.mcp import instagram as mcp_ig
from backend.mcp.instagram import GREETING, aware  # noqa: F401 — GREETING читают тесты и бот
from backend.services.prospect_telegram import _answer_callback
from backend.services.tg_topics import is_mikhail, work_chat

MSK = ZoneInfo("Europe/Moscow")
INTERVAL_S = 60
REPLY_MAX = 900            # лимит Instagram 1000, с запасом (модели просим до 700)
SEND_MAX = 1000
FIXES = 2
REMIND_BEFORE = timedelta(minutes=15)
KEYWORD_RE = re.compile(r"^\W*(ассистент|асистент|assistant)\W*$", re.IGNORECASE)  # сообщение целиком
PRICE_RE = re.compile(r"₽|\d[\d\s]*\s?(руб|тыс)", re.IGNORECASE)
TAG_RE = re.compile(r"\bigdm ([0-9a-f]{8})\b")
TZ_KEYS = ("business", "pain", "take", "need", "questions", "package")
WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
KNOWLEDGE = Path(__file__).resolve().parents[1] / "config" / "consultant" / "ai_digital_service.yaml"

COMPOSE_SYSTEM = """Ты пишешь в директ Instagram ОТ ЛИЦА Михаила Горбунова — от первого лица, мужской род («я», «записал», «покажу»). Михаил делает ИИ-ассистентов и автоматизацию для бизнеса (AI Digital Service). Клиент пришёл с рилса или карусели и пишет в директ — других контактов он не оставлял, разговор идёт только здесь. Цель переписки — понять рутину клиента и договориться о созвоне на 15 минут.

Сделай две вещи:
1) ТЗ для Михаила (клиент его не увидит): бизнес и ниша; боль — цитатой словами клиента; что забираем на ассистента (2–4 пункта); что нужно от клиента (доступы, данные); вопросы на созвон; подходящий пакет из сведений ниже (с ценой — это для Михаила).
2) Ответ клиенту в директ:
- на «вы», живо, без канцелярита; 1 смайлик максимум; до 700 знаков;
- если клиент уже назвал бизнес и что отнимает время: коротко перескажи его рутину его словами, дай 2–3 конкретных «что ассистент делал бы у вас» и ОБЯЗАТЕЛЬНО предложи созвон на 15 минут с 2 вариантами времени — будни, 08:00–19:00 МСК, можно сегодня, но не раньше чем через час от текущего времени. Уточняющие вопросы оставь на созвон;
- если клиент ещё не назвал бизнес или рутину — одним вопросом спроси именно это, созвон пока не предлагай, а "tz" верни null (ТЗ из ничего не сочиняй);
- если клиент сам назвал или принял время — подтверди его («записал, созвонимся …») и укажи в call_at;
- ЦЕН НЕ НАЗЫВАЙ, даже если спрашивает: вежливо ответь, что стоимость обсуждаем при утверждении коммерческого предложения по техническому заданию;
- не пиши «Михаил свяжется», «по контакту, который вы оставили» — ты и есть Михаил, а связь здесь, в директе;
- ничего не выдумывай: ни кейсов, ни цифр, ни сроков, ни функций, которых нет в сведениях ниже.

Ответ строго JSON, без пояснений вокруг:
{"tz": {"business": "...", "pain": "...", "take": ["..."], "need": ["..."], "questions": ["..."], "package": "..."} или null,
 "reply": "текст клиенту",
 "call_at": "2026-11-20T14:00:00+03:00" или null — только если клиент сам назвал/принял время}

Сведения о компании (только из них):
"""

CHECK_SYSTEM = """Ты проверяешь ответ в директ Instagram перед отправкой клиенту. Замечание пиши ТОЛЬКО если нарушен пункт чек-листа; стиль, формулировки и мелочи не трогай. Если всё в порядке — ok: true и пустой список.
1. Ответ опирается на слова клиента: если клиент назвал бизнес и рутину — они пересказаны; если не назвал — ответ спрашивает об этом.
2. Если бизнес и рутина известны и клиент ещё не назвал время — ответ предлагает созвон с 2 вариантами времени.
3. ТЗ (если есть) не выдумано сверх слов клиента; нет ТЗ, пока клиент не рассказал о бизнесе, — это правильно.
4. В ответе НЕТ цен — это правильно: цены клиенту не называем, стоимость обсуждаем при утверждении КП по ТЗ. Не требуй цену.
5. Нет выдуманных кейсов, цифр, сроков и функций сверх сведений о компании.
6. Ответ от первого лица Михаила в мужском роде; нет «Михаил свяжется» и «контакт, который вы оставили».
Ответ строго JSON: {"ok": true|false, "issues": ["что нарушено — коротко"]}

Сведения о компании:
"""


def knowledge() -> str:
    """О компании, услуги и работы из знаний бота сайта — без его правил общения (там «контакт из начала
    чата» и вилки цен, в директе это неверно)."""
    data = yaml.safe_load(KNOWLEDGE.read_text(encoding="utf-8"))["knowledge"]
    lines = [data.get("about", "")]
    lines += [f"- {p['name']}: {p['pain']} → {p['value']}" for p in data.get("products", [])]
    lines += [f"- Работа «{c['name']}» ({c['status']}): {c['desc']}" for c in data.get("cases", [])]
    return "\n".join(lines)


def utcnow() -> datetime:
    """Текущее время (точка подмены в тестах)."""
    return datetime.now(timezone.utc)


def admin_chat() -> str:
    """Рабочий чат Михаила (группа с темами или личный)."""
    return work_chat()


async def notify(text: str, buttons: list[list[dict]] | None = None) -> bool:
    """Сообщение Михаилу ботом Студии (точка подмены в тестах)."""
    from backend.services.assistant_bot import notify_mikhail
    return await notify_mikhail(text[:4000], buttons, topic="instagram")


def _router() -> Any:
    from backend.core.llm_router import LLMRouter
    return LLMRouter()


def fmt_when(at: datetime) -> str:
    """«пт 20.11 14:00 МСК»."""
    local = at.astimezone(MSK)
    return f"{WEEKDAYS[local.weekday()]} {local:%d.%m %H:%M} МСК"


# --- проход ------------------------------------------------------------------------------------

async def run_once(now: datetime | None = None, router: Any = None) -> dict[str, int]:
    """Один проход: напоминания о созвонах, новые сообщения → приветствие или черновик.

    Первый проход только ставит отметку — старые переписки не трогаем. Сбой переписки не двигает
    отметку: на следующем проходе она обработается снова (дубли отсекает last_seen_id).

    Returns:
        {greeted, drafts, reminders}
    """
    now = now or utcnow()
    out = {"greeted": 0, "drafts": 0, "reminders": 0}
    out["reminders"] = await _remind(now)
    with session_module.SessionLocal() as db:
        cursor = db.get(IgDmCursor, 1)
        if cursor is None:
            db.add(IgDmCursor(id=1, since=now))
            db.commit()
            logger.info("директ: первый проход — отметка {}", now)
            return out
        since = aware(cursor.since)
    try:
        data = await mcp_ig.call_tool("ig_dm_threads", {"since": since.isoformat()})
    except mcp_ig.ToolFailed as exc:
        logger.warning("директ: переписки не получены: {}", exc)
        return out
    router = router or _router()
    newest, failed = since, False
    for t in sorted(data["threads"], key=lambda x: x["updated_time"]):
        try:
            kind = await _thread(t, data["our_id"], since, now, router)
        except Exception as exc:  # noqa: BLE001 — одна переписка не роняет проход
            logger.warning("директ: переписка {} не обработана: {}", t["id"][:12], exc)
            if await _refused(t, data["our_id"], exc):
                kind = None       # Meta отказала — повтор не поможет, Михаил уже знает
            else:
                failed = True
                continue
        if kind:
            out[kind] += 1
        newest = max(newest, datetime.fromisoformat(t["updated_time"]))
    if not failed and newest > since:
        with session_module.SessionLocal() as db:
            db.get(IgDmCursor, 1).since = newest
            db.commit()
    return out


async def _thread(t: dict, our_id: str, since: datetime, now: datetime, router: Any) -> str | None:
    """Одна обновлённая переписка. Returns: «greeted», «drafts» или None."""
    msgs = [{**m, "created_time": datetime.fromisoformat(m["created_time"])} for m in t["messages"]]
    client = next((m for m in msgs if m["from_id"] != our_id), None)
    if client is None:
        return None
    conv = t["id"]
    with session_module.SessionLocal() as db:
        th = db.get(IgDmThread, conv)
        if th is None:
            th = IgDmThread(conversation_id=conv, igsid=client["from_id"], username=client["username"] or "",
                            stage="new", we_wrote=any(m["from_id"] == our_id for m in msgs))
            db.add(th)
            db.commit()
        seen = th.last_seen_id
    ids = [m["id"] for m in msgs]
    fresh = msgs[ids.index(seen) + 1:] if seen in ids else [m for m in msgs if m["created_time"] > since]
    if not fresh:
        return None
    last = msgs[-1]
    if last["from_id"] == our_id:
        # Последнее слово наше: Михаил ответил с телефона или ушло наше — ждущий черновик не нужен.
        _close_pending(conv, "skipped")
        _seen(conv, last["id"])
        return None
    incoming = [m for m in fresh if m["from_id"] != our_id]
    with session_module.SessionLocal() as db:
        th = db.get(IgDmThread, conv)
        # 19.11: «мы ещё не писали» не годится — у живых клиентов бывает история (пересланный пост).
        greet = th.greeted_at is None
        username, stage = th.username, th.stage
    if greet and any(KEYWORD_RE.search(m["text"]) for m in incoming):
        await mcp_ig.call_tool("ig_dm_greet", {"conversation_id": conv})
        await notify(f"🤖 @{username} написал «АССИСТЕНТ» — приветствие отправлено.")
        _seen(conv, last["id"])
        return "greeted"
    said = "\n".join(m["text"] for m in incoming)[:800]
    what = "готовлю ТЗ и ответ" if stage == "greeted" else "готовлю ответ"
    await notify(f"📩 @{username} {'ответил' if stage == 'greeted' else 'написал'}:\n«{said}»\n\n{what}…")
    await _draft(conv, msgs, our_id, last, said, now, router)
    _seen(conv, last["id"])
    return "drafts"


_warned: set[str] = set()   # о каком сообщении Михаил уже знает (сбой, который повторится)


async def _refused(t: dict, our_id: str, exc: Exception) -> bool:
    """Сбой обработки → Михаилу один раз на сообщение. Отказ Meta (Graph 400) → помечаем прочитанным.

    19.11: отказ «вне окна» повторялся каждую минуту, а Михаил ничего не знал.

    Returns:
        True — повторять не нужно (Meta отказала, переписка помечена прочитанной).
    """
    last = t["messages"][-1] if t["messages"] else None
    if last is None:
        return False
    client = next((m for m in reversed(t["messages"]) if m["from_id"] != our_id), None)
    refused = "Graph API 400" in str(exc)
    key = f"{t['id']}:{last['id']}"
    if key not in _warned:
        _warned.add(key)
        who = f"@{client['username']}" if client else "клиенту"
        said = f"\n\nКлиент: «{client['text'][:500]}»" if client else ""
        tail = "Ответьте вручную в приложении Instagram." if refused else "Попробую снова через минуту."
        await notify(f"⚠ Директ: не смог ответить {who} — {str(exc)[:300]}{said}\n\n{tail}")
    if refused:
        with session_module.SessionLocal() as db:
            if db.get(IgDmThread, t["id"]) is not None:
                _seen(t["id"], last["id"])
    return refused


def _seen(conv: str, msg_id: str) -> None:
    with session_module.SessionLocal() as db:
        th = db.get(IgDmThread, conv)
        th.last_seen_id, th.updated_at = msg_id, utcnow()
        db.commit()


def _close_pending(conv: str, status: str) -> None:
    """Ждущие решения черновики переписки → status (skipped / superseded)."""
    with session_module.SessionLocal() as db:
        for d in db.scalars(select(IgDmDraft).where(IgDmDraft.conversation_id == conv,
                                                    IgDmDraft.status.in_(("draft", "failed")))):
            d.status = status
        db.commit()


# --- черновик и проверка ---------------------------------------------------------------------

def _parse(raw: str) -> dict:
    """JSON из ответа модели (бывает обёрнут в ```)."""
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("модель ответила не JSON")
    return json.loads(raw[start:end + 1])


def code_issues(reply: str, tz: Any) -> list[str]:
    """Проверки, которые надёжнее сделать кодом: длина, цена, полнота ТЗ."""
    issues = []
    if not reply.strip():
        issues.append("пустой ответ клиенту")
    if len(reply) > REPLY_MAX:
        issues.append(f"ответ длиннее {REPLY_MAX} знаков — сократи")
    if PRICE_RE.search(reply):
        issues.append("в ответе клиенту цена — цену не называем: стоимость обсуждаем при утверждении КП по ТЗ")
    missing = [k for k in TZ_KEYS if not tz.get(k)] if isinstance(tz, dict) else []   # null — клиент ещё молчит о бизнесе
    if missing:
        issues.append("ТЗ не заполнено: " + ", ".join(missing))
    return issues


def _history(msgs: list[dict], our_id: str) -> str:
    return "\n".join(f"{'Михаил' if m['from_id'] == our_id else 'Клиент'} "
                     f"({m['created_time'].astimezone(MSK):%d.%m %H:%M}): {m['text']}" for m in msgs[-20:])


async def _draft(conv: str, msgs: list[dict], our_id: str, last: dict, said: str, now: datetime,
                 router: Any) -> None:
    """ТЗ + ответ (Haiku) → проверка → до 2 исправлений → черновик в базу и Михаилу с кнопками."""
    with session_module.SessionLocal() as db:
        th = db.get(IgDmThread, conv)
        old_tz, username = th.tz, th.username
    system = COMPOSE_SYSTEM + knowledge()
    prompt = (f"Сейчас: {fmt_when(now)}\nПереписка (старые сверху):\n{_history(msgs, our_id)}\n\n"
              f"ТЗ, собранное раньше: {json.dumps(old_tz, ensure_ascii=False) if old_tz else 'нет'}")
    steps: list[dict[str, Any]] = [{"input": prompt[-3000:]}]
    issues: list[str] = []
    out: dict = {}
    for attempt in range(FIXES + 1):
        ask = prompt if attempt == 0 else (
            f"{prompt}\n\nТвой прошлый вариант:\n{json.dumps(out, ensure_ascii=False)}\n\n"
            "Замечания проверки — исправь все:\n- " + "\n- ".join(issues))
        out = _parse(await router.acomplete(prompt=ask, task_type="assistant", max_tokens=1500,
                                            system_prompt=system, raise_on_exhausted=True,
                                            metadata={"task": "ig_dm_draft"}))
        steps.append({"model": "compose", "attempt": attempt, "output": out})
        issues = code_issues(str(out.get("reply") or ""), out.get("tz"))
        if not issues:
            verdict = _parse(await router.acomplete(
                prompt=f"Клиент написал:\n{_history(msgs, our_id)}\n\nТЗ: {json.dumps(out.get('tz'), ensure_ascii=False)}"
                       f"\n\nОтвет клиенту:\n{out.get('reply')}",
                task_type="assistant", max_tokens=500, raise_on_exhausted=True,
                system_prompt=CHECK_SYSTEM + knowledge(),
                metadata={"task": "ig_dm_check"}))
            steps.append({"model": "check", "attempt": attempt, "output": verdict})
            issues = [] if verdict.get("ok") else [str(i) for i in verdict.get("issues") or ["проверка не пройдена"]]
        if not issues:
            break
    reply = str(out.get("reply") or "")[:SEND_MAX]
    tz = out.get("tz") if isinstance(out.get("tz"), dict) else old_tz
    call_at = _call_at(out.get("call_at"), now)
    with session_module.SessionLocal() as db:
        d = IgDmDraft(conversation_id=conv, last_in_id=last["id"], last_in_at=last["created_time"],
                      incoming=said, draft=reply, check=issues, steps=steps, status="draft")
        db.add(d)
        th = db.get(IgDmThread, conv)
        th.tz = tz
        if call_at:
            th.stage, th.call_at, th.call_reminded = "call_booked", call_at, False
        elif th.stage in ("new", "greeted"):
            th.stage = "answered"
        db.commit()
        draft_id = str(d.id)
        for old in db.scalars(select(IgDmDraft).where(IgDmDraft.conversation_id == conv, IgDmDraft.id != d.id,
                                                      IgDmDraft.status.in_(("draft", "failed")))):
            old.status = "superseded"   # клиент дописал — старый черновик не нужен
        db.commit()
    if call_at:
        await notify(f"📞 Лид готов к созвону: @{username}\nКогда: {fmt_when(call_at)}\n"
                     f"Бизнес: {(tz or {}).get('business', '—')}\nБоль: {(tz or {}).get('pain', '—')}\n\n"
                     "Подтверждение клиенту — в черновике ниже, отправьте кнопкой.")
    await send_preview(draft_id)


def _call_at(raw: Any, now: datetime) -> datetime | None:
    """Время созвона от модели: только будущее и только с зоной."""
    if not raw:
        return None
    try:
        at = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    at = at if at.tzinfo else at.replace(tzinfo=MSK)
    return at.astimezone(timezone.utc) if at > now else None


def preview_text(d: IgDmDraft, th: IgDmThread) -> str:
    """Сообщение Михаилу: что написал клиент, ТЗ, ответ, замечания проверки, метка для правки."""
    tz = th.tz or {}

    def items(v: Any) -> str:
        return "\n".join(f"  • {x}" for x in v) if isinstance(v, list) else f"  {v}"
    tz_text = (f"Бизнес: {tz.get('business', '—')}\nБоль: {tz.get('pain', '—')}\n"
               f"Что забираем:\n{items(tz.get('take', '—'))}\nНужно от клиента:\n{items(tz.get('need', '—'))}\n"
               f"Вопросы на созвон:\n{items(tz.get('questions', '—'))}\nПакет: {tz.get('package', '—')}") if tz else \
        "будет, когда клиент расскажет о бизнесе"
    warn = f"\n\n⚠ проверка: {'; '.join(d.check)}" if d.check else ""
    return (f"💬 @{th.username} — ответ на согласование (igdm {str(d.id)[:8]})\n\n"
            f"Клиент: «{d.incoming[:600]}»\n\n📋 ТЗ:\n{tz_text}\n\n✉️ Ответ клиенту:\n{d.draft}{warn}\n\n"
            "Поправить — ответьте на это сообщение новым текстом ответа.")


def _buttons(draft_id: str, retry: bool = False, kp: bool = False) -> list[list[dict]]:
    first = "🔁 Ещё раз" if retry else "✅ Отправить"
    rows = [[{"text": first, "callback_data": f"igdm:ok:{draft_id}"},
             {"text": "✖️ Пропустить", "callback_data": f"igdm:no:{draft_id}"}]]
    if kp:   # КП по ТЗ после созвона (спека 2026-11-19-instagram-kp-design.md) — только когда ТЗ есть
        rows.append([{"text": "📄 КП по ТЗ", "callback_data": f"igkp:ask:{draft_id}"}])
    return rows


async def send_preview(draft_id: str) -> bool:
    """Черновик Михаилу с кнопками."""
    with session_module.SessionLocal() as db:
        d = db.get(IgDmDraft, uuid.UUID(draft_id))
        th = db.get(IgDmThread, d.conversation_id)
        text, has_tz = preview_text(d, th), bool(th.tz)
    return await notify(text, _buttons(draft_id, kp=has_tz))


# --- кнопки и правка -------------------------------------------------------------------------

def _set_status(draft_id: str, allowed: tuple[str, ...], new: str) -> str | None:
    """Меняет статус, если черновик в одном из allowed. Returns: логин клиента или None."""
    with session_module.SessionLocal() as db:
        d = db.get(IgDmDraft, uuid.UUID(draft_id))
        if d is None or d.status not in allowed:
            return None
        d.status = new
        db.commit()
        return db.get(IgDmThread, d.conversation_id).username


async def handle_callback(cb: dict) -> None:
    """Кнопки igdm:ok / igdm:no под черновиком. Только из чата Михаила."""
    from_id = str((cb.get("from") or {}).get("id") or "")
    msg_chat = str(((cb.get("message") or {}).get("chat") or {}).get("id") or "")
    if not is_mikhail(from_id, msg_chat):
        logger.warning("директ: кнопка не из чата Михаила ({})", from_id)
        await _answer_callback(cb.get("id", ""), "Нет доступа")
        return
    parts = (cb.get("data") or "").split(":")
    try:
        if len(parts) != 3 or parts[1] not in ("ok", "no"):
            raise ValueError
        draft_id = str(uuid.UUID(parts[2]))
    except ValueError:
        await _answer_callback(cb.get("id", ""), "Кнопка устарела")
        return
    if parts[1] == "no":
        done = _set_status(draft_id, ("draft", "failed"), "skipped")
        await _answer_callback(cb.get("id", ""), "Пропустил" if done is not None else "Уже не ждёт решения")
        return
    username = _set_status(draft_id, ("draft", "failed"), "approved")
    if username is None:
        await _answer_callback(cb.get("id", ""), "Уже отправлено или снято")
        await notify(f"ℹ️ Этот ответ (igdm {draft_id[:8]}) уже не ждёт решения: {_status_ru(draft_id)}.")
        return
    await _answer_callback(cb.get("id", ""), "Отправляю")
    try:
        await mcp_ig.call_tool("ig_dm_send", {"draft_id": draft_id})
    except mcp_ig.ToolFailed as exc:
        expired = "24" in str(exc)
        await notify(f"❌ Не отправлено @{username}: {exc}", None if expired else _buttons(draft_id, retry=True))
        return
    await notify(f"✅ Отправлено @{username}.")


STATUS_RU = {"sent": "уже отправлен", "sending": "отправляется", "approved": "отправляется",
             "skipped": "пропущен — вы ответили сами или нажали «Пропустить»",
             "superseded": "клиент дописал, ниже новый черновик", "expired": "окно Meta 24 ч закрыто"}


def _status_ru(draft_id: str) -> str:
    with session_module.SessionLocal() as db:
        d = db.get(IgDmDraft, uuid.UUID(draft_id))
        return STATUS_RU.get(d.status, d.status) if d else "не найден"


async def handle_reply(msg: dict) -> bool:
    """Ответ Михаила на черновик новым текстом = новый черновик. True — сообщение было наше."""
    replied = (msg.get("reply_to_message") or {}).get("text") or ""
    m = TAG_RE.search(replied) if replied.startswith("💬") else None
    text = (msg.get("text") or "").strip()
    if not m or not text or not is_mikhail((msg.get("from") or {}).get("id"), (msg.get("chat") or {}).get("id")):
        return False
    if len(text) > SEND_MAX:
        await notify(f"Текст длиннее {SEND_MAX} знаков — Instagram его не примет. Сократите и пришлите ещё раз.")
        return True
    with session_module.SessionLocal() as db:
        d = next((x for x in db.scalars(select(IgDmDraft).where(IgDmDraft.status.in_(("draft", "failed"))))
                  if str(x.id).startswith(m.group(1))), None)
        if d is None:
            await notify("Этот ответ уже отправлен или снят — текст не меняю.")
            return True
        d.draft, d.edited, d.check = text, True, []
        db.commit()
        draft_id = str(d.id)
    await notify("✏️ Текст ответа обновил:")
    await send_preview(draft_id)
    return True


# --- напоминания и цикл ----------------------------------------------------------------------

async def _remind(now: datetime) -> int:
    """За 15 минут до созвона — напоминание Михаилу, один раз."""
    sent = 0
    with session_module.SessionLocal() as db:
        rows = db.scalars(select(IgDmThread).where(IgDmThread.call_at.is_not(None),
                                                   IgDmThread.call_reminded.is_(False))).all()
        for th in rows:
            at = aware(th.call_at)
            if not (at - REMIND_BEFORE <= now < at + timedelta(hours=1)):
                continue
            mins = max(0, int((at - now).total_seconds() // 60))
            tz = th.tz or {}
            await notify(f"📞 Через {mins} мин созвон с @{th.username} ({fmt_when(at)})\n"
                         f"Бизнес: {tz.get('business', '—')}\nБоль: {tz.get('pain', '—')}")
            th.call_reminded = True
            db.commit()
            sent += 1
    return sent


async def direct_loop() -> None:
    """Раз в минуту проход по директу. Только в процессе с замком и при включённом флаге."""
    from backend.core.single_process import lock_for
    if not settings.ig_direct_enabled:
        return
    # Замок держим в переменной всю жизнь цикла: выброшенный объект закрывает файл и отпускает
    # замок — 19.11 так цикл шёл во всех 4 процессах (четыре «📩», черновик снимал сам себя).
    lock = lock_for("ig_direct")
    if lock is None:
        return
    logger.info("директ: цикл в этом процессе")
    while True:
        try:
            await run_once()
        except Exception as exc:  # noqa: BLE001 — сбой прохода не роняет цикл
            logger.warning("директ: проход упал: {}", exc)
        await asyncio.sleep(INTERVAL_S)
