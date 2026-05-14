"""REST API для SoW-Architect (Sprint 6).

Эндпоинты — слой между HTTP и `backend.agents.sow_architect.runner`.
Никакой бизнес-логики здесь: только валидация ввода, авторизация,
прокидка в runner и сериализация ответа.

Принципы:
  - «Толстый API»: runner делает всю работу (LLM, pricing, save).
    UI/Streamlit только полирует ответ.
  - Async-генерация: `POST /generate` сразу возвращает `{job_id}`,
    реальный pipeline — в FastAPI BackgroundTasks. Polling через
    `GET /jobs/{job_id}`.
  - Path traversal protection: `pdf_path` проверяется на принадлежность
    к `OUTPUTS_DIR.resolve()` перед каждой отдачей файла.
  - Approve-gate: нельзя approve, если pdf_path не соответствует JSON
    (например, после human_edit без render).
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path as PathParam
from fastapi.responses import FileResponse
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agents.sow_architect import runner as sow_runner
from backend.agents.sow_architect.renderer import OUTPUTS_DIR, render_pdf
from backend.agents.sow_architect.schema import SowDraft
from backend.db.models import Lead, LeadStage, SowDraft as ORM_SowDraft
from backend.db.session import SessionLocal

router = APIRouter(prefix="/leads/{inn}/sow", tags=["sow"])


# ════════════════════════════════════════════════════════════════════
# DI: DB session
# ════════════════════════════════════════════════════════════════════

def get_db() -> Session:
    """FastAPI-зависимость: сессия на запрос, закрывается по выходу."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ════════════════════════════════════════════════════════════════════
# In-memory job tracker
# ════════════════════════════════════════════════════════════════════
#
# Чтобы UI мог понимать «упало или ещё крутится», ведём словарь
# `_active_jobs: {inn -> set[job_id]}`. job_id = sow_drafts.id, но
# до коммита runner'а его ещё нет в БД. Поэтому используем
# уникальный временный id (counter) — после коммита runner запишет
# реальный id, и job_id остаётся синхронизированным.
#
# Ограничения:
#   - не выживает рестарт процесса (это OK: runner всё равно
#     закоммитит в БД, при рестарте «забытые» задачи можно увидеть
#     по lead.stage = BRIEFED + отсутствующей записи sow_drafts).
#   - не работает между процессами (multi-worker uvicorn).
#     Для single-worker dev-окружения этого достаточно.

_jobs_lock = asyncio.Lock()
_active_jobs: dict[int, dict[str, Any]] = {}
# job_id (int, временный) → {inn, started_at, status, result, error}.
_next_job_id = 1


async def _register_job(inn: str) -> int:
    global _next_job_id
    async with _jobs_lock:
        jid = _next_job_id
        _next_job_id += 1
        _active_jobs[jid] = {
            "inn": inn,
            "started_at": datetime.utcnow().isoformat(),
            "status": "running",
            "result": None,
            "error": None,
        }
        return jid


async def _finish_job(job_id: int, *, result: dict[str, Any] | None = None, error: str | None = None) -> None:
    async with _jobs_lock:
        if job_id in _active_jobs:
            _active_jobs[job_id]["status"] = "failed" if error else "done"
            _active_jobs[job_id]["result"] = result
            _active_jobs[job_id]["error"] = error
            _active_jobs[job_id]["finished_at"] = datetime.utcnow().isoformat()


# ════════════════════════════════════════════════════════════════════
# Path traversal protection
# ════════════════════════════════════════════════════════════════════

_OUTPUTS_DIR_RESOLVED = OUTPUTS_DIR.resolve()


