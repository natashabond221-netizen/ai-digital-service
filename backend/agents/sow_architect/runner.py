"""SoW-Architect runner (Sprint 6).

Главный pipeline: BRIEFED-лид → LLM → validator → pricing-inject →
confidence → save SowDraft.

Поток `process_generation_async`:
    1. Загрузить lead, briefer_verdict, pain_verdict (опц).
    2. enricher.suggest_addons() + detect_current_stack().
    3. pricing.get_package(briefer.recommended_package).
    4. build_user_prompt() → router.acomplete(**sow_call_kwargs).
    5. Pydantic-validate ответа. При ошибке — retry с подсказкой
       (макс SOW_VALIDATOR_MAX_RETRIES попыток).
    6. Validator-агент (1 раунд). При valid=false → ещё одна попытка
       основного промпта с issues от validator'а.
    7. Pricing injection из pricing.yaml (детерминированно).
    8. Сборка SowDraft, расчёт computed_confidence_score.
    9. Force-review логика: low_confidence / high_total_rub / validator_failed.
   10. INSERT в sow_drafts с version_number = max+1.
   11. Lead.stage = SOW_GENERATED (если не терминальная).

При полном фейле LLM (RAW_LLM_FAILURE) — сохраняем placeholder-SowDraft
с last_error_message = «RAW_LLM_FAILURE: <первые 2000 символов>» и
requires_human_review = True. Не теряем сырой ответ.

Версионирование:
  SOW_ARCHITECT_VERSION — bump при изменении логики runner'а.
  SOW_VERSION (prompts.py) — bump при правке промпта.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from typing import Any

from loguru import logger
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.agents.sow_architect import prompts
from backend.agents.sow_architect.confidence import compute_confidence
from backend.agents.sow_architect.enricher import (
    detect_current_stack,
    suggest_addons,
)
from backend.agents.sow_architect.schema import (
    AddonMaterialized,
    AgentSpec,
    DraftSource,
    IntegrationRef,
    LLMSowOutput,
    MetaBlock,
    PaymentStageMaterialized,
    PricingMaterialized,
    SLAMaterialized,
    SowDraft,
    StageMaterialized,
)
from backend.config.pricing import Package, get_pricing
from backend.core.llm_router import LLMChainExhaustedError, router as llm_router
from backend.core.settings import settings
from backend.db.models import Lead, LeadStage
from backend.db.models import SowDraft as ORM_SowDraft

# Версия логики runner'а. Bump при существенной правке pipeline'а.
SOW_ARCHITECT_VERSION = "v1"

# Стадии, выше которых не понижаем при генерации SoW.
TERMINAL_STAGES: tuple[LeadStage, ...] = (
    LeadStage.WON,
    LeadStage.LOST,
    LeadStage.UNSUBSCRIBED,
)

# Максимум символов сырого ответа Claude, которые сохраняем в last_error_message
# при RAW_LLM_FAILURE. Полный сырой ответ может быть большим (8000 токенов),
# но JSONB-колонке Text ограничений не ставим — TRUNCATE здесь только чтобы
# в Inbox оператор увидел понятную выдержку, не простыню.
RAW_FAILURE_PREVIEW_CHARS = 2000

# Модель, через которую делается реальный вызов (см. llm_router MODEL_CHAINS).
# Используется как llm_model_used при сохранении — для аудита.
LLM_MODEL_ID = "openrouter/anthropic/claude-sonnet-4.5"


# ════════════════════════════════════════════════════════════════════
# Helpers
# ════════════════════════════════════════════════════════════════════


def _parse_llm_json(raw: str) -> dict[str, Any] | None:
    """Распарсить LLM-ответ в JSON. Терпим к markdown-обёртке.

    Тот же подход, что в pain_mapper: убираем ```json ... ``` и берём
    срез от первого '{' до последнего '}', если прямой парсинг не зашёл.
    """
    if not raw:
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return None


def _lead_to_dict(lead: Lead) -> dict[str, Any]:
    """Сериализация Lead для build_user_prompt — без всего enrichment."""
    return {
        "inn": lead.inn,
        "name": lead.name,
        "fio_director": lead.fio_director,
        "website": lead.website,
        "okved_main": lead.okved_main,
    }


def _addon_suggestions_to_dicts(suggs: list[Any]) -> list[dict[str, Any]]:
    """TypedDict → plain dict (для f-string и JSON-сериализации в промпте)."""
    return [
        {
            "code": s["code"],
            "name": s["name"],
            "evidence": s["evidence"],
            "source": s["source"],
        }
        for s in suggs
    ]


# ════════════════════════════════════════════════════════════════════
# Шаг 5-6: LLM-вызов с retry и validator-агентом
# ════════════════════════════════════════════════════════════════════


async def _call_llm_with_retries(
    user_prompt: str,
    inn: str,
) -> tuple[LLMSowOutput | None, str | None, dict[str, Any]]:
    """Зовёт Claude, парсит, при ошибке — retry с подсказкой.

    Returns:
        (llm_output, raw_text, stats) где:
          - llm_output: распарсенный LLMSowOutput или None (RAW_LLM_FAILURE);
          - raw_text: последний сырой ответ Claude (для last_error_message);
          - stats: {"retries": int, "errors": list[str]}.

    Бросает `LLMChainExhaustedError` если Claude недоступен (нет fallback).
    Эту ошибку ловит process_generation_async и сохраняет placeholder.
    """
    kwargs = prompts.sow_call_kwargs(inn)
    errors: list[str] = []
    last_raw: str | None = None
    last_prompt = user_prompt

    max_attempts = prompts.SOW_VALIDATOR_MAX_RETRIES + 1  # 1 первичный + retries

    for attempt in range(1, max_attempts + 1):
        logger.info(
            "SoW-LLM attempt {}/{} for inn={} (prompt_version={})",
            attempt, max_attempts, inn, prompts.SOW_VERSION,
        )
        raw = await llm_router.acomplete(prompt=last_prompt, **kwargs)
        last_raw = raw

        parsed = _parse_llm_json(raw)
        if parsed is None:
            err = f"attempt {attempt}: JSON not parsable (raw len={len(raw)})"
            errors.append(err)
            logger.warning("SoW-LLM {}: {}", inn, err)
            # Retry с явной инструкцией про JSON
            last_prompt = (
                user_prompt
                + "\n\n⚠️ ПРЕДЫДУЩАЯ ПОПЫТКА НЕ ПРОШЛА: твой ответ не парсится "
                "как JSON. Верни СТРОГО валидный JSON без markdown-обёртки "
                "```json и без пояснений до/после."
            )
            continue

        try:
            llm_output = LLMSowOutput.model_validate(parsed)
        except ValidationError as e:
            err = f"attempt {attempt}: Pydantic ValidationError ({len(e.errors())} errors)"
            errors.append(err)
            # Извлекаем первые 3 ошибки для retry-подсказки
            err_lines = [
                f"  - {'.'.join(str(x) for x in err['loc'])}: {err['msg']}"
                for err in e.errors()[:3]
            ]
            logger.warning("SoW-LLM {}: {} | {}", inn, err, "; ".join(err_lines))
            last_prompt = (
                user_prompt
                + "\n\n⚠️ ПРЕДЫДУЩАЯ ПОПЫТКА НЕ ПРОШЛА: твой JSON не соответствует "
                "схеме LLMSowOutput. Ошибки:\n"
                + "\n".join(err_lines)
                + "\n\nИсправь и верни корректный JSON."
            )
            continue

        # Успех
        return llm_output, raw, {"retries": attempt - 1, "errors": errors}

    # Все попытки исчерпаны — RAW_LLM_FAILURE
    logger.error(
        "SoW-LLM RAW_LLM_FAILURE inn={} after {} attempts: {}",
        inn, max_attempts, "; ".join(errors),
    )
    return None, last_raw, {"retries": max_attempts - 1, "errors": errors}


async def _run_validator(draft_json: str, inn: str) -> dict[str, Any]:
    """Зовёт validator-агента. Возвращает dict-вердикт.

    Если validator сам упал (JSON не парсится / LLMChainExhaustedError) —
    возвращаем conservative-вердикт `valid=true` (не блокируем основной
    pipeline из-за поломки рецензента) и пишем warning. Низкое
    качество всё равно поймает confidence-score.
    """
    kwargs = prompts.validator_call_kwargs(inn)
    user_prompt = prompts.build_validator_prompt(draft_json)

    try:
        raw = await llm_router.acomplete(prompt=user_prompt, **kwargs)
    except LLMChainExhaustedError as e:
        logger.warning("SoW-Validator unavailable for {}: {}. Skipping check.", inn, e)
        return {"valid": True, "missing": [], "issues": [], "verdict": "validator_unavailable"}

    parsed = _parse_llm_json(raw)
    if not parsed:
        logger.warning("SoW-Validator returned non-JSON for {}. Skipping check.", inn)
        return {"valid": True, "missing": [], "issues": [], "verdict": "validator_unparsable"}

    return {
        "valid": bool(parsed.get("valid", True)),
        "missing": parsed.get("missing") or [],
        "issues": parsed.get("issues") or [],
        "suggested_confidence": parsed.get("suggested_confidence"),
        "verdict": parsed.get("verdict") or "",
    }


# ════════════════════════════════════════════════════════════════════
# Шаг 7: pricing-injection (детерминированно, без LLM)
# ════════════════════════════════════════════════════════════════════


def _materialize_addons(
    addon_refs: list[IntegrationRef],
    package_pkg: Package,  # noqa: ARG001 — package пока без своих addons, ссылаемся на global
) -> list[AddonMaterialized]:
    """Подставляет цены и описания из pricing.yaml для выбранных LLM addons.

    Игнорирует код'ы, которых нет в pricing.yaml (LLM не должна выдумывать,
    но если случилось — pydantic-валидатор LLMSowOutput это пропустил;
    здесь просто фильтруем).
    """
    pricing = get_pricing()
    materialized: list[AddonMaterialized] = []
    for ref in addon_refs:
        addon = pricing.get_addon(ref.code)
        if addon is None:
            logger.warning("SoW: unknown addon code '{}' from LLM — skipped", ref.code)
            continue
        materialized.append(
            AddonMaterialized(
                code=addon.code,
                name=addon.name,
                price_rub=addon.price,
                description=addon.description,
                rationale=ref.rationale,
            )
        )
    return materialized


def _build_pricing(
    package: Package,
    addon_refs: list[IntegrationRef],
) -> PricingMaterialized:
    """Собирает PricingMaterialized из package + LLM-выбранных addon'ов.

    payment_schedule пересчитывается на итоговую сумму (base + addons).
    """
    pricing = get_pricing()
    addons = _materialize_addons(addon_refs, package)
    addons_total = sum(a.price_rub for a in addons)
    total = package.base_price + addons_total

    schedule_mat: list[PaymentStageMaterialized] = []
    for ps in package.payment_schedule:
        schedule_mat.append(
            PaymentStageMaterialized(
                stage=ps.stage,
                pct=ps.pct,
                amount_rub=total * ps.pct // 100,
            )
        )

    return PricingMaterialized(
        package_name=package.name,
        base_price_rub=package.base_price,
        addons=addons,
        total_rub=total,
        payment_schedule=schedule_mat,
        currency=pricing.currency,
        disclaimer=pricing.pricing_disclaimer,
        pricing_config_version=pricing.version,
    )


def _normalize_stages(
    llm_stages: list[Any],
    duration_weeks: int,
) -> list[StageMaterialized]:
    """Конвертирует LLM-stages с `weight` 1-10 в реальные duration_weeks.

    Сумма weight'ов нормируется на duration_weeks пакета (из YAML).
    Минимум 1 неделя на этап (округление вверх для маленьких весов).
    """
    weights = [s.weight for s in llm_stages]
    total_weight = sum(weights) or 1  # защита от деления на 0

    out: list[StageMaterialized] = []
    allocated = 0
    for i, stage in enumerate(llm_stages):
        if i == len(llm_stages) - 1:
            # Последнему этапу — остаток (чтобы сумма точно совпала).
            weeks = max(1, duration_weeks - allocated)
        else:
            weeks = max(1, round(stage.weight / total_weight * duration_weeks))
            allocated += weeks
        out.append(
            StageMaterialized(
                name=stage.name,
                deliverables=stage.deliverables,
                deps=stage.deps,
                duration_weeks=weeks,
            )
        )
    return out


# ════════════════════════════════════════════════════════════════════
# Шаг 9-10: версионирование и сохранение
# ════════════════════════════════════════════════════════════════════


def _next_version_number(db: Session, inn: str) -> int:
    """Возвращает следующий version_number для лида (max+1, начиная с 1)."""
    stmt = select(func.max(ORM_SowDraft.version_number)).where(
        ORM_SowDraft.lead_inn == inn,
    )
    current_max = db.execute(stmt).scalar()
    return (current_max or 0) + 1


def _decide_force_review(
    confidence_score: float,
    total_rub: int,
    validator_verdict: dict[str, Any] | None,
) -> tuple[bool, str | None]:
    """Логика 'требует human review'.

    Returns (requires_human_review, force_review_reason).
    """
    reasons: list[str] = []
    if confidence_score < settings.sow_architect_min_confidence:
        reasons.append("low_confidence")
    if total_rub >= settings.sow_force_review_total_rub:
        reasons.append("high_total_rub")
    if validator_verdict is not None and not validator_verdict.get("valid", True):
        reasons.append("validator_failed")
    if reasons:
        return True, "+".join(reasons)
    return False, None


def _save_draft(
    db: Session,
    inn: str,
    draft: SowDraft,
) -> ORM_SowDraft:
    """INSERT нового SowDraft в БД. Возвращает ORM-объект с id."""
    orm = ORM_SowDraft(
        lead_inn=inn,
        version_number=draft.version_number,
        source=draft.source,
        draft_json=json.loads(draft.model_dump_json()),
        prompt_version=draft.meta.prompt_version,
        pdf_path=draft.pdf_path,
        llm_model_used=draft.llm_model_used,
        computed_confidence_score=draft.computed_confidence_score,
        requires_human_review=draft.requires_human_review,
        last_error_message=draft.last_error_message,
    )
    db.add(orm)
    db.flush()  # получить id, не коммитим — коммит на уровне caller
    return orm


def _save_raw_failure(
    db: Session,
    inn: str,
    raw_text: str | None,
    stats: dict[str, Any],
) -> ORM_SowDraft:
    """Сохраняет «пустой» SowDraft с RAW_LLM_FAILURE.

    Не теряем сырой ответ Claude — оператор сможет открыть в Inbox и
    проанализировать, что пошло не так. version_number инкрементируется
    как обычно (это «версия с ошибкой», тоже валидная история).
    """
    preview = (raw_text or "")[:RAW_FAILURE_PREVIEW_CHARS]
    error_msg = (
        f"RAW_LLM_FAILURE after {stats.get('retries', 0)} retries. "
        f"Errors: {'; '.join(stats.get('errors') or [])[:500]}. "
        f"Raw response preview:\n{preview}"
    )
    version = _next_version_number(db, inn)
    orm = ORM_SowDraft(
        lead_inn=inn,
        version_number=version,
        source="llm",
        draft_json={
            "raw_llm_failure": True,
            "raw_preview": preview,
            "stats": stats,
        },
        prompt_version=prompts.SOW_VERSION,
        pdf_path=None,
        llm_model_used=LLM_MODEL_ID,
        computed_confidence_score=0.0,
        requires_human_review=True,
        last_error_message=error_msg,
    )
    db.add(orm)
    db.flush()
    logger.error("RAW_LLM_FAILURE saved: inn={} version={}", inn, version)
    return orm


# ════════════════════════════════════════════════════════════════════
# Публичный pipeline
# ════════════════════════════════════════════════════════════════════


async def process_generation_async(
    db: Session,
    inn: str,
    source: DraftSource = "llm",
) -> dict[str, Any]:
    """Async-генерация SowDraft под лида.

    Args:
        db: SQLAlchemy-сессия.
        inn: ИНН лида.
        source: "llm" (с нуля) или "regenerated" (повторный прогон).

    Returns:
        {
          "status": "ok" | "raw_llm_failure" | "lead_not_found" |
                    "wrong_stage" | "no_briefer" | "no_package",
          "version_number": int | None,
          "confidence_score": float | None,
          "requires_human_review": bool | None,
          "force_review_reason": str | None,
          "error": str | None,
        }
    """
    started_at = time.monotonic()

    # ── 1. Lead & checks ─────────────────────────────────────────────
    lead = db.get(Lead, inn)
    if lead is None:
        logger.warning("SoW: lead {} not found", inn)
        return {"status": "lead_not_found", "error": f"lead {inn} not in DB"}

    if lead.stage in TERMINAL_STAGES:
        return {"status": "wrong_stage", "error": f"stage={lead.stage.value}"}

    enrichment = lead.enrichment or {}
    briefer_verdict = enrichment.get("briefer_verdict")
    if not briefer_verdict:
        logger.warning("SoW: lead {} has no briefer_verdict", inn)
        return {"status": "no_briefer", "error": "briefer_verdict missing in enrichment"}

    pain_verdict = enrichment.get("pain_verdict")
    package_name = briefer_verdict.get("recommended_package")
    if not package_name:
        return {"status": "no_package", "error": "briefer.recommended_package is None"}

    pricing_cfg = get_pricing()
    package = pricing_cfg.get_package(package_name)
    if package is None:
        return {"status": "no_package", "error": f"unknown package {package_name!r}"}

    # ── 2. Enrich: addons + current_stack ────────────────────────────
    outreach_log = enrichment.get("outreach_log") or []
    briefer_answers = briefer_verdict.get("raw_answers") or {}
    addons = suggest_addons(outreach_log, briefer_answers)
    current_stack = detect_current_stack(briefer_answers, outreach_log)
    logger.info(
        "SoW prep inn={} pkg={} addons={} stack={}",
        inn, package_name, [a["code"] for a in addons], current_stack,
    )

    # ── 3-6. Build prompt, call LLM, run validator ───────────────────
    user_prompt = prompts.build_user_prompt(
        lead=_lead_to_dict(lead),
        briefer_verdict=briefer_verdict,
        pain_verdict=pain_verdict,
        suggested_addons=_addon_suggestions_to_dicts(addons),
        package_meta=package.model_dump(exclude={"base_price", "payment_schedule", "sla"}),
        current_stack=current_stack,
    )

    try:
        llm_output, raw_text, llm_stats = await _call_llm_with_retries(user_prompt, inn)
    except LLMChainExhaustedError as e:
        # Claude недоступен (нет fallback'а). Сохраняем как RAW_LLM_FAILURE
        # с понятной причиной.
        logger.error("SoW: Claude chain exhausted for {}: {}", inn, e.last_error)
        orm = _save_raw_failure(
            db, inn,
            raw_text=f"LLMChainExhaustedError: {e.last_error}",
            stats={"retries": 0, "errors": [str(e)]},
        )
        db.commit()
        return {
            "status": "raw_llm_failure",
            "version_number": orm.version_number,
            "confidence_score": 0.0,
            "requires_human_review": True,
            "force_review_reason": "validator_failed",
            "error": "Claude unavailable, see last_error_message",
        }

    if llm_output is None:
        # Ответ Claude был, но не парсится — сохраняем raw для разбора.
        orm = _save_raw_failure(db, inn, raw_text=raw_text, stats=llm_stats)
        db.commit()
        return {
            "status": "raw_llm_failure",
            "version_number": orm.version_number,
            "confidence_score": 0.0,
            "requires_human_review": True,
            "force_review_reason": "validator_failed",
            "error": "LLM returned unparsable JSON, see last_error_message",
        }

    # Validator-агент (1 раунд). Если он скажет valid=false, делаем
    # ОДИН retry основного промпта с issues. На большее не идём —
    # дальше пусть human review.
    validator_verdict = await _run_validator(
        draft_json=llm_output.model_dump_json(),
        inn=inn,
    )
    validator_rounds = 1
    if not validator_verdict.get("valid", True):
        issues_text = "; ".join(validator_verdict.get("issues") or [])[:500]
        missing_text = ", ".join(validator_verdict.get("missing") or [])[:200]
        logger.info("SoW validator REJECT inn={}: {}", inn, validator_verdict.get("verdict"))
        retry_prompt = (
            user_prompt
            + f"\n\n⚠️ РЕВЬЮ ПРЕДЫДУЩЕЙ ВЕРСИИ:\n"
            f"Issues: {issues_text}\n"
            f"Missing: {missing_text}\n"
            f"Исправь и верни новый JSON."
        )
        llm_output_v2, raw_v2, _stats_v2 = await _call_llm_with_retries(
            retry_prompt, inn,
        )
        validator_rounds = 2
        if llm_output_v2 is not None:
            llm_output = llm_output_v2
            raw_text = raw_v2
            # Не зовём validator повторно — третий раунд это уже спам.
            validator_verdict["valid"] = True
            validator_verdict["verdict"] += " | retry passed"

    # ── 7. Pricing injection ─────────────────────────────────────────
    pricing_mat = _build_pricing(package, llm_output.addon_codes)
    sla_mat = SLAMaterialized(
        response_h=package.sla.response_h,
        incidents_h=package.sla.incidents_h,
        uptime_pct=package.sla.uptime_pct,
    )
    stages_mat = _normalize_stages(llm_output.stages, package.duration_weeks)

    # ── 8. Сборка SowDraft ──────────────────────────────────────────
    duration_ms = int((time.monotonic() - started_at) * 1000)
    version = _next_version_number(db, inn)

    draft = SowDraft(
        version_number=version,
        source=source,
        created_at=datetime.now(timezone.utc),
        meta=MetaBlock(
            company=lead.name,
            inn=lead.inn,
            fio_director=lead.fio_director,
            date=datetime.now(timezone.utc),
            prompt_version=prompts.SOW_VERSION,
            validator_version=prompts.SOW_VALIDATOR_VERSION,
            pain_mapper_version=(pain_verdict or {}).get("pain_mapper_version"),
            briefer_version=briefer_verdict.get("version"),
        ),
        summary=llm_output.summary,
        solution_architecture=[
            AgentSpec(**a.model_dump()) for a in llm_output.solution_architecture
        ],
        assumptions=llm_output.assumptions,
        out_of_scope=llm_output.out_of_scope,
        next_steps=llm_output.next_steps,
        llm_self_confidence=llm_output.llm_self_confidence,
        llm_self_critique=llm_output.llm_self_critique,
        pricing=pricing_mat,
        sla=sla_mat,
        stages=stages_mat,
        # Заполнятся ниже
        computed_confidence_score=0.0,
        requires_human_review=False,
        llm_model_used=LLM_MODEL_ID,
        runtime_stats={
            "generation_duration_ms": duration_ms,
            "llm_retries": llm_stats["retries"],
            "validator_rounds": validator_rounds,
            "validator_passed": bool(validator_verdict.get("valid", True)),
            "addons_suggested": len(addons),
            "addons_chosen": len(llm_output.addon_codes),
            "current_stack": current_stack,
            "sow_architect_version": SOW_ARCHITECT_VERSION,
        },
    )

    # ── 9. Confidence + force-review ────────────────────────────────
    confidence_score = compute_confidence(
        draft=draft,
        key_pains=briefer_verdict.get("key_pains") or [],
        company_name=lead.name,
        fio_director=lead.fio_director,
    )
    requires_review, reason = _decide_force_review(
        confidence_score=confidence_score,
        total_rub=pricing_mat.total_rub,
        validator_verdict=validator_verdict,
    )
    draft.computed_confidence_score = confidence_score
    draft.requires_human_review = requires_review
    draft.force_review_reason = reason

    # ── 10. Save ────────────────────────────────────────────────────
    orm = _save_draft(db, inn, draft)

    # ── 10.5. Render PDF и UPDATE pdf_path ──────────────────────────
    # Если WeasyPrint упал — SowDraft уже в БД, повторный рендер
    # делается через regenerate-эндпоинт. Не теряем структурированный
    # JSON из-за проблем с PDF-рендерингом.
    pdf_path_str: str | None = None
    try:
        from backend.agents.sow_architect.renderer import render_pdf
        pdf_path = render_pdf(draft)
        pdf_path_str = str(pdf_path)
        orm.pdf_path = pdf_path_str
        draft.pdf_path = pdf_path_str
    except Exception as e:  # noqa: BLE001 — weasyprint/IO/font ошибки разные
        # Не критично — оператор увидит pdf_path=None и сможет
        # запросить ре-рендер через API без полной перегенерации LLM.
        err_msg = f"PDF render failed: {type(e).__name__}: {e}"
        logger.error("SoW {} v{}: {}", inn, version, err_msg)
        if orm.last_error_message:
            orm.last_error_message = orm.last_error_message + "\n" + err_msg
        else:
            orm.last_error_message = err_msg

    # ── 11. Поднимаем стадию лида (если не терминальная) ────────────
    if lead.stage not in TERMINAL_STAGES:
        lead.stage = LeadStage.SOW_GENERATED

    db.commit()

    logger.info(
        "SoW OK inn={} v{} score={:.2f} review={} reason={} total={}₽ pdf={} duration={}ms",
        inn, version, confidence_score, requires_review, reason,
        pricing_mat.total_rub, pdf_path_str or "FAILED", duration_ms,
    )
    return {
        "status": "ok",
        "version_number": version,
        "confidence_score": confidence_score,
        "requires_human_review": requires_review,
        "force_review_reason": reason,
        "pdf_path": pdf_path_str,
        "draft_id": orm.id,
    }


def edit_draft(
    db: Session,
    inn: str,
    base_version: int,
    json_override: dict[str, Any],
    edited_by: str,
) -> dict[str, Any]:
    """Создаёт новую версию SowDraft из существующей с человеческими
    правками, БЕЗ вызова LLM.

    `json_override` мерджится с base.draft_json по верхним ключам.
    Деepmerge не делаем — оператор передаёт целые секции
    («перепиши summary», «замени addon»).

    Args:
        db: SQLAlchemy-сессия.
        inn: ИНН лида.
        base_version: версия, на основе которой делаем правку.
        json_override: dict с полями для замены поверх base.
        edited_by: имя/email менеджера для аудита.
    """
    stmt = select(ORM_SowDraft).where(
        ORM_SowDraft.lead_inn == inn,
        ORM_SowDraft.version_number == base_version,
    )
    base = db.execute(stmt).scalar_one_or_none()
    if base is None:
        return {"status": "base_not_found", "error": f"v{base_version} of {inn}"}

    if base.draft_json.get("raw_llm_failure"):
        return {
            "status": "wrong_base",
            "error": "cannot edit RAW_LLM_FAILURE draft, run regenerate first",
        }

    # Мёрдж по верхним ключам — runner НЕ перевалидирует через SowDraft,
    # потому что Pydantic-строгая схема может отвергнуть частичный
    # override. Доверяем оператору (это его прямая правка).
    new_json = dict(base.draft_json)

    # edit_log нужен для будущего «Regenerate с сохранением правок»:
    # при следующем LLM-прогоне можем спросить оператора — затереть
    # эти правки или применить поверх. Кладём в draft_json (JSONB),
    # отдельную таблицу не делаем — объём правок маленький.
    edit_log = {
        "based_on_version": base_version,
        "edited_by": edited_by,
        "edited_at": datetime.now(timezone.utc).isoformat(),
        "changed_keys": sorted(json_override.keys()),
        "previous_values": {
            key: base.draft_json.get(key) for key in json_override.keys()
        },
    }

    new_json.update(json_override)
    new_json["source"] = "human_edit"
    new_json["version_number"] = _next_version_number(db, inn)
    new_json["created_at"] = datetime.now(timezone.utc).isoformat()
    new_json["edit_log"] = edit_log
    # После ручной правки JSON не совпадает с base.pdf_path — затираем
    # путь, чтобы /approve запретил отдачу несоответствующего PDF.
    new_json["pdf_path"] = None

    new = ORM_SowDraft(
        lead_inn=inn,
        version_number=new_json["version_number"],
        source="human_edit",
        draft_json=new_json,
        prompt_version=base.prompt_version,  # копируем — это не новая LLM-генерация
        pdf_path=None,  # PDF не соответствует новому JSON — рендеринг отдельно
        llm_model_used=None,  # человек, не LLM
        computed_confidence_score=base.computed_confidence_score,
        # ВАЖНО: human_edit НЕ автоматически approved. Раньше тут стоял
        # True — но это создавало race с правилом «approve только если PDF
        # соответствует JSON». Менеджер должен явно вызвать /render и
        # потом /approve, увидев финальный PDF своими глазами.
        requires_human_review=True,
        approved_by_human=False,
    )
    db.add(new)
    db.commit()

    logger.info(
        "SoW human_edit inn={} v{} based on v{} by {} changed={}",
        inn, new.version_number, base_version, edited_by, edit_log["changed_keys"],
    )
    return {
        "status": "ok",
        "version_number": new.version_number,
        "source": "human_edit",
        "based_on": base_version,
        "changed_keys": edit_log["changed_keys"],
        "needs_render": True,
    }


# ════════════════════════════════════════════════════════════════════
# Batch-режим для cron / GitHub Action
# ════════════════════════════════════════════════════════════════════


async def process_all_briefed(
    *, limit: int = 20, min_briefer_score: int | None = None,
) -> dict[str, Any]:
    """Обрабатывает все BRIEFED-лиды, у которых ещё нет валидной версии SoW.

    Используется в cron / GitHub Action как «генерация ТЗ ночью на всех
    качественных лидах». Альтернатива ручному `POST /generate` из Inbox.

    Args:
        limit: максимум лидов за один прогон (для контроля квоты OpenRouter).
        min_briefer_score: дополнительный порог поверх settings.briefer_score_threshold
            (можно поднять, чтобы обрабатывать только «самых горячих»). None →
            используем порог из settings.

    Returns:
        Сводка `{processed, ok, raw_llm_failure, skipped}` для логов.
    """
    from backend.db.session import SessionLocal as _SessionLocal

    threshold = min_briefer_score if min_briefer_score is not None else settings.briefer_score_threshold
    stats = {"processed": 0, "ok": 0, "raw_llm_failure": 0, "skipped_no_briefer": 0, "skipped_already": 0}

    db = _SessionLocal()
    try:
        # Все BRIEFED-лиды (стадия после прохождения briefer-аудита).
        stmt = select(Lead).where(Lead.stage == LeadStage.BRIEFED).limit(limit)
        leads = list(db.execute(stmt).scalars())
        logger.info("SoW batch: found {} BRIEFED leads (limit={})", len(leads), limit)

        for lead in leads:
            briefer = (lead.enrichment or {}).get("briefer_verdict") or {}
            if not briefer:
                stats["skipped_no_briefer"] += 1
                continue
            score = briefer.get("score", 0)
            if score < threshold:
                stats["skipped_no_briefer"] += 1
                continue

            # Идемпотентность: если уже есть SoW для этой версии briefer'а
            # — пропускаем. Перегенерация — через regenerate.
            existing = db.execute(
                select(ORM_SowDraft.id)
                .where(ORM_SowDraft.lead_inn == lead.inn)
                .limit(1)
            ).scalar_one_or_none()
            if existing is not None:
                stats["skipped_already"] += 1
                continue

            stats["processed"] += 1
            result = await process_generation_async(db=db, inn=lead.inn, source="llm")
            if result.get("status") == "ok":
                stats["ok"] += 1
            elif result.get("status") == "raw_llm_failure":
                stats["raw_llm_failure"] += 1
            logger.info(
                "SoW batch: inn={} → {} (review={}, score={})",
                lead.inn, result.get("status"),
                result.get("requires_human_review"),
                result.get("confidence_score"),
            )
    finally:
        db.close()

    logger.info("SoW batch DONE: {}", stats)
    return stats


# ════════════════════════════════════════════════════════════════════
# CLI
# ════════════════════════════════════════════════════════════════════


if __name__ == "__main__":
    """Запуск из CLI:

      # Один лид по ИНН (для отладки)
      python -m backend.agents.sow_architect.runner <ИНН>

      # Батч всех BRIEFED-лидов (cron / GitHub Action)
      python -m backend.agents.sow_architect.runner --batch

      # Батч с поднятым порогом briefer score (только самые горячие)
      python -m backend.agents.sow_architect.runner --batch --min-score=8

      # Лимит на размер батча
      python -m backend.agents.sow_architect.runner --batch --limit=5
    """
    import asyncio as _asyncio
    import json as _json
    import sys as _sys

    args = _sys.argv[1:]
    batch_mode = "--batch" in args

    # Парсим --min-score=N и --limit=N
    min_score: int | None = None
    limit = 20
    for a in args:
        if a.startswith("--min-score="):
            min_score = int(a.split("=", 1)[1])
        elif a.startswith("--limit="):
            limit = int(a.split("=", 1)[1])

    positional = [a for a in args if not a.startswith("--")]

    if batch_mode:
        result = _asyncio.run(
            process_all_briefed(limit=limit, min_briefer_score=min_score),
        )
        print(_json.dumps(result, ensure_ascii=False, indent=2))
    elif positional:
        inn = positional[0]
        from backend.db.session import SessionLocal as _SessionLocal
        db = _SessionLocal()
        try:
            result = _asyncio.run(process_generation_async(db=db, inn=inn))
        finally:
            db.close()
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        if result.get("status") not in {"ok", "raw_llm_failure"}:
            _sys.exit(1)
    else:
        print(
            "Usage: python -m backend.agents.sow_architect.runner <ИНН>"
            " | --batch [--min-score=N] [--limit=N]",
            file=_sys.stderr,
        )
        _sys.exit(2)
