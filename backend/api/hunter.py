"""REST API для Hunter — запуск из UI, прогресс, история, справочники."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agents.hunter.jobs import run_hunter_job
from backend.agents.hunter.niche_presets import NICHE_PRESETS
from backend.db import session as _session_module
from backend.core.settings import settings
from backend.db.models import HunterJob, Region

router = APIRouter(prefix="/hunter", tags=["hunter"])


# ---------- DI ----------

def get_db() -> Session:
    """Dependency: открыть и закрыть сессию БД."""
    db = _session_module.SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------- Schemas ----------

class HunterRunIn(BaseModel):
    okveds: list[str] = Field(..., min_length=1)
    region_kladr: str = Field(..., min_length=13, max_length=13)
    count_per_okved: int = Field(100, ge=1, le=1000)
    enrich: bool = True
    niche_preset_key: str | None = None  # Sprint 15: Site Reality Check


class HunterRunOut(BaseModel):
    job_id: uuid.UUID


class HunterJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str
    params: dict[str, Any]
    stats: dict[str, Any]
    started_at: datetime
    last_seen_at: datetime
    finished_at: datetime | None = None
    error_msg: str | None = None


class RegionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    kladr_id: str
    name: str
    federal_district: str | None = None


class NichePresetOut(BaseModel):
    key: str
    label: str
    okveds: list[str]
    description: str


# ---------- Endpoints ----------

@router.post("/run", response_model=HunterRunOut, status_code=202)
def run(
    payload: HunterRunIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> HunterRunOut:
    """Запустить Hunter-задачу в фоне.

    Args:
        payload: параметры поиска (ОКВЭД, регион, лимит).
        background_tasks: FastAPI BackgroundTasks для фонового запуска.
        db: сессия БД.

    Returns:
        HunterRunOut с UUID созданной задачи.

    Raises:
        HTTPException 409: если уже есть running-задача.
        HTTPException 422: если region_kladr не найден в справочнике.
    """
    # 1. Защита от двойного запуска.
    running = db.execute(
        select(HunterJob).where(HunterJob.status == "running").limit(1)
    ).scalar_one_or_none()
    if running is not None:
        raise HTTPException(
            status_code=409,
            detail=f"Another Hunter job is already running: {running.id}",
        )

    # 2. Валидация региона.
    region = db.get(Region, payload.region_kladr)
    if region is None:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown region_kladr: {payload.region_kladr}",
        )

    # 3. Создаём job.
    job = HunterJob(
        id=uuid.uuid4(),
        status="running",
        params=payload.model_dump(),
        stats={},
    )
    db.add(job)
    db.commit()

    # 4. Стартуем BackgroundTask.
    background_tasks.add_task(
        run_hunter_job,
        job_id=job.id,
        okveds=payload.okveds,
        region_kladr=payload.region_kladr,
        count_per_okved=payload.count_per_okved,
        enrich=payload.enrich,
        niche_preset_key=payload.niche_preset_key,
    )

    return HunterRunOut(job_id=job.id)


@router.get("/jobs", response_model=list[HunterJobOut])
def list_jobs(
    status: str | None = Query(None),
    limit: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[HunterJobOut]:
    """Список Hunter-задач, отсортированный по дате начала (новые первые).

    Args:
        status: опциональный фильтр по статусу (running/done/failed).
        limit: максимальное число записей.
        db: сессия БД.

    Returns:
        Список HunterJobOut.
    """
    stmt = select(HunterJob).order_by(HunterJob.started_at.desc())
    if status is not None:
        stmt = stmt.where(HunterJob.status == status)
    stmt = stmt.limit(limit)
    rows = db.execute(stmt).scalars().all()
    return [HunterJobOut.model_validate(r) for r in rows]


@router.get("/jobs/{job_id}", response_model=HunterJobOut)
def get_job(job_id: uuid.UUID, db: Session = Depends(get_db)) -> HunterJobOut:
    """Получить Hunter-задачу по UUID.

    Args:
        job_id: UUID задачи.
        db: сессия БД.

    Returns:
        HunterJobOut.

    Raises:
        HTTPException 404: если задача не найдена.
    """
    job = db.get(HunterJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return HunterJobOut.model_validate(job)


@router.get("/regions", response_model=list[RegionOut])
def list_regions(db: Session = Depends(get_db)) -> list[RegionOut]:
    """Список регионов из справочника, отсортированный по названию.

    Args:
        db: сессия БД.

    Returns:
        Список RegionOut.
    """
    rows = db.execute(select(Region).order_by(Region.name)).scalars().all()
    return [RegionOut.model_validate(r) for r in rows]


@router.get("/niche-presets", response_model=list[NichePresetOut])
def list_niche_presets() -> list[NichePresetOut]:
    """Список пресетов ниш (константы из niche_presets.py).

    Returns:
        Список NichePresetOut.
    """
    return [NichePresetOut(**p) for p in NICHE_PRESETS]


# ─── 03.11.2026: «Найти по картам» — 2ГИС через Apify → очередь разборов ───


class MapsRunIn(BaseModel):
    """Прогон по картам: ниша словами, города, карточек на город."""

    niche: str = Field(min_length=3, max_length=120)
    cities: list[str] = Field(min_length=1, max_length=10)
    per_city: int = Field(default=30, ge=10, le=200)  # 03.11: 4 города × 30 ≈ $0.92 — в дневной лимит $1
    sources: list[Literal["2gis", "yandex"]] = Field(default=["2gis"], min_length=1)
    country: Literal["ru", "kz", "kg", "uz", "by", "am", "az", "ge", "tj"] = "ru"
    only_site: bool = True


class MapsRunOut(BaseModel):
    job_id: uuid.UUID
    estimate_usd: float


@router.get("/maps-estimate")
def maps_estimate(cities: int = 1, per_city: int = 50, sources: int = 1) -> dict[str, float]:
    """Верхняя оценка стоимости прогона — панель показывает её до кнопки."""
    from backend.sources.apify_2gis_search import estimate_usd
    return {"estimate_usd": round(estimate_usd(cities, per_city) * sources, 2),
            "daily_budget_usd": settings.apify_daily_budget_usd}


@router.post("/maps-jobs", response_model=MapsRunOut, status_code=202)
def run_maps(payload: MapsRunIn, background_tasks: BackgroundTasks,
             db: Session = Depends(get_db)) -> MapsRunOut:
    """Запускает поиск по картам в фоне. Кнопка в панели = разрешение на трату.

    Raises:
        HTTPException 409: уже идёт прогон Hunter.
        HTTPException 503: нет ключа Apify.
    """
    from backend.agents.hunter.maps_runner import run_maps_job
    from backend.sources.apify_2gis_search import estimate_usd
    if not settings.apify_token:
        raise HTTPException(status_code=503, detail="apify_token_missing")
    running = db.execute(select(HunterJob).where(HunterJob.status == "running").limit(1)).scalar_one_or_none()
    if running is not None:
        raise HTTPException(status_code=409, detail=f"Another Hunter job is already running: {running.id}")
    cities = [c.strip() for c in payload.cities if c.strip()]
    job = HunterJob(id=uuid.uuid4(), status="running",
                    params={"mode": "maps", "niche": payload.niche.strip(), "cities": cities,
                            "per_city": payload.per_city, "sources": list(payload.sources),
                            "country": payload.country, "only_site": payload.only_site},
                    stats={"mode": "maps"})
    db.add(job)
    db.commit()
    background_tasks.add_task(run_maps_job, job_id=job.id, niche=payload.niche.strip(),
                              cities=cities, per_city=payload.per_city, sources=tuple(payload.sources),
                              country=payload.country, only_site=payload.only_site)
    return MapsRunOut(job_id=job.id,
                      estimate_usd=round(estimate_usd(len(cities), payload.per_city) * len(payload.sources), 2))