def _safe_pdf_path(pdf_path_str: str | None) -> Path | None:
    """Резолвит pdf_path, проверяет что он внутри OUTPUTS_DIR.

    Защита от Path Traversal: если по какой-то причине в `pdf_path`
    оказался относительный путь типа `../../etc/passwd`, файл не
    отдадим — вернём None, и endpoint бросит 404.

    Returns:
        Абсолютный Path, если безопасен и существует, иначе None.
    """
    if not pdf_path_str:
        return None
    try:
        candidate = Path(pdf_path_str).resolve()
    except (OSError, RuntimeError):
        return None
    # Path.is_relative_to (3.9+) — есть в нашем Python 3.10+.
    try:
        candidate.relative_to(_OUTPUTS_DIR_RESOLVED)
    except ValueError:
        logger.warning("PATH TRAVERSAL ATTEMPT: pdf_path={!r}", pdf_path_str)
        return None
    if not candidate.is_file():
        return None
    return candidate


# ════════════════════════════════════════════════════════════════════
# Pydantic — схемы запросов/ответов
# ════════════════════════════════════════════════════════════════════


class GenerateRequest(BaseModel):
    """Тело POST /generate. Пока без полей — runner всё берёт из БД."""
    pass


class GenerateResponse(BaseModel):
    job_id: int
    status: str = Field(description="`running` сразу после старта BackgroundTask")
    inn: str


class JobStatusResponse(BaseModel):
    job_id: int
    inn: str
    status: str = Field(description="`running` | `done` | `failed` | `unknown`")
    started_at: str | None = None
    finished_at: str | None = None
    result: dict[str, Any] | None = None
    error: str | None = None


class VersionSummary(BaseModel):
    """Запись в списке версий для Inbox-карточки."""
    model_config = ConfigDict(from_attributes=True)

    version_number: int
    source: str
    prompt_version: str | None
    pdf_path: str | None
    pdf_available: bool
    llm_model_used: str | None
    computed_confidence_score: float
    requires_human_review: bool
    approved_by_human: bool
    approved_by: str | None
    approved_at: datetime | None
    last_error_message: str | None
    created_at: datetime


class VersionsListResponse(BaseModel):
    inn: str
    total: int
    items: list[VersionSummary]


class VersionDetailResponse(BaseModel):
    """Полный JSON версии (для UI «открыть карточку SoW»)."""
    inn: str
    version_number: int
    source: str
    prompt_version: str | None
    pdf_available: bool
    draft_json: dict[str, Any]
    computed_confidence_score: float
    requires_human_review: bool
    approved_by_human: bool
    last_error_message: str | None
    created_at: datetime


class EditRequest(BaseModel):
    """POST /{version}/edit — точечная правка JSON без LLM."""
    json_override: dict[str, Any] = Field(
        description="Верхнеуровневые поля SowDraft, которые будут перезаписаны",
    )
    edited_by: str = Field(min_length=1, max_length=128)


class ApproveRequest(BaseModel):
    approved_by: str = Field(min_length=1, max_length=128)


class SimpleStatus(BaseModel):
    status: str
    version_number: int | None = None
    pdf_path: str | None = None
    pdf_available: bool = False
    message: str | None = None


# ════════════════════════════════════════════════════════════════════
# Helpers
# ════════════════════════════════════════════════════════════════════


def _get_lead_or_404(db: Session, inn: str) -> Lead:
    lead = db.get(Lead, inn)
    if lead is None:
        raise HTTPException(status_code=404, detail=f"Lead {inn} not found")
    return lead


def _get_version_or_404(db: Session, inn: str, version: int) -> ORM_SowDraft:
    stmt = select(ORM_SowDraft).where(
        ORM_SowDraft.lead_inn == inn,
        ORM_SowDraft.version_number == version,
    )
    orm = db.execute(stmt).scalar_one_or_none()
    if orm is None:
        raise HTTPException(
            status_code=404,
            detail=f"SoW v{version} for lead {inn} not found",
        )
    return orm


