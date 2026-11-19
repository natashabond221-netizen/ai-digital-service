"""КП по ТЗ после созвона → ссылка клиенту в директ (спека docs/superpowers/specs/2026-11-19-instagram-kp-design.md).

Кнопка «📄 КП по ТЗ» под черновиком директа → Михаил отвечает правками по итогам созвона (текстом
или голосом) → Sonnet пишет поля КП из ТЗ, слов клиента, правок и прайса → проверка кодом (цены
только из прайса) и Haiku, до 2 исправлений → КП по ссылке api…/kp/<токен> → Михаилу превью с
«✅ Отправить в директ». Клиенту уходит только после кнопки (`ig_dm_send` берёт approved).
"""
from __future__ import annotations

import json
import re
import secrets
import uuid
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from loguru import logger
from sqlalchemy import select

import backend.db.session as session_module
from backend.core.settings import settings
from backend.db.models import IgDmDraft, IgDmThread
from backend.mcp import instagram as mcp_ig
from backend.services import ig_direct
from backend.services.tg_topics import is_mikhail

TAG_RE = re.compile(r"\bigkp ([0-9a-f]{8})\b")
NO_NOTES = re.compile(r"^\s*без\s+правок\W*$", re.IGNORECASE)
NUM_RE = re.compile(r"\d[\d\s]*\d|\d")
DM_MAX = 600
FIXES = 2
KP_KEYS = ("title", "lead", "task", "result", "stages", "includes", "why", "measure", "price", "price_note",
           "need", "next_step", "dm_text")
_env = Environment(loader=FileSystemLoader(str(Path(__file__).resolve().parents[1] / "templates")),
                   autoescape=select_autoescape(["html"]))

KP_SYSTEM = """Ты готовишь коммерческое предложение (КП) от Михаила Горбунова (AI Digital Service) клиенту из директа Instagram — после созвона. Основа: ТЗ, слова клиента и правки Михаила по итогам созвона (правки главнее ТЗ). Цены и услуги — только из сведений о компании ниже.

Правила:
- пиши для владельца бизнеса, на «вы», просто, без канцелярита и без эмодзи;
- первый шаг — пилот: одна вещь, которую клиент быстро увидит в работе; если собираем под клиента — так и пиши честно;
- цена — «от N ₽» строго из сведений о компании для выбранной услуги; сопровождение — оттуда же; других цифр денег не пиши;
- ничего не выдумывай: ни кейсов, ни результатов в процентах, ни сроков, которых нет в сведениях или правках;
- task — цитата клиента своими словами клиента; stages — 2–4 шага «что делаем — что это вам даёт»;
- dm_text — короткое сообщение клиенту в директ от первого лица Михаила (мужской род), до 400 знаков, без цены, без ссылки (ссылку добавит система), с просьбой посмотреть КП и ответить, что поправить.

Ответ строго JSON:
{"title": "заголовок — решённая боль клиента", "lead": "1–2 фразы о первом шаге", "task": "...", "result": "...",
 "stages": ["..."], "includes": ["..."], "excludes": "...", "why": "...", "measure": "...",
 "price": "от 60 000 ₽", "price_note": "сопровождение ... или пусто", "need": ["..."],
 "next_step": "следующий шаг", "dm_text": "..."}

Сведения о компании:
"""

CHECK_SYSTEM = """Проверь КП перед отправкой клиенту. Замечание пиши ТОЛЬКО если нарушен пункт; стиль не трогай.
1. КП опирается на ТЗ, слова клиента и правки Михаила; правки учтены.
2. Услуги и цены только из сведений о компании; нет выдуманных кейсов, процентов, сроков.
3. Пилот назван честно, обещаний результата нет.
4. dm_text — от первого лица Михаила, без цены.
Ответ строго JSON: {"ok": true|false, "issues": ["коротко"]}

Сведения о компании:
"""


def _nums(text: str) -> set[int]:
    return {int(re.sub(r"\s", "", n)) for n in NUM_RE.findall(text or "")}


def allowed_prices() -> set[int]:
    """Все суммы из сведений о компании — в КП можно только их."""
    return {n for n in _nums(ig_direct.knowledge()) if n >= 1000}


def code_issues(kp: dict) -> list[str]:
    """Проверки кодом: поля на месте, цена только из прайса, сообщение клиенту короткое и без цены."""
    issues = [f"нет поля {k}" for k in KP_KEYS if not kp.get(k)]
    bad = {n for n in _nums(f"{kp.get('price', '')} {kp.get('price_note', '')}") if n >= 1000} - allowed_prices()
    if bad:
        issues.append("цены не из прайса: " + ", ".join(f"{n:,}".replace(",", " ") for n in sorted(bad)))
    dm = str(kp.get("dm_text") or "")
    if len(dm) > DM_MAX:
        issues.append(f"dm_text длиннее {DM_MAX} знаков")
    if ig_direct.PRICE_RE.search(dm):
        issues.append("в dm_text цена — цена только в самом КП")
    return issues


