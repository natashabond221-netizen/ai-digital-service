"""
REST API для лидов — GET /leads и GET /leads/{inn}/score-breakdown.

Принцип «толстый API»: вся логика (фильтрация, скоринг, сортировка)
живёт здесь и в `backend.agents.hunter.scorer`. Streamlit/React —
тонкие клиенты, делают только HTTP-запросы.

Эндпоинты возвращают чистый JSON по Pydantic-схемам, никаких ORM
объектов наружу не утекает.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.agents.hunter.scorer import compute_score
from backend.core.settings import settings
from backend.agents.hunter.scoring_config import (
    SIGNALS_V2,
    WEIGHTS_VERSION_V2,
    Signal,
)
from backend.db.models import Lead, LeadStage
from backend.db.session import SessionLocal

router = APIRouter(prefix="/leads", tags=["leads"])


# ----------------------------------------------------------------- schemas

class LeadOut(BaseModel):
    """Карточка лида для списка в Inbox."""
    model_config = ConfigDict(from_attributes=True)

    inn: str
    name: str
    okved_main: str | None = None
    revenue_rub: int | None = None
    employees: int | None = None
    region_kladr: str | None = None
    region_name: str | None = None
    city: str | None = None
    source: str
    source_run_id: uuid.UUID | None = None
    phone: str | None = None
    email: str | None = None
    website: str | None = None
    state_status: str | None = None
    fio_director: str | None = None
    stage: LeadStage
    is_potential_reseller: bool
    weights_version: str
    score: int = Field(..., description="Вычисляется на лету из features")
    max_possible_score: int
    created_at: datetime
    updated_at: datetime


class LeadsListOut(BaseModel):
    total: int
    items: list[LeadOut]


class SignalContributionOut(BaseModel):
    key: str
    label: str
    weight: int
    category: str
    applied: bool
    contributed: int


class ScoreBreakdownOut(BaseModel):
    """Расшифровка скора одного лида — для кнопки «Почему?» в Inbox."""
    inn: str
    name: str
    score: int
    weights_version: str
    max_possible: int
    missed_total: int
    applied: list[SignalContributionOut]
    missed: list[SignalContributionOut]
    by_category: dict[str, dict[str, int]]


class DigitalFootprintOut(BaseModel):
    """Сырые digital-следы Researcher — для деталей лида в Inbox.

    Возвращает целиком `lead.enrichment`, плюс stage и weights_version
    для контекста: было ли это уже обогащено и какой версией.
    """
    inn: str
    name: str
    stage: LeadStage
    weights_version: str
    enrichment: dict[str, Any]


class PitchOut(BaseModel):
    """Вердикт Pain-Mapper для одного лида — pitch-черновик и обоснование."""
    inn: str
    name: str
    stage: LeadStage
    score: int
    pain_verdict: dict[str, Any] | None = None


class PitchEditIn(BaseModel):
    """Редактируемая версия pitch — менеджер правит draft перед отправкой."""
    subject: str = Field(..., max_length=200)
    body: str = Field(..., max_length=4000)


class StageOverrideIn(BaseModel):
    """Ручной перевод стадии менеджером — для PENDING_REVIEW и WON."""
    new_stage: LeadStage
    note: str | None = Field(None, max_length=500)


class PitchSendIn(BaseModel):
    """Метка «отправлено». Канал — фактический канал отправки (выполняет сам менеджер)."""
    channel: str = Field("manual", description="manual | email | tenchat | whatsapp")


class PromoteIn(BaseModel):
    """Вывод лида из карантина LOW_CONTACT_QUALITY."""
    to_stage: str  # "discovered" | "rejected_by_icp"
    chosen_email: str | None = None


class SignalOut(BaseModel):
    """Описание одного сигнала для UI весов."""
    key: str
    label: str
    weight: int
    category: str


class SignalsOut(BaseModel):
    """Текущая v2-конфигурация сигналов — для левой панели Streamlit."""
    weights_version: str
    signals: list[SignalOut]


class ScoringPreviewIn(BaseModel):
    """Тюнинг весов на лету: `weights_override` накладывается на SIGNALS_V2.

    Ключи, которых нет в SIGNALS_V2, игнорируются. Веса < 0 не допускаются.
    """
    weights_override: dict[str, int] = Field(default_factory=dict)
    top_n: int = Field(50, ge=1, le=500)


class ScoringPreviewItem(BaseModel):
    inn: str
    name: str
    okved_main: str | None
    score_current: int       # текущий по lead.weights_version (как в БД)
    score_preview: int       # с применённым override
    delta: int               # preview - current


class ScoringPreviewOut(BaseModel):
    weights_used: dict[str, int]
    items: list[ScoringPreviewItem]


# ----------------------------------------------------------------- deps

def get_db() -> Session:
    """FastAPI-зависимость: открывает сессию на запрос, закрывает по выходу."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ----------------------------------------------------------------- helpers

