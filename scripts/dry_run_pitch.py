"""Dry-run Pain-Mapper для проверки v10.1 без записи в БД и без отправки.

Запуск (внутри docker-контейнера backend на VPS):
    docker compose -f docker-compose.prod.yml exec -T backend \
        python -m scripts.dry_run_pitch 5919030339 5904XXXXXX

Или автоматический режим (берёт N лидов без outreach_attempts):
    docker compose -f docker-compose.prod.yml exec -T backend \
        python -m scripts.dry_run_pitch --auto 8

Скрипт ТОЛЬКО ЧИТАЕТ из БД и зовёт LLM. Не пишет:
- ни в leads.enrichment.pain_verdict
- ни в niche_routing_decisions
- ни в outreach_attempts
- ни в UniSender

Выводит для каждого лида: ИНН, name, ОКВЭД, routing decision (package + path),
subject и body из LLM-ответа.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from loguru import logger

from backend.agents.hunter.scorer import compute_score
from backend.agents.hunter.scoring_config import WEIGHTS_VERSION_V2
from backend.agents.pain_mapper.prompts import SYSTEM_PROMPT, build_user_prompt
from backend.agents.pain_mapper.runner import (
    LLM_TASK_TYPE,
    LLM_TEMPERATURE,
    PAIN_MAPPER_VERSION,
    _parse_llm_json,
    _validate_verdict_payload,
    llm_router,
)
from backend.db.models import Lead, LeadStage, OutreachAttempt
from backend.db.session import SessionLocal
from backend.services import niche_router


# Стадии, в которых лиду НЕЛЬЗЯ отправлять повторно: либо уже отправлено,
# либо уже в активной коммуникации/завершено. Cold-leads сидят в DISCOVERED
# и ENRICHED — только их и берёт автоподбор.
_STAGES_ALREADY_TOUCHED = (
    LeadStage.SENT,
    LeadStage.REPLIED_WARM,
    LeadStage.REPLIED_HOT,
    LeadStage.DEMO_VIEWED,
    LeadStage.MEETING_REQUESTED,
    LeadStage.PENDING_REVIEW,
    LeadStage.BRIEFED,
    LeadStage.UNDER_QUALIFIED,
    LeadStage.SOW_GENERATED,
    LeadStage.WON,
    LeadStage.LOST,
    LeadStage.UNSUBSCRIBED,
    LeadStage.REJECTED_BY_ICP,
)


def _select_inns_auto(limit: int) -> list[str]:
    """Cold-лиды с enrichment, которым ещё не отправляли pitch.

    Фильтры:
    1. Есть enrichment (иначе Pain-Mapper не сможет работать).
    2. Stage НЕ в `_STAGES_ALREADY_TOUCHED` — отсекает старые отправки
       до Sprint 9 (когда outreach_attempts ещё не было) и активные
       переписки.
    3. ИНН не светится в outreach_attempts со status='sent' — двойная
       страховка для свежих отправок через safe_send_email.
    """
    with SessionLocal() as s:
        sent_inns_subq = s.query(OutreachAttempt.lead_inn).filter(
            OutreachAttempt.status == "sent"
        ).subquery()
        rows = (
            s.query(Lead.inn)
            .filter(Lead.enrichment.isnot(None))
            .filter(Lead.stage.notin_(_STAGES_ALREADY_TOUCHED))
            .filter(Lead.inn.notin_(sent_inns_subq))
            .order_by(Lead.updated_at.desc().nullslast() if hasattr(Lead, "updated_at") else Lead.inn)
            .limit(limit)
            .all()
        )
        return [r[0] for r in rows]


def _load_snapshot(inn: str) -> dict[str, Any] | None:
    with SessionLocal() as s:
        lead = s.get(Lead, inn)
        if lead is None:
            return None
        if not lead.enrichment:
            return None
        return {
            "inn": lead.inn,
            "name": lead.name,
            "okved_main": lead.okved_main,
            "revenue_rub": lead.revenue_rub,
            "employees": lead.employees,
            "fio_director": lead.fio_director,
            "email": lead.email,
            "stage": lead.stage.value,
            "features": dict(lead.features or {}),
            "enrichment": dict(lead.enrichment or {}),
        }


async def _dry_run_one(snap: dict[str, Any]) -> None:
    inn = snap["inn"]
    print("=" * 80)
    print(f"ИНН:      {inn}")
    print(f"Name:     {snap['name']}")
    print(f"ОКВЭД:    {snap['okved_main']}")
    print(f"Email:    {snap['email']}")
    print(f"Stage:    {snap['stage']}", end="")
    if snap["stage"] in {st.value for st in _STAGES_ALREADY_TOUCHED}:
        print("   ⚠️  ЛИДУ УЖЕ ОТПРАВЛЯЛИ / АКТИВНАЯ КОММУНИКАЦИЯ — НЕ ОТПРАВЛЯТЬ ПОВТОРНО")
    else:
        print()
    print(f"FIO:      {snap['fio_director']}")

    classification = niche_router._classify(snap["okved_main"], snap["name"])
    print(f"\nRouting:  package={classification.package}  path={classification.routing_path}"
          + (f"  keyword={classification.keyword_matched}" if classification.keyword_matched else ""))

    score_result = compute_score(snap["features"], weights_version=WEIGHTS_VERSION_V2)
    print(f"Score:    {score_result.score}/{score_result.max_possible}")

    user_prompt = build_user_prompt(
        name=snap["name"],
        okved_main=snap["okved_main"],
        revenue_rub=snap["revenue_rub"],
        employees=snap["employees"],
        features=snap["features"],
        enrichment=snap["enrichment"],
        relax_threshold=True,
        fio_director=snap["fio_director"],
    )

    print(f"\nLLM call... (Pain-Mapper {PAIN_MAPPER_VERSION})")
    raw = await llm_router.acomplete(
        prompt=user_prompt,
        task_type=LLM_TASK_TYPE,
        system_prompt=SYSTEM_PROMPT,
        temperature=LLM_TEMPERATURE,
        max_tokens=900,
    )
    if raw.startswith("Error:"):
        print(f"!! LLM error: {raw[:200]}")
        return

    parsed = _parse_llm_json(raw)
    if parsed is None:
        print(f"!! не парсится JSON\n---raw---\n{raw[:500]}")
        return

    clean = _validate_verdict_payload(parsed, inn, snap["okved_main"], snap["name"])
    print(f"\n--- VERDICT ---")
    print(f"is_qualified: {clean['is_qualified']}")
    print(f"package:      {clean['package']}")
    print(f"pain:         {clean['pain']}")
    print(f"rationale:    {clean['rationale']}")
    print(f"\n--- SUBJECT ---")
    print(clean["pitch_subject"])
    print(f"\n--- BODY ---")
    print(clean["pitch_body"])
    print()


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inns", nargs="*", help="ИНН лидов")
    parser.add_argument("--auto", type=int, help="Авто-выбор N лидов без отправок")
    args = parser.parse_args()

    # Полностью отключаем запись в niche_routing_decisions для этого запуска.
    # _validate_verdict_payload зовёт okved_to_package(..., inn=...), который
    # бы записал — патчим _record_decision на no-op.
    niche_router._record_decision = lambda **kw: None  # type: ignore[assignment]

    if args.auto:
        inns = _select_inns_auto(args.auto)
        print(f"Авто-выбор: {len(inns)} лидов: {inns}\n")
    else:
        inns = args.inns

    if not inns:
        print("Нужны ИНН: либо позиционно, либо --auto N", file=sys.stderr)
        return 2

    for inn in inns:
        snap = _load_snapshot(inn)
        if snap is None:
            print(f"!! ИНН {inn} не найден или нет enrichment")
            continue
        await _dry_run_one(snap)

    print("=" * 80)
    print("DRY-RUN ЗАВЕРШЁН. В БД ничего не записано. Письма не отправлены.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