def _to_version_summary(orm: ORM_SowDraft) -> VersionSummary:
    return VersionSummary(
        version_number=orm.version_number,
        source=orm.source,
        prompt_version=orm.prompt_version,
        pdf_path=orm.pdf_path,
        pdf_available=_safe_pdf_path(orm.pdf_path) is not None,
        llm_model_used=orm.llm_model_used,
        computed_confidence_score=orm.computed_confidence_score,
        requires_human_review=orm.requires_human_review,
        approved_by_human=orm.approved_by_human,
        approved_by=orm.approved_by,
        approved_at=orm.approved_at,
        last_error_message=orm.last_error_message,
        created_at=orm.created_at,
    )


# ════════════════════════════════════════════════════════════════════
# Background-задача для /generate
# ════════════════════════════════════════════════════════════════════


async def _run_generation_bg(job_id: int, inn: str, source: str) -> None:
    """Запускает sow_runner.process_generation_async внутри BackgroundTasks.

    Создаёт свою сессию БД (та, что в endpoint, уже закрыта к моменту
    выполнения BG-задачи).
    """
    db = SessionLocal()
    try:
        result = await sow_runner.process_generation_async(
            db=db, inn=inn, source=source,
        )
        await _finish_job(job_id, result=result)
        logger.info("SoW job {} done: inn={} status={}", job_id, inn, result.get("status"))
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
        logger.exception("SoW job {} failed: inn={} {}", job_id, inn, err)
        await _finish_job(job_id, error=err)
    finally:
        db.close()


# ════════════════════════════════════════════════════════════════════
# Endpoints
# ════════════════════════════════════════════════════════════════════


@router.post(
    "/generate",
    response_model=GenerateResponse,
    summary="Запустить генерацию SoW (async)",
)
async def post_generate(
    background: BackgroundTasks,
    inn: str = PathParam(..., min_length=10, max_length=12),
    db: Session = Depends(get_db),
) -> GenerateResponse:
    """Стартует генерацию SoW для лида в стадии BRIEFED. Возвращает job_id.

    Реальная работа — в `_run_generation_bg`. UI polling'ует
    `GET /jobs/{job_id}` (или просто проверяет `GET /versions`).
    """
    lead = _get_lead_or_404(db, inn)

    if lead.stage in sow_runner.TERMINAL_STAGES:
        raise HTTPException(
            status_code=409,
            detail=f"Lead is in terminal stage: {lead.stage.value}",
        )

    job_id = await _register_job(inn)
    background.add_task(_run_generation_bg, job_id, inn, "llm")

    return GenerateResponse(job_id=job_id, status="running", inn=inn)


@router.post(
    "/regenerate",
    response_model=GenerateResponse,
    summary="Перегенерация SoW (новая версия через LLM)",
)
async def post_regenerate(
    background: BackgroundTasks,
    inn: str = PathParam(..., min_length=10, max_length=12),
    db: Session = Depends(get_db),
) -> GenerateResponse:
    """То же, что /generate, но `source='regenerated'`. Старые версии
    остаются в БД нетронутыми (историчность цен / промптов)."""
    _get_lead_or_404(db, inn)
    job_id = await _register_job(inn)
    background.add_task(_run_generation_bg, job_id, inn, "regenerated")
    return GenerateResponse(job_id=job_id, status="running", inn=inn)


@router.get(
    "/jobs/{job_id}",
    response_model=JobStatusResponse,
    summary="Статус background-задачи генерации",
)
async def get_job_status(
    job_id: int,
    inn: str = PathParam(..., min_length=10, max_length=12),
) -> JobStatusResponse:
    """Polling-эндпоинт для UI. Возвращает `unknown` если задача не
    найдена в трекере (рестарт процесса или старый job_id)."""
    async with _jobs_lock:
        job = _active_jobs.get(job_id)
        if job is None:
            return JobStatusResponse(job_id=job_id, inn=inn, status="unknown")
        # Защита от cross-tenant: job_id из чужого лида — 404.
        if job["inn"] != inn:
            raise HTTPException(status_code=404, detail="Job not found for this lead")
        return JobStatusResponse(
            job_id=job_id,
            inn=inn,
            status=job["status"],
            started_at=job.get("started_at"),
            finished_at=job.get("finished_at"),
            result=job.get("result"),
            error=job.get("error"),
        )