def kp_url(token: str) -> str:
    return f"{settings.api_base_url.rstrip('/')}/kp/{token}"


def render(token: str) -> str | None:
    """HTML КП по токену ссылки или None."""
    with session_module.SessionLocal() as db:
        th = db.scalars(select(IgDmThread).where(IgDmThread.kp_token == token)).first()
        if th is None or not th.kp:
            return None
        company = (th.tz or {}).get("business") or f"@{th.username}"
        return _env.get_template("ig_kp.html").render(kp=th.kp, company=company)


def _draft_thread(prefix_or_id: str) -> tuple[str, str] | None:
    """Черновик (по id или 8 знакам) → (conversation_id, username)."""
    with session_module.SessionLocal() as db:
        d = next((x for x in db.scalars(select(IgDmDraft)) if str(x.id).startswith(prefix_or_id)), None)
        if d is None:
            return None
        th = db.get(IgDmThread, d.conversation_id)
        return (th.conversation_id, th.username) if th else None


async def build(conv: str, notes: str, router: Any = None) -> None:
    """Пишет КП, сохраняет, присылает Михаилу превью с кнопками."""
    router = router or ig_direct._router()
    with session_module.SessionLocal() as db:
        th = db.get(IgDmThread, conv)
        tz, username = th.tz, th.username
        said = "\n".join(d.incoming for d in db.scalars(
            select(IgDmDraft).where(IgDmDraft.conversation_id == conv).order_by(IgDmDraft.created_at)))
    prompt = (f"ТЗ: {json.dumps(tz, ensure_ascii=False)}\n\nКлиент писал:\n{said[-3000:]}\n\n"
              f"Правки Михаила по итогам созвона: {notes or 'нет'}")
    know = ig_direct.knowledge()
    kp: dict = {}
    issues: list[str] = []
    for attempt in range(FIXES + 1):
        ask = prompt if attempt == 0 else (
            f"{prompt}\n\nТвой прошлый вариант:\n{json.dumps(kp, ensure_ascii=False)}\n\n"
            "Замечания — исправь все:\n- " + "\n- ".join(issues))
        kp = ig_direct._parse(await router.acomplete(prompt=ask, task_type="architect", max_tokens=3000,
                                                     system_prompt=KP_SYSTEM + know, raise_on_exhausted=True,
                                                     metadata={"task": "ig_kp"}))
        issues = code_issues(kp)
        if not issues:
            verdict = ig_direct._parse(await router.acomplete(
                prompt=f"{prompt}\n\nКП:\n{json.dumps(kp, ensure_ascii=False)}", task_type="assistant",
                max_tokens=500, system_prompt=CHECK_SYSTEM + know, raise_on_exhausted=True,
                metadata={"task": "ig_kp_check"}))
            issues = [] if verdict.get("ok") else [str(i) for i in verdict.get("issues") or ["проверка не пройдена"]]
        if not issues:
            break
    with session_module.SessionLocal() as db:
        th = db.get(IgDmThread, conv)
        th.kp, th.kp_notes, th.kp_at = kp, notes, ig_direct.utcnow()
        th.kp_token = th.kp_token or secrets.token_urlsafe(18)
        db.commit()
    logger.info("КП: собрано для {} ({} замечаний)", username, len(issues))
    await send_preview(conv, issues)


def _dm_text(kp: dict, token: str) -> str:
    return f"{str(kp.get('dm_text') or '').strip()}\n\n{kp_url(token)}"


async def send_preview(conv: str, issues: list[str] | None = None) -> None:
    with session_module.SessionLocal() as db:
        th = db.get(IgDmThread, conv)
        kp, token, username = th.kp or {}, th.kp_token, th.username
        latest = db.scalars(select(IgDmDraft).where(IgDmDraft.conversation_id == conv)
                            .order_by(IgDmDraft.created_at.desc())).first()
        did = str(latest.id) if latest else ""
        tag = did[:8]
    warn = f"\n\n⚠ проверка: {'; '.join(issues)}" if issues else ""
    await ig_direct.notify(
        f"🧾 КП для @{username} готово (igkp {tag})\n{kp_url(token)}\n\nЦена: {kp.get('price', '—')}"
        f"{(' · ' + kp['price_note']) if kp.get('price_note') else ''}\n\nСообщение клиенту:\n{_dm_text(kp, token)}"
        f"{warn}\n\nПравки — ответьте на это сообщение, КП пересоберётся по той же ссылке.",
        [[{"text": "✅ Отправить в директ", "callback_data": f"igkp:send:{did}"},
          {"text": "✖️ Не отправлять", "callback_data": f"igkp:no:{did}"}]])


