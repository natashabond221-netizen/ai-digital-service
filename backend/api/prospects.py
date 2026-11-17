"""Разборы заказчиков: приём от скилла /b2b-kp, список для Inbox, выбор зацепок.

Префикс /leads/prospects — его уже закрывает basic auth nginx (location /leads),
прод-конфиг nginx не меняется. Схема: docs/superpowers/specs/2026-10-30-prospects-inbox-design.md.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.leads import get_db
from backend.channels.base import ChannelRecipient, SendStatus
from backend.channels.email_smtp import get_smtp_channel
from backend.core.settings import settings
from backend.db.models import Prospect, ProspectEvent, ProspectStatus
from backend.services import prospect_tracking
from backend.services.letter_check import check_letters

router = APIRouter(prefix="/leads/prospects", tags=["prospects"])


class ProspectIn(BaseModel):
    """Разбор от скилла. Ключ — source + source_id."""

    source: str = Field(max_length=32)
    source_id: str = Field(max_length=128)
    name: str = Field(max_length=512)
    city: str | None = None
    website: str | None = None
    email: str | None = None
    phone: str | None = None
    inn: str | None = Field(default=None, max_length=12)
    summary: str | None = None
    razbor: dict[str, Any] = Field(default_factory=dict)
    razbor_md: str | None = None


class ProspectOut(BaseModel):
    """Строка для списка во вкладке «Разборы»."""

    id: str
    source: str
    source_id: str
    name: str
    city: str | None
    website: str | None
    email: str | None
    status: str
    summary: str | None
    razbor: dict[str, Any]
    razbor_md: str | None
    choice: dict[str, Any] | None
    letters: dict[str, Any] | None
    track: str | None = None  # «Отправлено … → 👁 Открыто ≈ … → 🔗 Перешёл …»
    calls: list[dict[str, Any]] = []  # итоги звонков Михаила {at, outcome, remind_at}, новые сверху (этап 4)
    updated_at: datetime | None


class ChoiceIn(BaseModel):
    """Выбор Михаила: номера зацепок и код захода («А», «Б»)."""

    hooks: list[int] = Field(min_length=1)
    approach: str = Field(max_length=8)
    note: str | None = None


class LetterVariant(BaseModel):
    """Один вариант первого письма."""

    approach: str = Field(max_length=8)
    subject: str
    body: str


class MessengerIn(BaseModel):
    """Короткий текст для мессенджера и куда писать: whatsapp — номер, telegram/vk — ссылки."""

    text: str = Field(min_length=20, max_length=2000)
    channels: dict[str, str] = Field(default_factory=dict)


class LettersIn(BaseModel):
    """Письмо (варианты по заходам) и КП, написанные скиллом по выбору Михаила."""

    variants: list[LetterVariant] = Field(min_length=1)
    recommended: str | None = None
    kp_html: str | None = None
    messenger: MessengerIn | None = None

_CHANNEL_NAMES = {"whatsapp": "WhatsApp", "telegram": "Telegram", "vk": "ВК"}


def _messenger(p: Prospect, m: MessengerIn) -> dict[str, Any]:
    """Текст с трекинг-ссылками и ссылки «открыть чат». Метка письма — та же, что у почты."""
    p.track_token = p.track_token or prospect_tracking.new_token()
    text, links = prospect_tracking.tracked_text(m.text, p.track_token)
    opens: dict[str, str] = {}
    digits = re.sub(r"\D", "", m.channels.get("whatsapp", ""))
    if len(digits) == 11 and digits[0] == "8":
        digits = "7" + digits[1:]
    if len(digits) == 11:
        opens["whatsapp"] = f"https://wa.me/{digits}?text={quote(text)}"
    tg = re.fullmatch(r"https://t\.me/([A-Za-z0-9_]{4,})/?", m.channels.get("telegram", ""))
    if tg:  # t.me/<username>?text= — Telegram сам вставит текст в поле ввода
        opens["telegram"] = f"https://t.me/{tg.group(1)}?text={quote(text)}"
    vk = re.fullmatch(r"https://(?:m\.)?vk\.(?:com|ru)/([A-Za-z0-9_.]+)/?", m.channels.get("vk", ""))
    if vk:  # ВК вставлять текст не умеет; vk.me открывает сразу диалог с сообществом
        opens["vk"] = f"https://vk.me/{vk.group(1)}"
    elif m.channels.get("vk", "").startswith("https://"):
        opens["vk"] = m.channels["vk"]
    return {"text": m.text, "text_tracked": text, "links": links, "channels": m.channels, "open": opens}


def _out(p: Prospect, track: str | None = None, calls: list[dict[str, Any]] | None = None) -> ProspectOut:
    """Строка таблицы → ответ API."""
    return ProspectOut(
        id=str(p.id), source=p.source, source_id=p.source_id, name=p.name, city=p.city,
        website=p.website, email=p.email, status=p.status.value, summary=p.summary,
        razbor=p.razbor or {}, razbor_md=p.razbor_md, choice=p.choice, letters=p.letters,
        track=track, calls=calls or [], updated_at=p.updated_at,
    )


@router.post("", response_model=ProspectOut)
def upsert_prospect(body: ProspectIn, background: BackgroundTasks,
                    db: Session = Depends(get_db)) -> ProspectOut:
    """Принимает разбор; повторный разбор той же карточки обновляет строку.

    Args:
        body: Разбор от скилла.
        db: Сессия БД.

    Returns:
        Сохранённый разбор.
    """
    p = db.scalars(
        select(Prospect).where(Prospect.source == body.source, Prospect.source_id == body.source_id)
    ).first()
    created = p is None
    if p is None:
        p = Prospect(source=body.source, source_id=body.source_id, name=body.name)
        db.add(p)
    # Разбор компании из очереди Hunter — для Михаила это новый разбор.
    from_queue = p.status == ProspectStatus.QUEUED
    card = (p.razbor or {}).get("card")
    for field, value in body.model_dump(exclude={"source", "source_id"}).items():
        setattr(p, field, value)
    if p.razbor and p.razbor.get("hooks"):
        p.razbor = {**p.razbor, "hooks": [{**h, "n": n} for n, h in numbered_hooks(p.razbor)]}
    if from_queue:
        p.status = ProspectStatus.RESEARCHED
    if card and "card" not in (p.razbor or {}):
        p.razbor = {**(p.razbor or {}), "card": card}
    db.commit()
    db.refresh(p)
    logger.info("prospect сохранён: {}:{} {}", p.source, p.source_id, p.name)
    if created or from_queue:
        # Резюме с кнопками выбора — Михаилу в Telegram (повторный разбор не шлём).
        from backend.services.prospect_telegram import notify_new_prospect
        background.add_task(notify_new_prospect, p.id)
    return _out(p)


@router.get("")
def list_prospects(
    status: ProspectStatus | None = Query(default=None), db: Session = Depends(get_db)
) -> dict[str, list[ProspectOut]]:
    """Список разборов, новые сверху; фильтр по статусу; у отправленных — строка статуса письма."""
    q = select(Prospect).order_by(Prospect.updated_at.desc())
    if status is not None:
        q = q.where(Prospect.status == status)
    events: dict[uuid.UUID, list[tuple[str, datetime]]] = {}
    calls: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for pid, kind, at, detail in db.execute(select(ProspectEvent.prospect_id, ProspectEvent.kind, ProspectEvent.at,
                                                   ProspectEvent.detail)):
        events.setdefault(pid, []).append((kind, at))
        if kind == "call":
            calls.setdefault(pid, []).append({"at": at.isoformat(), "outcome": (detail or {}).get("outcome"),
                                              "remind_at": (detail or {}).get("remind_at")})
    items = []
    for p in db.scalars(q).all():
        track = prospect_tracking.status_line(events.get(p.id, []))
        channel = ((p.letters or {}).get("sent") or {}).get("channel")
        if track and channel in _CHANNEL_NAMES:
            track = track.replace("Отправлено", f"Отправлено в {_CHANNEL_NAMES[channel]}", 1)
        items.append(_out(p, track, sorted(calls.get(p.id, []), key=lambda c: c["at"], reverse=True)))
    return {"items": items}


@router.get("/letters")
def letters(date_from: date = Query(...), date_to: date = Query(...),
            db: Session = Depends(get_db)) -> dict[str, Any]:
    """Вкладка «✉️ Письма»: письма заказчикам за дни date_from…date_to включительно (МСК)."""
    start = datetime.combine(date_from, time(0), tzinfo=prospect_tracking.MSK)
    end = datetime.combine(date_to + timedelta(days=1), time(0), tzinfo=prospect_tracking.MSK)
    return prospect_tracking.letters_report(db, start, end)


@router.post("/{prospect_id}/research", response_model=ProspectOut)
def request_research(prospect_id: uuid.UUID, db: Session = Depends(get_db)) -> ProspectOut:
    """Кнопка «Разобрать»: Михаил отобрал карточку очереди Hunter — исполнитель возьмёт её.

    16.11: автоматический разбор очереди на паузе (в ней много карточек, которые Михаил не
    отбирал); отмеченные идут и на паузе. Пометка — `razbor.research_requested_at`.

    Raises:
        HTTPException: 404 — нет карточки; 409 — не в очереди; 422 — нет сайта.
    """
    p = db.get(Prospect, prospect_id)
    if p is None:
        raise HTTPException(status_code=404, detail="prospect_not_found")
    if p.status != ProspectStatus.QUEUED:
        raise HTTPException(status_code=409, detail="not_queued")
    if not p.website:
        raise HTTPException(status_code=422, detail="no_website")
    p.razbor = {**(p.razbor or {}), "research_requested_at": datetime.now(timezone.utc).isoformat()}
    db.commit()
    db.refresh(p)
    logger.info("prospect: разобрать по кнопке — {}", p.name)
    return _out(p)


@router.post("/{prospect_id}/choice", response_model=ProspectOut)
def choose(prospect_id: uuid.UUID, body: ChoiceIn, db: Session = Depends(get_db)) -> ProspectOut:
    """Фиксирует выбор зацепок и захода; дальше скилл пишет письмо и КП.

    Raises:
        HTTPException: 404 — нет разбора; 409 — письмо уже отправлено;
            422 — зацепки или захода нет в разборе.
    """
    p = db.get(Prospect, prospect_id)
    if p is None:
        raise HTTPException(status_code=404, detail="prospect_not_found")
    if (p.letters or {}).get("sent"):
        # Повторный выбор откатывал отправленное письмо в chosen (05.11, «Золотой мебельщик»).
        raise HTTPException(status_code=409, detail="already_sent")
    if not apply_choice(db, p, body.hooks, body.approach, body.note):
        raise HTTPException(status_code=422, detail="unknown_hook_or_approach")
    db.refresh(p)
    return _out(p)


def numbered_hooks(razbor: dict[str, Any] | None) -> list[tuple[int, dict[str, Any]]]:
    """Зацепки с номерами: свой «n», а если его нет — место в списке.

    16.11: исполнитель записал разбор «СВ-детейлинг» с зацепками без «n» — панель падала
    (KeyError), у бота не было кнопок выбора. Одно правило для приёма, панели, бота и выбора.
    """
    out = []
    for i, h in enumerate((razbor or {}).get("hooks") or []):
        if isinstance(h, dict):
            n = h.get("n")
            out.append((n if isinstance(n, int) else i + 1, h))
    return out


def apply_choice(db: Session, p: Prospect, hooks: list[int], approach: str,
                 note: str | None = None) -> bool:
    """Сохраняет выбор зацепок и захода — общий путь для панели и Telegram.

    Returns:
        False, если таких зацепок или захода в разборе нет (ничего не меняет).
    """
    known_hooks = {n for n, _ in numbered_hooks(p.razbor)}
    # 16.11 «СВ-детейлинг»: разбор без заходов — кнопка «Берём в работу» была мёртвой. Тогда заход «А».
    known_approaches = {a.get("code") for a in (p.razbor or {}).get("approaches", [])} or {"А"}
    if not hooks or not set(hooks) <= known_hooks or approach not in known_approaches:
        return False
    p.choice = {"hooks": hooks, "approach": approach, "note": note}
    p.status = ProspectStatus.CHOSEN
    db.commit()
    logger.info("prospect выбор: {} hooks={} approach={}", p.name, hooks, approach)
    return True


@router.put("/{prospect_id}/letters", response_model=ProspectOut)
def put_letters(prospect_id: uuid.UUID, body: LettersIn, db: Session = Depends(get_db)) -> ProspectOut:
    """Кладёт письмо и КП в карточку разбора; статус — drafted (ждёт «Отправить»).

    Raises:
        HTTPException: 404 — нет разбора; 409 — письмо уже отправлено.
    """
    p = db.get(Prospect, prospect_id)
    if p is None:
        raise HTTPException(status_code=404, detail="prospect_not_found")
    if (p.letters or {}).get("sent"):
        # Перезапись стёрла бы запись об отправке и ссылки трекинга.
        raise HTTPException(status_code=409, detail="already_sent")
    p.letters = body.model_dump(exclude={"messenger"})
    if body.messenger:
        p.letters["messenger"] = _messenger(p, body.messenger)
    # Проверка текста кодом (этап 1.5): через панель не блокирует — замечания видны Михаилу.
    found = check_letters(body.model_dump(), p.name)
    if found:
        p.letters["check"] = found
    p.status = ProspectStatus.DRAFTED
    db.commit()
    db.refresh(p)
    logger.info("prospect письмо: {} вариантов={}", p.name, len(body.variants))
    return _out(p)


class SendIn(BaseModel):
    """Что уходит заказчику: вариант письма (тему и текст можно поправить в панели)."""

    approach: str = Field(max_length=8)
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=20)


def _sent_today(db: Session, now: datetime | None = None) -> int:
    """Писем почтой с полуночи МСК — первых и дожимов (лимит общий, этап 3).

    18.11: было окно «последние 24 часа» и в счёт шли отметки «отправил в мессенджер» —
    после 2 писем за день панель отвечала daily_limit_10. Мессенджер отправляет Михаил
    со своего телефона, почтовый домен он не нагружает.
    """
    now = now or datetime.now(timezone.utc)
    day_start = now.astimezone(prospect_tracking.MSK).replace(hour=0, minute=0, second=0, microsecond=0)

    def today(at: str | None) -> bool:
        return bool(at) and datetime.fromisoformat(at) >= day_start

    n = 0
    for letters in db.scalars(select(Prospect.letters).where(Prospect.letters.is_not(None))):
        letters = letters or {}
        first = letters.get("sent") or {}
        n += not first.get("channel") and today(first.get("at"))
        n += today(((letters.get("followup") or {}).get("sent") or {}).get("at"))
    return n


@router.post("/{prospect_id}/send", response_model=ProspectOut)
async def send_letter(prospect_id: uuid.UUID, body: SendIn, db: Session = Depends(get_db)) -> ProspectOut:
    """Отправляет первое письмо заказчику — только по кнопке Михаила в панели.

    Почта — основной домен через SMTP (решение 03.11), Reply-To — ящик агента
    ответов: ответ заказчика придёт в Telegram. Не больше
    `prospect_daily_send_limit` писем в сутки. Без вложений: КП — после ответа.
    Ссылки в HTML — через трекинг-редирект, в конце картинка 1×1; чистая
    копия — себе (`prospect_copy_to`).

    Raises:
        HTTPException: 404 — нет разбора; 409 — нет почты или уже отправлено;
            422 — в тексте остался пропуск «[…]»; 429 — дневной лимит; 502 — почта не ушла.
    """
    p = db.get(Prospect, prospect_id)
    if p is None:
        raise HTTPException(status_code=404, detail="prospect_not_found")
    if not p.email:
        raise HTTPException(status_code=409, detail="no_email")
    if (p.letters or {}).get("sent"):
        raise HTTPException(status_code=409, detail="already_sent")
    gaps = re.findall(r"\[[^\]]{1,40}\]", body.subject + "\n" + body.body)
    if gaps:
        raise HTTPException(status_code=422, detail=f"Заполните пропуски: {', '.join(gaps)}")
    if _sent_today(db) >= settings.prospect_daily_send_limit:
        raise HTTPException(status_code=429, detail=f"daily_limit_{settings.prospect_daily_send_limit}")
    reply_to = settings.imap_user if settings.has_imap else None
    token = p.track_token or prospect_tracking.new_token()
    html, links = prospect_tracking.tracked_html(body.body, token)
    result = await get_smtp_channel().send(ChannelRecipient(name=p.name, email=p.email),
                                           body.subject, body.body, reply_to=reply_to,
                                           html_body=html, copy_to=settings.prospect_copy_to,
                                           from_name=settings.prospect_from_name)
    if result.status != SendStatus.SENT:
        logger.warning("prospect письмо не ушло: {} {}", p.name, result.error)
        raise HTTPException(status_code=502, detail=f"send_failed: {result.error}")
    p.letters = {**(p.letters or {}), "sent": {
        "at": datetime.now(timezone.utc).isoformat(), "to": p.email, "approach": body.approach,
        "subject": body.subject, "body": body.body, "reply_to": reply_to, "links": links,
        "copy_to": settings.prospect_copy_to}}
    p.status = ProspectStatus.SENT
    p.track_token = token
    db.commit()
    prospect_tracking.record(db, p.id, "sent")
    db.refresh(p)
    logger.info("prospect письмо отправлено: {} → {}", p.name, p.email)
    return _out(p)


class FollowupSendIn(BaseModel):
    """Дожим, который уходит (тему и текст можно поправить в панели)."""

    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=20)


@router.post("/{prospect_id}/send-followup", response_model=ProspectOut)
async def send_followup(prospect_id: uuid.UUID, body: FollowupSendIn, db: Session = Depends(get_db)) -> ProspectOut:
    """Отправляет дожим — второе письмо — только по кнопке Михаила в панели (этап 3).

    Тема «Re: <первая тема>» — письмо ложится в ту же ветку у заказчика. Тот же трекинг,
    общий дневной лимит с первыми письмами, одно второе письмо на компанию.

    Raises:
        HTTPException: 404 — нет разбора; 409 — нет первого письма, нет черновика дожима или
            дожим уже ушёл; 422 — пропуск «[…]»; 429 — дневной лимит; 502 — почта не ушла.
    """
    p = db.get(Prospect, prospect_id)
    if p is None:
        raise HTTPException(status_code=404, detail="prospect_not_found")
    first = (p.letters or {}).get("sent") or {}
    fu = (p.letters or {}).get("followup") or {}
    if not first.get("to") or first.get("channel"):
        raise HTTPException(status_code=409, detail="no_first_email")
    if fu.get("sent"):
        raise HTTPException(status_code=409, detail="followup_already_sent")
    if not fu.get("draft"):
        raise HTTPException(status_code=409, detail="no_followup_draft")
    gaps = re.findall(r"\[[^\]]{1,40}\]", body.subject + "\n" + body.body)
    if gaps:
        raise HTTPException(status_code=422, detail=f"Заполните пропуски: {', '.join(gaps)}")
    if _sent_today(db) >= settings.prospect_daily_send_limit:
        raise HTTPException(status_code=429, detail=f"daily_limit_{settings.prospect_daily_send_limit}")
    subject = f"Re: {first.get('subject') or body.subject}"
    reply_to = settings.imap_user if settings.has_imap else None
    token = p.track_token or prospect_tracking.new_token()
    html, links = prospect_tracking.tracked_html(body.body, token)
    result = await get_smtp_channel().send(ChannelRecipient(name=p.name, email=first["to"]), subject, body.body,
                                           reply_to=reply_to, html_body=html, copy_to=settings.prospect_copy_to,
                                           from_name=settings.prospect_from_name)
    if result.status != SendStatus.SENT:
        logger.warning("prospect дожим не ушёл: {} {}", p.name, result.error)
        raise HTTPException(status_code=502, detail=f"send_failed: {result.error}")
    p.letters = {**p.letters, "followup": {**fu, "sent": {
        "at": datetime.now(timezone.utc).isoformat(), "to": first["to"], "subject": subject,
        "body": body.body, "links": links}}}
    p.track_token = token
    db.commit()
    prospect_tracking.record(db, p.id, "followup")
    db.refresh(p)
    logger.info("prospect дожим отправлен: {} → {}", p.name, first["to"])
    return _out(p)


class MessengerSentIn(BaseModel):
    """Михаил отправил текст сам и отмечает канал."""

    channel: Literal["whatsapp", "telegram", "vk"]


@router.post("/{prospect_id}/messenger-sent", response_model=ProspectOut)
def messenger_sent(prospect_id: uuid.UUID, body: MessengerSentIn, db: Session = Depends(get_db)) -> ProspectOut:
    """Отметка «отправил в мессенджер»: статус sent, событие с каналом, ссылки — для трекинга.

    Сами сообщения шлёт Михаил со своего телефона: автоматическая отправка незнакомым —
    бан в WhatsApp, а бот Telegram первым не пишет.

    Raises:
        HTTPException: 404 — нет разбора; 409 — уже отправлено или нет текста для мессенджера.
    """
    p = db.get(Prospect, prospect_id)
    if p is None:
        raise HTTPException(status_code=404, detail="prospect_not_found")
    letters = p.letters or {}
    if letters.get("sent"):
        raise HTTPException(status_code=409, detail="already_sent")
    m = letters.get("messenger")
    if not m:
        raise HTTPException(status_code=409, detail="no_messenger_text")
    p.letters = {**letters, "sent": {
        "at": datetime.now(timezone.utc).isoformat(), "channel": body.channel,
        "to": m["channels"].get(body.channel), "body": m["text_tracked"], "links": m["links"]}}
    p.status = ProspectStatus.SENT
    db.commit()
    prospect_tracking.record(db, p.id, "sent", {"channel": body.channel})
    db.refresh(p)
    logger.info("prospect сообщение в {}: {}", body.channel, p.name)
    return _out(p)