@router.get(
    "/versions",
    response_model=VersionsListResponse,
    summary="Список всех версий SoW для лида",
)
def list_versions(
    inn: str = PathParam(..., min_length=10, max_length=12),
    db: Session = Depends(get_db),
) -> VersionsListResponse:
    _get_lead_or_404(db, inn)
    stmt = (
        select(ORM_SowDraft)
        .where(ORM_SowDraft.lead_inn == inn)
        .order_by(ORM_SowDraft.version_number.desc())
    )
    rows = list(db.execute(stmt).scalars())
    return VersionsListResponse(
        inn=inn,
        total=len(rows),
        items=[_to_version_summary(r) for r in rows],
    )


@router.get(
    "/{version}",
    response_model=VersionDetailResponse,
    summary="Полная карточка одной версии",
)
def get_version(
    version: int,
    inn: str = PathParam(..., min_length=10, max_length=12),
    db: Session = Depends(get_db),
) -> VersionDetailResponse:
    orm = _get_version_or_404(db, inn, version)
    return VersionDetailResponse(
        inn=inn,
        version_number=orm.version_number,
        source=orm.source,
        prompt_version=orm.prompt_version,
        pdf_available=_safe_pdf_path(orm.pdf_path) is not None,
        draft_json=orm.draft_json,
        computed_confidence_score=orm.computed_confidence_score,
        requires_human_review=orm.requires_human_review,
        approved_by_human=orm.approved_by_human,
        last_error_message=orm.last_error_message,
        created_at=orm.created_at,
    )