async def handle_callback(cb: dict) -> None:
    """Кнопки igkp:ask / igkp:send / igkp:no. Только из чата Михаила."""
    from_id = str((cb.get("from") or {}).get("id") or "")
    msg_chat = str(((cb.get("message") or {}).get("chat") or {}).get("id") or "")
    if not is_mikhail(from_id, msg_chat):
        await ig_direct._answer_callback(cb.get("id", ""), "Нет доступа")
        return
    parts = (cb.get("data") or "").split(":")
    try:
        if len(parts) != 3 or parts[1] not in ("ask", "send", "no"):
            raise ValueError
        draft_id = str(uuid.UUID(parts[2]))
    except ValueError:
        await ig_direct._answer_callback(cb.get("id", ""), "Кнопка устарела")
        return
    found = _draft_thread(draft_id)
    if found is None:
        await ig_direct._answer_callback(cb.get("id", ""), "Переписка не найдена")
        return
    conv, username = found
    await ig_direct._answer_callback(cb.get("id", ""), "")
    if parts[1] == "ask":
        await ig_direct.notify(f"📄 КП для @{username} (igkp {draft_id[:8]})\n\nПравки по итогам созвона — ответьте "
                               "на это сообщение текстом или голосом: что берём, что убираем, сроки, пожелания. "
                               "Без правок — ответьте «без правок».")
    elif parts[1] == "no":
        await ig_direct.notify(f"КП для @{username} не отправляю. Ссылка остаётся рабочей.")
    else:
        await _send(conv, username)


async def _send(conv: str, username: str) -> None:
    """КП клиенту: черновик-сообщение со ссылкой → approved (кнопка уже нажата) → ig_dm_send."""
    with session_module.SessionLocal() as db:
        th = db.get(IgDmThread, conv)
        if not th.kp:
            await ig_direct.notify("КП ещё не собрано.")
            return
        last = db.scalars(select(IgDmDraft).where(IgDmDraft.conversation_id == conv)
                          .order_by(IgDmDraft.last_in_at.desc())).first()
        text = _dm_text(th.kp, th.kp_token)
        d = IgDmDraft(conversation_id=conv, last_in_id=f"kp:{th.kp_token}:{secrets.token_hex(4)}",
                      last_in_at=last.last_in_at, incoming="КП по ТЗ", draft=text, status="approved")
        db.add(d)
        db.commit()
        did = str(d.id)
    try:
        await mcp_ig.call_tool("ig_dm_send", {"draft_id": did})
    except mcp_ig.ToolFailed as exc:
        await ig_direct.notify(f"❌ КП не ушло @{username}: {exc}\n\nСкопируйте и отправьте в директ вручную:\n\n{text}")
        return
    await ig_direct.notify(f"✅ КП отправлено @{username}.")


async def handle_reply(msg: dict) -> bool:
    """Ответ Михаила на «📄 КП…» (правки после созвона) или на «🧾 КП готово» (доработка). True — наше."""
    replied = (msg.get("reply_to_message") or {}).get("text") or ""
    m = TAG_RE.search(replied) if replied[:1] in ("📄", "🧾") else None
    if not m or not is_mikhail((msg.get("from") or {}).get("id"), (msg.get("chat") or {}).get("id")):
        return False
    text = (msg.get("text") or "").strip()
    voice = (msg.get("voice") or msg.get("audio") or {}).get("file_id")
    if not text and voice:
        from backend.services.assistant_bot import transcribe_voice
        text = await transcribe_voice(voice) or ""
        if not text:
            await ig_direct.notify("Не расслышал голосовое — пришлите ещё раз или текстом.")
            return True
    if not text:
        return False
    found = _draft_thread(m.group(1))
    if found is None:
        await ig_direct.notify("Не нашёл эту переписку.")
        return True
    conv, username = found
    with session_module.SessionLocal() as db:
        old = db.get(IgDmThread, conv).kp_notes or ""
    notes = "" if NO_NOTES.match(text) else text
    if replied.startswith("🧾"):
        notes = f"{old}\n{text}".strip()
    await ig_direct.notify(f"✍️ Собираю КП для @{username}…")
    try:
        await build(conv, notes)
    except Exception as exc:  # noqa: BLE001 — Михаил должен узнать, что КП не собралось
        logger.warning("КП: {} не собрано: {}", username, exc)
        await ig_direct.notify(f"⚠ КП для @{username} не собрал: {exc}"[:500])
    return True