def _serialize_lead(lead: Lead) -> LeadOut:
    """ORM → Pydantic + on-the-fly score из features.

    `weights_version` пробрасывается, чтобы v1-лиды считались по
    SIGNALS_V1, а v2-лиды (после Researcher) — по SIGNALS_V2.
    """
    features: dict[str, Any] = lead.features or {}
    score_result = compute_score(features, weights_version=lead.weights_version)
    return LeadOut(
        inn=lead.inn,
        name=lead.name,
        okved_main=lead.okved_main,
        revenue_rub=lead.revenue_rub,
        employees=lead.employees,
        region_kladr=lead.region_kladr,
        region_name=lead.region_name,
        city=lead.city,
        source=lead.source,
        source_run_id=lead.source_run_id,
        phone=lead.phone,
        email=lead.email,
        website=lead.website,
        state_status=lead.state_status,
        fio_director=lead.fio_director,
        stage=lead.stage,
        is_potential_reseller=lead.is_potential_reseller,
        weights_version=lead.weights_version,
        score=score_result.score,
        max_possible_score=score_result.max_possible,
        created_at=lead.created_at,
        updated_at=lead.updated_at,
    )


# ----------------------------------------------------------------- endpoints

@router.get("", response_model=LeadsListOut)
def list_leads(
    stage: LeadStage | None = Query(None, description="Фильтр по стадии воронки"),
    okved: str | None = Query(None, description="Фильтр по префиксу ОКВЭДа (например, 73.11)"),
    min_score: int | None = Query(None, ge=0, le=200, description="Минимальный score (вычисляется на лету)"),
    is_potential_reseller: bool | None = Query(None, description="Фильтр по флагу реселлера"),
    source_run_id: uuid.UUID | None = Query(None, description="Лиды только из конкретного запуска Hunter"),
    region_kladr: str | None = Query(None, description="Фильтр по region_kladr (точное совпадение)"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> LeadsListOut:
    """Список лидов с фильтрами для Inbox-дашборда.

    Score фильтруется в Python (после выборки), потому что в БД
    он не материализован — см. ICP §4.5 и scorer.py.
    """
    stmt = select(Lead)
    if stage is not None:
        stmt = stmt.where(Lead.stage == stage)
    else:
        # DROPPED — потерянные лиды (контакты не нашлись). Их сотни за прогон,
        # и в «(любая)» они топят рабочий инбокс. Показываем только по явному
        # фильтру stage=dropped (спека 2026-08-04 §6.4).
        stmt = stmt.where(Lead.stage != LeadStage.DROPPED)
    if okved is not None:
        stmt = stmt.where(Lead.okved_main.like(f"{okved}%"))
    if is_potential_reseller is not None:
        stmt = stmt.where(Lead.is_potential_reseller == is_potential_reseller)
    if source_run_id is not None:
        stmt = stmt.where(Lead.source_run_id == source_run_id)
    if region_kladr is not None:
        stmt = stmt.where(Lead.region_kladr == region_kladr)

    leads = db.execute(stmt.order_by(Lead.updated_at.desc())).scalars().all()

    items = [_serialize_lead(lead) for lead in leads]
    if min_score is not None:
        items = [it for it in items if it.score >= min_score]

    total = len(items)
    page = items[offset : offset + limit]
    return LeadsListOut(total=total, items=page)


@router.get("/{inn}/score-breakdown", response_model=ScoreBreakdownOut)
def score_breakdown(inn: str, db: Session = Depends(get_db)) -> ScoreBreakdownOut:
    """Расшифровка скора по сигналам — для кнопки «Почему?» в Inbox."""
    lead = db.get(Lead, inn)
    if lead is None:
        raise HTTPException(status_code=404, detail=f"Lead с ИНН {inn} не найден")

    features: dict[str, Any] = lead.features or {}
    result = compute_score(features, weights_version=lead.weights_version)
    breakdown = result.to_breakdown_dict()
    return ScoreBreakdownOut(
        inn=lead.inn,
        name=lead.name,
        **breakdown,
    )


@router.get("/{inn}/digital-footprint", response_model=DigitalFootprintOut)
def digital_footprint(inn: str, db: Session = Depends(get_db)) -> DigitalFootprintOut:
    """Сырые данные Researcher — что нашёл по сайту, hh.ru, Yandex Maps, TenChat."""
    lead = db.get(Lead, inn)
    if lead is None:
        raise HTTPException(status_code=404, detail=f"Lead с ИНН {inn} не найден")
    return DigitalFootprintOut(
        inn=lead.inn,
        name=lead.name,
        stage=lead.stage,
        weights_version=lead.weights_version,
        enrichment=lead.enrichment or {},
    )


@router.get("/_signals", response_model=SignalsOut)
def list_signals() -> SignalsOut:
    """Текущий SIGNALS_V2 — Streamlit использует для построения формы тюнинга."""
    return SignalsOut(
        weights_version=WEIGHTS_VERSION_V2,
        signals=[
            SignalOut(key=s.key, label=s.label_ru, weight=s.weight, category=s.category)
            for s in SIGNALS_V2
        ],
    )


@router.post("/_scoring-preview", response_model=ScoringPreviewOut)
def scoring_preview(
    payload: ScoringPreviewIn,
    db: Session = Depends(get_db),
) -> ScoringPreviewOut:
    """Тюнинг весов на лету.

    Берём все ENRICHED-лиды (это те, у кого есть смысл скорить),
    считаем score дважды: текущий (v2 как в БД) и с override.
    Сортируем по score_preview, отдаём top_n.
    """
    # Накладываем override на SIGNALS_V2: тот же набор ключей, но с новыми весами.
    weights_used = {s.key: s.weight for s in SIGNALS_V2}
    for key, new_weight in payload.weights_override.items():
        if key in weights_used and new_weight >= 0:
            weights_used[key] = int(new_weight)

    overridden_signals = tuple(
        Signal(key=s.key, label_ru=s.label_ru, weight=weights_used[s.key], category=s.category)
        for s in SIGNALS_V2
    )

    leads = db.execute(
        select(Lead).where(Lead.stage.in_((LeadStage.ENRICHED, LeadStage.QUALIFIED)))
    ).scalars().all()

    items: list[ScoringPreviewItem] = []
    for lead in leads:
        features = lead.features or {}
        current = compute_score(features, weights_version=lead.weights_version).score
        preview = compute_score(features, signals=overridden_signals).score
        items.append(ScoringPreviewItem(
            inn=lead.inn,
            name=lead.name,
            okved_main=lead.okved_main,
            score_current=current,
            score_preview=preview,
            delta=preview - current,
        ))

    items.sort(key=lambda i: i.score_preview, reverse=True)
    return ScoringPreviewOut(weights_used=weights_used, items=items[: payload.top_n])


@router.post("/{inn}/pitch/regenerate", response_model=PitchOut)
async def regenerate_pitch(inn: str, db: Session = Depends(get_db)) -> PitchOut:
    """Перегенерировать pitch заново (без кэша) — стоит ~$0.01.

    Не сбрасывает edited-версии: если человек уже правил, его правка
    остаётся в `subject_edited/body_edited` отдельно от свежих variants.
    Стадия не меняется — это пересборка черновика, не «отправка».
    """
    from backend.agents.pain_mapper.runner import map_pain

    lead = db.get(Lead, inn)
    if lead is None:
        raise HTTPException(status_code=404, detail=f"Lead с ИНН {inn} не найден")

    verdict = await map_pain(inn, relax_threshold=True, use_cache=False)
    if verdict is None:
        raise HTTPException(
            status_code=400,
            detail="Не удалось перегенерировать (нет enrichment у лида?)",
        )
    db.refresh(lead)
    score_result = compute_score(lead.features or {}, weights_version=lead.weights_version)
    return PitchOut(
        inn=lead.inn, name=lead.name, stage=lead.stage,
        score=score_result.score,
        pain_verdict=(lead.enrichment or {}).get("pain_verdict"),
    )


@router.put("/{inn}/pitch", response_model=PitchOut)
def edit_pitch(
    inn: str, payload: PitchEditIn, db: Session = Depends(get_db)
) -> PitchOut:
    """Сохранить отредактированный человеком pitch (subject + body).

    Не перезаписываем оригинал — кладём в `subject_edited` / `body_edited` +
    `human_edited_at`. При показе UI берёт edited-версию если она есть.
    Стадия → PITCHED (Pain-Mapper отдал → человек проверил и сохранил).
    """
    from datetime import datetime, timezone
    import json
    from sqlalchemy import update

    lead = db.get(Lead, inn)
    if lead is None:
        raise HTTPException(status_code=404, detail=f"Lead с ИНН {inn} не найден")
    verdict = (lead.enrichment or {}).get("pain_verdict")
    if not verdict:
        raise HTTPException(
            status_code=400,
            detail="У лида ещё нет pain_verdict — прогоните Pain-Mapper",
        )

    edited = {
        "subject_edited": payload.subject.strip(),
        "body_edited": payload.body.strip(),
        "human_edited_at": datetime.now(timezone.utc).isoformat(),
    }
    # JSONB-merge `||` — кладём поверх pain_verdict, не перезатирая соседние ключи.
    merge_payload = json.dumps({"pain_verdict": {**verdict, **edited}}, ensure_ascii=False)
    db.execute(
        update(Lead).where(Lead.inn == inn).values(
            enrichment=Lead.enrichment.op("||")(merge_payload),
            stage=LeadStage.PITCHED,
        )
    )
    db.commit()
    db.refresh(lead)
    score_result = compute_score(lead.features or {}, weights_version=lead.weights_version)
    return PitchOut(
        inn=lead.inn, name=lead.name, stage=lead.stage,
        score=score_result.score,
        pain_verdict=(lead.enrichment or {}).get("pain_verdict"),
    )


@router.post("/{inn}/pitch/send", response_model=PitchOut)
async def send_pitch(
    inn: str, payload: PitchSendIn, db: Session = Depends(get_db)
) -> PitchOut:
    """Реальная отправка через Outreach-узел.

    Раньше это был «маркер» (человек сам отправил, мы только пишем sent_at).
    С Sprint 3 — настоящая отправка через канал из `payload.channel` (или
    `settings.outreach_channel`, если не указан). Outreach-узел сам
    проверит 152-ФЗ-блокировку, заполнит outreach_log и переведёт стадию
    в SENT при успехе.

    Возможные исходы:
    - SENT → 200 OK, в вердикте есть outreach_log[-1] со status=sent.
    - RETRY → 202 Accepted, лид остался в PITCHED, retry_after выставлен.
    - PERMANENT_FAILURE / blocked-by-stage → 422 с понятной ошибкой.
    """
    from backend.agents.outreach.runner import send_one
    from backend.channels.base import SendStatus

    lead = db.get(Lead, inn)
    if lead is None:
        raise HTTPException(status_code=404, detail=f"Lead с ИНН {inn} не найден")
    verdict = (lead.enrichment or {}).get("pain_verdict")
    if not verdict:
        raise HTTPException(status_code=400, detail="Нет pain_verdict — нечего отправлять")

    # `manual` (default) и `tenchat`/`email` (когда подключим) лежат в реестре.
    # Если в payload канал не указан — Outreach-узел возьмёт settings.outreach_channel.
    channel_name = payload.channel if payload.channel != "manual" else None

    result = await send_one(inn, channel_name=channel_name)
    if result is None:
        # Лид не нашёлся (одновременное удаление?) или у него нет pitch — но
        # pain_verdict выше мы уже проверили, значит лид был. Считаем 500.
        raise HTTPException(status_code=500, detail="Outreach-узел не вернул результат")

    if result.status is SendStatus.PERMANENT_FAILURE:
        raise HTTPException(
            status_code=422,
            detail=f"Отправка отклонена: {result.error or 'permanent_failure'}",
        )

    db.refresh(lead)
    score_result = compute_score(lead.features or {}, weights_version=lead.weights_version)
    return PitchOut(
        inn=lead.inn, name=lead.name, stage=lead.stage,
        score=score_result.score,
        pain_verdict=(lead.enrichment or {}).get("pain_verdict"),
    )


@router.post("/{inn}/stage", response_model=LeadOut)
def override_stage(
    inn: str, payload: StageOverrideIn, db: Session = Depends(get_db)
) -> LeadOut:
    """Ручной перевод стадии. Используется во вкладке «Требует внимания»
    (PENDING_REVIEW → REPLIED_HOT/WARM/LOST/UNSUBSCRIBED) и для отметки WON.

    Аудит: запись с timestamp + note кладётся в `enrichment.stage_overrides[]`.
    """
    from datetime import datetime, timezone
    import json
    from sqlalchemy import update

    lead = db.get(Lead, inn)
    if lead is None:
        raise HTTPException(status_code=404, detail=f"Lead с ИНН {inn} не найден")

    audit_entry = {
        "from_stage": lead.stage.value,
        "to_stage": payload.new_stage.value,
        "note": payload.note,
        "at": datetime.now(timezone.utc).isoformat(),
    }
    overrides = list((lead.enrichment or {}).get("stage_overrides") or [])
    overrides.append(audit_entry)
    merge_payload = json.dumps({"stage_overrides": overrides}, ensure_ascii=False)

    db.execute(
        update(Lead).where(Lead.inn == inn).values(
            enrichment=Lead.enrichment.op("||")(merge_payload),
            stage=payload.new_stage,
        )
    )
    db.commit()
    db.refresh(lead)
    return _serialize_lead(lead)


@router.post("/{inn}/promote", response_model=LeadOut)
def promote_lead(
    inn: str, payload: PromoteIn, db: Session = Depends(get_db)
) -> LeadOut:
    """Вывод лида из карантина LOW_CONTACT_QUALITY.

    Разрешён только переход из LOW_CONTACT_QUALITY в DISCOVERED или REJECTED_BY_ICP.
    Опционально меняет email на выбранный из найденных кандидатов
    (enrichment.contact_search.email_classified).

    Аудит: запись с timestamp кладётся в `enrichment.promotions[]`.
    """
    from datetime import datetime, timezone
    import json
    from sqlalchemy import update

    lead = db.get(Lead, inn)
    if lead is None:
        raise HTTPException(status_code=404, detail=f"Lead с ИНН {inn} не найден")
    if lead.stage != LeadStage.LOW_CONTACT_QUALITY:
        raise HTTPException(status_code=409, detail="Лид не в карантине low_contact_quality")
    target_map = {
        "discovered": LeadStage.DISCOVERED,
        "rejected_by_icp": LeadStage.REJECTED_BY_ICP,
    }
    target = target_map.get(payload.to_stage)
    if target is None:
        raise HTTPException(status_code=400, detail="Недопустимый to_stage")

    new_email = lead.email
    chosen_email: str | None = None
    if payload.chosen_email:
        classified = ((lead.enrichment or {}).get("contact_search") or {}).get("email_classified") or {}
        all_candidates = {e for lst in classified.values() for e in (lst or [])}
        if payload.chosen_email not in all_candidates:
            raise HTTPException(status_code=400, detail="chosen_email не среди найденных кандидатов")
        new_email = payload.chosen_email
        chosen_email = payload.chosen_email

    audit_entry = {
        "from_stage": lead.stage.value,
        "to_stage": target.value,
        "chosen_email": chosen_email,
        "at": datetime.now(timezone.utc).isoformat(),
    }
    promotions = list((lead.enrichment or {}).get("promotions") or [])
    promotions.append(audit_entry)
    merge_payload = json.dumps({"promotions": promotions}, ensure_ascii=False)

    db.execute(
        update(Lead).where(Lead.inn == inn).values(
            enrichment=Lead.enrichment.op("||")(merge_payload),
            stage=target,
            email=new_email,
        )
    )
    db.commit()
    db.refresh(lead)
    return _serialize_lead(lead)


@router.get("/{inn}/pitch", response_model=PitchOut)
def pitch(inn: str, db: Session = Depends(get_db)) -> PitchOut:
    """Pain-Mapper-вердикт: персональный pitch-черновик + обоснование.

    `pain_verdict=null` означает «Pain-Mapper ещё не отрабатывал по этому лиду» —
    запустить можно через `python -m backend.agents.pain_mapper.runner <ИНН>`.
    """
    lead = db.get(Lead, inn)
    if lead is None:
        raise HTTPException(status_code=404, detail=f"Lead с ИНН {inn} не найден")
    score_result = compute_score(lead.features or {}, weights_version=lead.weights_version)
    return PitchOut(
        inn=lead.inn,
        name=lead.name,
        stage=lead.stage,
        score=score_result.score,
        pain_verdict=(lead.enrichment or {}).get("pain_verdict"),
    )


class EmailQuotaOut(BaseModel):
    """Сколько email-писем уже отправлено сегодня и сколько осталось.

    Считается так же, как в outreach.runner._sent_today_count — по
    `last_outreach_at` ≥ начала текущих UTC-суток. UI блокирует кнопку
    «📤 Отметить отправлено» при `remaining == 0`.
    """
    daily_quota: int
    sent_today: int
    remaining: int


@router.get("/_email-quota", response_model=EmailQuotaOut)
def email_quota(db: Session = Depends(get_db)) -> EmailQuotaOut:
    """Состояние суточной квоты email-канала (UTC-сутки)."""
    from datetime import timezone
    utc_now = datetime.now(timezone.utc)
    day_start = utc_now.replace(hour=0, minute=0, second=0, microsecond=0)
    sent = int(
        db.execute(
            select(func.count(Lead.inn)).where(Lead.last_outreach_at >= day_start)
        ).scalar() or 0
    )
    quota = settings.daily_send_quota
    return EmailQuotaOut(
        daily_quota=quota,
        sent_today=sent,
        remaining=max(0, quota - sent),
    )