@router.get(
    "/{version}/pdf",
    summary="Скачать PDF конкретной версии",
    response_class=FileResponse,
)
def get_version_pdf(
    version: int,
    inn: str = PathParam(..., min_length=10, max_length=12),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Отдаёт PDF. Path traversal-protected: путь обязан резолвиться
    в `outputs/sow/`. Кросс-чтение чужих файлов невозможно."""
    orm = _get_version_or_404(db, inn, version)
    safe_path = _safe_pdf_path(orm.pdf_path)
    if safe_path is None:
        raise HTTPException(
            status_code=404,
            detail=(
                "PDF not available for this version. "
                "Run POST /sow/{version}/render if JSON exists but PDF is missing."
            ),
        )
    filename = f"sow_{inn}_v{version}.pdf"
    return FileResponse(
        path=safe_path,
        media_type="application/pdf",
        filename=filename,
    )


@router.post(
    "/{version}/edit",
    response_model=SimpleStatus,
    summary="Точечная правка JSON без вызова LLM",
)
def post_edit_version(
    version: int,
    payload: EditRequest,
    inn: str = PathParam(..., min_length=10, max_length=12),
    db: Session = Depends(get_db),
) -> SimpleStatus:
    """Создаёт новую human_edit-версию из указанной. PDF после правки
    НЕ существует (pdf_path=None); approve будет запрещён до /render."""
    _get_lead_or_404(db, inn)
    _get_version_or_404(db, inn, version)  # 404 если базовой версии нет

    result = sow_runner.edit_draft(
        db=db,
        inn=inn,
        base_version=version,
        json_override=payload.json_override,
        edited_by=payload.edited_by,
    )
    if result["status"] != "ok":
        raise HTTPException(status_code=409, detail=result.get("error", "edit failed"))

    return SimpleStatus(
        status="ok",
        version_number=result["version_number"],
        pdf_path=None,
        pdf_available=False,
        message=(
            "Edit committed as new version. "
            f"Changed keys: {result.get('changed_keys')}. "
            "Call POST /{version}/render to produce PDF before approve."
        ),
    )


@router.post(
    "/{version}/render",
    response_model=SimpleStatus,
    summary="Повторно отрендерить PDF без вызова LLM",
)
def post_render_version(
    version: int,
    inn: str = PathParam(..., min_length=10, max_length=12),
    db: Session = Depends(get_db),
) -> SimpleStatus:
    """Берёт существующий draft_json, прогоняет через WeasyPrint,
    обновляет pdf_path. Используется:
      — после human_edit (PDF не совпадает с JSON);
      — если первичный рендер упал (last_error_message содержит PDF render failed).
    """
    orm = _get_version_or_404(db, inn, version)

    if orm.draft_json.get("raw_llm_failure"):
        raise HTTPException(
            status_code=409,
            detail="Cannot render RAW_LLM_FAILURE draft. Run /regenerate instead.",
        )

    # Восстанавливаем SowDraft из JSON для рендерера
    try:
        draft = SowDraft.model_validate(orm.draft_json)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(
            status_code=500,
            detail=f"Stored draft_json is not valid SowDraft: {type(e).__name__}: {e}",
        )

    try:
        pdf_path = render_pdf(draft)
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
        logger.error("SoW /render failed: inn={} v={} {}", inn, version, err)
        raise HTTPException(status_code=500, detail=f"PDF render failed: {err}") from e

    pdf_path_str = str(pdf_path)
    orm.pdf_path = pdf_path_str
    # Обновим pdf_path и в draft_json, чтобы JSON и БД были консистентны
    new_json = dict(orm.draft_json)
    new_json["pdf_path"] = pdf_path_str
    orm.draft_json = new_json
    db.commit()

    return SimpleStatus(
        status="ok",
        version_number=version,
        pdf_path=pdf_path_str,
        pdf_available=True,
        message="PDF re-rendered and saved. Now eligible for /approve.",
    )


@router.post(
    "/{version}/approve",
    response_model=SimpleStatus,
    summary="Утверждение версии менеджером",
)
def post_approve_version(
    version: int,
    payload: ApproveRequest,
    inn: str = PathParam(..., min_length=10, max_length=12),
    db: Session = Depends(get_db),
) -> SimpleStatus:
    """Approve-gate: версия не утверждается, если PDF не совпадает с JSON.

    Защита: запрещаем approve если `pdf_path=None` или файл недоступен.
    Менеджер должен сначала вызвать `/render`, чтобы PDF соответствовал
    тому JSON, который сейчас в БД. Иначе клиент увидит документ, не
    соответствующий утверждённой версии.
    """
    orm = _get_version_or_404(db, inn, version)

    if orm.approved_by_human:
        return SimpleStatus(
            status="ok",
            version_number=version,
            pdf_path=orm.pdf_path,
            pdf_available=_safe_pdf_path(orm.pdf_path) is not None,
            message=f"Already approved by {orm.approved_by} at {orm.approved_at}",
        )

    if orm.draft_json.get("raw_llm_failure"):
        raise HTTPException(
            status_code=409,
            detail="Cannot approve RAW_LLM_FAILURE draft. Run /regenerate first.",
        )

    safe_path = _safe_pdf_path(orm.pdf_path)
    if safe_path is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Cannot approve: PDF does not match current JSON. "
                "Call POST /{version}/render first to produce PDF for the current draft."
            ),
        )

    orm.approved_by_human = True
    orm.approved_by = payload.approved_by
    orm.approved_at = datetime.utcnow()
    # После approve красная плашка не нужна.
    orm.requires_human_review = False

    db.commit()

    logger.info(
        "SoW approved: inn={} v{} by {} pdf={}",
        inn, version, payload.approved_by, orm.pdf_path,
    )
    return SimpleStatus(
        status="ok",
        version_number=version,
        pdf_path=orm.pdf_path,
        pdf_available=True,
        message=f"Approved by {payload.approved_by}. Ready for outreach.",
    )
