"""API чат-консультанта: регистрация, сообщения, история."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel
from sqlalchemy import case, select
from sqlalchemy.orm import Session

from backend.agents.consultant.config import load_tenant_config
from backend.agents.consultant.graph import run_turn
from backend.api.leads import get_db
from backend.api.webhooks import _notify_operator
from backend.db.models import ChatMessage, ChatSession, InboundLead

router = APIRouter(prefix="/chat", tags=["chat"])
_TENANT = "ai_digital_service"


class RegisterIn(BaseModel):
    name: str
    email: str | None = None
    phone: str | None = None


class RegisterOut(BaseModel):
    session_id: str
    greeting: str


class MessageIn(BaseModel):
    session_id: str
    text: str


class MessageOut(BaseModel):
    reply: str
    is_hot_lead: bool


@router.post("/register", response_model=RegisterOut)
async def register(body: RegisterIn, db: Session = Depends(get_db)) -> RegisterOut:
    """Регистрирует нового посетителя или вернувшегося клиента.

    Args:
        body: имя + email или phone (хотя бы одно).
        db: сессия БД.

    Returns:
        RegisterOut с session_id и приветствием.

    Raises:
        HTTPException 422: если нет ни email, ни phone.
    """
    if not body.email and not body.phone:
        raise HTTPException(status_code=422, detail="Нужен email или телефон")

    # Память B: ищем вернувшегося клиента по email, затем по телефону
    lead = None
    if body.email:
        lead = db.execute(
            select(InboundLead).where(InboundLead.email == body.email)
        ).scalar_one_or_none()

    if lead is None and body.phone:
        lead = db.execute(
            select(InboundLead).where(InboundLead.phone == body.phone)
        ).scalar_one_or_none()

    if lead is None:
        lead = InboundLead(
            email=body.email or f"chat+{uuid.uuid4().hex[:8]}@nomail.local",
            phone=body.phone,
            name=body.name,
            roi_answers={},
            # utm_source — по нему панель ставит бейдж «💬 Чат».
            utm={"utm_source": "chat_widget"},
        )
        db.add(lead)
        db.flush()

    session = ChatSession(tenant_id=_TENANT, lead_id=lead.id)
    db.add(session)
    db.commit()

    cfg = load_tenant_config(_TENANT)
    try:
        await _notify_operator("Новый чат-лид", f"{body.name} / {body.email or body.phone}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("chat register notify не ушло: {!r}", exc)

    return RegisterOut(session_id=str(session.id), greeting=cfg.persona.greeting)


@router.post("/message", response_model=MessageOut)
async def message(body: MessageIn, db: Session = Depends(get_db)) -> MessageOut:
    """Отправляет сообщение пользователя в граф-агент и сохраняет ответ.

    Args:
        body: session_id + текст сообщения.
        db: сессия БД.

    Returns:
        MessageOut с ответом агента и флагом горячего лида.

    Raises:
        HTTPException 404: если сессия не найдена.
    """
    session = db.get(ChatSession, uuid.UUID(body.session_id))
    if session is None:
        raise HTTPException(status_code=404, detail="Сессия не найдена")

    history = db.execute(
        select(ChatMessage)
        .where(ChatMessage.session_id == session.id)
        .order_by(ChatMessage.created_at)
    ).scalars().all()
    messages = [{"role": m.role, "content": m.content} for m in history]

    # Память B: сводка прошлых сессий этого лида
    returning_summary = None
    if session.lead_id:
        prev = db.execute(
            select(ChatMessage)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(
                ChatSession.lead_id == session.lead_id,
                ChatSession.id != session.id,
            )
            .order_by(ChatMessage.created_at.desc())
            .limit(6)
        ).scalars().all()
        if prev:
            returning_summary = (
                "; ".join(m.content for m in reversed(prev) if m.role == "user")[:500] or None
            )

    result = await run_turn(
        session_id=str(session.id),
        tenant_id=_TENANT,
        user_msg=body.text,
        messages=messages,
        returning_summary=returning_summary,
        lead_id=str(session.lead_id) if session.lead_id else None,
        message_count=session.message_count,
    )

    # Атомарно: сохранить оба сообщения + счётчик одним commit'ом
    db.add(ChatMessage(session_id=session.id, role="user", content=body.text, intent=result["intent"]))
    db.add(ChatMessage(session_id=session.id, role="assistant", content=result["reply"]))
    session.message_count += 1
    db.commit()

    if result["is_hot_lead"]:
        try:
            await _notify_operator("Горячий чат-лид", f"session={session.id}: {body.text}")
        except Exception as exc:  # noqa: BLE001
            logger.warning("chat hot-lead notify не ушло: {!r}", exc)

    return MessageOut(reply=result["reply"], is_hot_lead=result["is_hot_lead"])


@router.get("/history/{session_id}")
async def history(session_id: str, db: Session = Depends(get_db)) -> list[dict]:
    """Возвращает историю сообщений сессии.

    Args:
        session_id: UUID сессии.
        db: сессия БД.

    Returns:
        Список {"role": ..., "content": ...} в хронологическом порядке.
    """
    try:
        sid = uuid.UUID(session_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Сессия не найдена")
    rows = db.execute(
        select(ChatMessage)
        .where(ChatMessage.session_id == sid)
        # Вопрос и ответ — одна транзакция, время одинаковое: вопрос раньше ответа.
        .order_by(ChatMessage.created_at, case((ChatMessage.role == "user", 0), else_=1))
    ).scalars().all()
    return [{"role": r.role, "content": r.content} for r in rows]


@router.get("/sessions")
async def sessions(limit: int = 50, db: Session = Depends(get_db)) -> list[dict]:
    """Список разговоров для панели оператора: свежие сверху.

    Снаружи адрес закрыт паролем nginx (открыты только register и message);
    панель ходит на бэкенд изнутри.

    Args:
        limit: сколько последних разговоров вернуть.
        db: сессия БД.

    Returns:
        Список {session_id, created_at, name, email, phone, messages,
        first_question, last_at}.
    """
    rows = db.execute(
        select(ChatSession, InboundLead)
        .outerjoin(InboundLead, InboundLead.id == ChatSession.lead_id)
        .order_by(ChatSession.created_at.desc())
        .limit(min(limit, 200))
    ).all()
    out = []
    for chat, lead in rows:
        msgs = db.execute(
            select(ChatMessage)
            .where(ChatMessage.session_id == chat.id)
            .order_by(ChatMessage.created_at)
        ).scalars().all()
        first = next((m.content for m in msgs if m.role == "user"), None)
        email = lead.email if lead else None
        out.append({
            "session_id": str(chat.id),
            "created_at": chat.created_at.isoformat() if chat.created_at else None,
            "name": lead.name if lead else None,
            # Заглушка, которую ставит register без почты, оператору не нужна.
            "email": None if email and email.endswith("@nomail.local") else email,
            "phone": lead.phone if lead else None,
            "messages": len(msgs),
            "first_question": first,
            "last_at": msgs[-1].created_at.isoformat() if msgs and msgs[-1].created_at else None,
        })
    return out
