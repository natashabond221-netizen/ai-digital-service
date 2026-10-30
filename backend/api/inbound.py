"""API приёма/квалификации холодных заявок (вкладка «Входящие холодные»)."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel
from sqlalchemy import case, select
from sqlalchemy.orm import Session

from backend.agents.briefer.runner import process_audit_async
from backend.agents.pain_mapper.runner import map_pain
from backend.api.leads import get_db
from backend.db.models import ChatMessage, ChatSession, InboundLead, InboundStatus, Lead, LeadStage
from backend.services.okved_niche_bridge import resolve_niche_by_inn

router = APIRouter(prefix="/inbound", tags=["inbound"])


class QualifyIn(BaseModel):
    inn: str


class QualifyOut(BaseModel):
    status: str  # qualified | collision
    lead_inn: str
    existing_stage: str | None = None


@router.get("")
def list_inbound(status: InboundStatus = InboundStatus.NEW,
                 db: Session = Depends(get_db)) -> dict:
    """Список холодных заявок для Streamlit-вкладки (по умолчанию status=new;
    status=spam — отсеянные фильтром ботов, чтобы живую можно было найти)."""
    rows = db.scalars(
        select(InboundLead).where(InboundLead.status == status)
        .order_by(InboundLead.last_activity_at.desc())
    ).all()
    # Переписка с AI-консультантом — прямо в карточке заявки (30.10: «всё в одном месте»).
    chats: dict[uuid.UUID, list[dict]] = {}
    if rows:
        msgs = db.execute(
            select(ChatSession.lead_id, ChatMessage.role, ChatMessage.content, ChatMessage.created_at)
            .join(ChatMessage, ChatMessage.session_id == ChatSession.id)
            .where(ChatSession.lead_id.in_([r.id for r in rows]))
            # Вопрос и ответ пишутся одной транзакцией — время у них одинаковое;
            # при равенстве вопрос клиента раньше ответа бота.
            .order_by(ChatMessage.created_at, case((ChatMessage.role == "user", 0), else_=1))
        ).all()
        for lead_id, role, content, at in msgs:
            chats.setdefault(lead_id, []).append(
                {"role": role, "content": content, "at": at.isoformat() if at else None})
    return {
        "items": [
            {
                "id": str(r.id),
                "email": r.email,
                "phone": r.phone,
                "name": r.name,
                "niche_type": r.niche_type,
                "roi_answers": r.roi_answers,
                "computed_roi_rub": r.computed_roi_rub,
                "utm": r.utm,
                "created_at": r.created_at.isoformat(),
                "last_activity_at": r.last_activity_at.isoformat(),
                "chat": chats.get(r.id, []),
            }
            for r in rows
        ]
    }


@router.post("/{inbound_id}/qualify", response_model=QualifyOut)
async def qualify(
    inbound_id: str, body: QualifyIn, db: Session = Depends(get_db)
) -> QualifyOut:
    """Перенос холодной заявки в leads (BRIEFED). Атомарно (Блокер 2)."""
    inn = body.inn.strip()
    if not (inn.isdigit() and len(inn) in (10, 12)):
        raise HTTPException(status_code=400, detail="invalid_inn")
    row = db.get(InboundLead, uuid.UUID(inbound_id))
    if not row:
        raise HTTPException(status_code=404, detail="inbound_not_found")

    # Ниша ПО ОКВЭД из DaData (Блокер 1), fail-soft на name.
    niche, _okved = await resolve_niche_by_inn(inn, name=row.name)
    existing = db.get(Lead, inn)

    if existing:
        # Коллизия — асимметричная защита: контакты обновить, стадию НЕ откатывать.
        if row.email and not existing.email:
            existing.email = row.email
        if row.phone and not existing.phone:
            existing.phone = row.phone
        existing.enrichment = {
            **(existing.enrichment or {}),
            "cold_roi_answers": row.roi_answers,
        }
        row.status = InboundStatus.QUALIFIED
        row.qualified_lead_inn = inn
        db.commit()
        return QualifyOut(
            status="collision", lead_inn=inn, existing_stage=existing.stage.value
        )

    # Блокер 2 — атомарность: создание лида И смена статуса inbound в ОДНОМ коммите.
    # Иначе при падении LLM между ними лид окажется в leads, а inbound останется new
    # → повторная квалификация уткнётся в собственный недозавершённый перенос
    # (нарушение feedback_idempotent_send_pattern). Лид заводим сразу BRIEFED +
    # roi_answers/niche в enrichment, чтобы перенос был самодостаточным без LLM.
    lead = Lead(
        inn=inn,
        name=row.name or "—",
        email=row.email,
        phone=row.phone,
        stage=LeadStage.BRIEFED,
        enrichment={"cold_roi_answers": row.roi_answers, "cold_niche_type": niche},
    )
    db.add(lead)
    row.status = InboundStatus.QUALIFIED
    row.qualified_lead_inn = inn
    db.commit()  # ← атомарная фиксация переноса; дальше — только падучие LLM-вызовы

    # Скоринг + pitch — ПОСЛЕ фиксации, в try-except. Их падение НЕ откатывает
    # перенос: лид уже корректно в leads (BRIEFED), pitch догенерим отдельно.
    try:
        await process_audit_async(
            db=db, inn=inn, raw_answers=row.roi_answers, niche_type=niche
        )
        await map_pain(inn)
    except Exception as exc:  # noqa: BLE001 — перенос состоялся, pitch не критичен
        logger.warning(
            "qualify: post-commit LLM упал для {}: {!r} (лид перенесён, pitch позже)",
            inn, exc,
        )

    return QualifyOut(status="qualified", lead_inn=inn)
