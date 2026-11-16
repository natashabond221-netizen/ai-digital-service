"""Ручки исполнителя очереди разборов (ассистент, этап 1).

Исполнитель — Claude Code без интерфейса на VPS под пользователем `kp-runner`
(scripts/kp_runner.py). Он сам спрашивает следующую задачу: письмо по выбору
Михаила (`chosen`) раньше разбора очереди Hunter (`queued`).

Безопасность (спека 2026-11-13-assistant-design.md, §3а). Исполнитель читает чужие
сайты без присмотра человека, а на странице может быть спрятана инструкция для ИИ.
Поэтому его ключ `KP_RUNNER_TOKEN` открывает только этот роутер: очередь и запись
карточки ТЕКУЩЕЙ задачи. Отправки письма, мессенджера, Hunter здесь нет — пароль
панели (basic auth nginx на /leads) исполнителю не выдаётся.
"""
from __future__ import annotations

import hmac
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.api.leads import get_db
from backend.api.prospects import LettersIn, ProspectIn, ProspectOut, put_letters, upsert_prospect
from backend.core.settings import settings
from backend.db.models import AssistantJob, Prospect, ProspectStatus
from backend.services.letter_check import check_letters
from backend.services.assistant_bot import notify_mikhail
from backend.services.prospect_tracking import MSK

router = APIRouter(prefix="/runner", tags=["runner"])

PANEL_URL = "https://app.aidigitalservice.ru/"
MAX_FAILS = 2          # после стольких падений карточку исполнитель не берёт — ждёт Михаила
LOG_LIMIT = 20_000     # хвост вывода Claude в журнале, символов


def require_runner(authorization: str | None = Header(default=None)) -> None:
    """Пускает только исполнителя: Bearer KP_RUNNER_TOKEN.

    Raises:
        HTTPException: 503 — ключ на сервере не задан; 401 — нет ключа или чужой.
    """
    expected = settings.kp_runner_token
    if not expected:
        raise HTTPException(status_code=503, detail="KP_RUNNER_TOKEN не задан")
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="нужен ключ исполнителя")


def _utc(at: datetime) -> datetime:
    """SQLite отдаёт время без зоны; храним всегда UTC."""
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _job_out(job: AssistantJob, p: Prospect) -> dict[str, Any]:
    """Задача для исполнителя: всё, что нужно скиллу, без похода в панель."""
    return {
        "id": str(job.id), "kind": job.kind,
        "prospect": {
            "id": str(p.id), "source": p.source, "source_id": p.source_id, "name": p.name,
            "city": p.city, "website": p.website, "email": p.email, "phone": p.phone,
            "summary": p.summary, "razbor": p.razbor or {}, "razbor_md": p.razbor_md,
            "choice": p.choice,
        },
    }


def _expire_stale(db: Session, now: datetime) -> None:
    """Задачи дольше таймаута — упавшие: исполнитель умер на середине."""
    edge = now - timedelta(minutes=settings.kp_runner_job_timeout_min)
    for j in db.scalars(select(AssistantJob).where(AssistantJob.status == "running")).all():
        if _utc(j.started_at) < edge:
            j.status, j.error, j.finished_at = "failed", "timeout", now
            logger.warning("runner: задача {} зависла — считаю упавшей", j.id)
    db.commit()


def _pick(db: Session, now: datetime, kinds: set[str]) -> tuple[str, Prospect] | None:
    """Следующая работа: письмо по выбору, иначе разбор очереди в пределах лимита.

    Args:
        kinds: какие виды задач исполнитель сейчас берёт (letters, research).
    """
    fails = {(pid, kind): n for pid, kind, n in db.execute(
        select(AssistantJob.prospect_id, AssistantJob.kind, func.count())
        .where(AssistantJob.status == "failed")
        .group_by(AssistantJob.prospect_id, AssistantJob.kind))}

    if "letters" in kinds:
        for p in db.scalars(select(Prospect).where(Prospect.status == ProspectStatus.CHOSEN)
                            .order_by(Prospect.updated_at)).all():
            if fails.get((p.id, "letters"), 0) < MAX_FAILS:
                return "letters", p
    # Отмеченные Михаилом кнопкой «Разобрать» (16.11) — и на паузе, и сверх дневного лимита.
    queued = db.scalars(select(Prospect).where(Prospect.status == ProspectStatus.QUEUED,
                                               Prospect.website.is_not(None))).all()
    requested = sorted((p for p in queued if (p.razbor or {}).get("research_requested_at")),
                       key=lambda p: p.razbor["research_requested_at"])
    for p in requested:
        if fails.get((p.id, "research"), 0) < MAX_FAILS:
            return "research", p
    if "research" not in kinds:
        return None

    day_start = now.astimezone(MSK).replace(hour=0, minute=0, second=0, microsecond=0)
    done_today = sum(1 for at in db.scalars(select(AssistantJob.started_at)
                                            .where(AssistantJob.kind == "research"))
                     if _utc(at) >= day_start)
    if done_today >= settings.kp_runner_daily_limit:
        return None
    for p in db.scalars(select(Prospect)
                        .where(Prospect.status == ProspectStatus.QUEUED, Prospect.website.is_not(None))
                        .order_by(Prospect.email.is_(None), Prospect.created_at)).all():
        if fails.get((p.id, "research"), 0) < MAX_FAILS:
            return "research", p
    return None


@router.post("/jobs/claim", dependencies=[Depends(require_runner)])
def claim(kinds: str = Query(default="letters,research"),
          db: Session = Depends(get_db)) -> dict[str, Any]:
    """Отдаёт следующую задачу или `{"job": null}`; по одной за раз.

    `kinds=letters` — разборы очереди на паузе (решение Михаила 14.11: в очереди старые
    карточки, которые он не отбирал), письма по его кнопкам идут как обычно.

    Returns:
        `{"job": {...}}` — вид задачи и карточка целиком, или `{"job": None}`.
    """
    now = datetime.now(timezone.utc)
    _expire_stale(db, now)
    if db.scalars(select(AssistantJob).where(AssistantJob.status == "running")).first():
        return {"job": None}
    picked = _pick(db, now, set(kinds.split(",")))
    if picked is None:
        return {"job": None}
    kind, p = picked
    job = AssistantJob(kind=kind, prospect_id=p.id, status="running", started_at=now)
    db.add(job)
    db.commit()
    logger.info("runner: задача {} {} — {}", job.id, kind, p.name)
    return {"job": _job_out(job, p)}


def _running_job_for(db: Session, prospect_id: uuid.UUID, kind: str) -> AssistantJob:
    """Задача, ради которой исполнитель пишет в карточку; иначе 403.

    Ключ исполнителя мог бы переписать любой разбор (вставка с чужого сайта),
    поэтому писать можно только в карточку своей текущей задачи.
    """
    job = db.scalars(select(AssistantJob).where(
        AssistantJob.status == "running", AssistantJob.prospect_id == prospect_id,
        AssistantJob.kind == kind)).first()
    if job is None:
        raise HTTPException(status_code=403, detail="карточка не из текущей задачи")
    return job


@router.post("/prospects", response_model=ProspectOut, dependencies=[Depends(require_runner)])
def runner_upsert(body: ProspectIn, background: BackgroundTasks,
                  db: Session = Depends(get_db)) -> ProspectOut:
    """Разбор от исполнителя — только в карточку текущей задачи «разбор».

    Raises:
        HTTPException: 403 — карточка не из текущей задачи.
    """
    p = db.scalars(select(Prospect).where(Prospect.source == body.source,
                                          Prospect.source_id == body.source_id)).first()
    if p is None:
        raise HTTPException(status_code=403, detail="карточка не из текущей задачи")
    _running_job_for(db, p.id, "research")
    return upsert_prospect(body, background, db)


@router.put("/prospects/{prospect_id}/letters", response_model=ProspectOut,
            dependencies=[Depends(require_runner)])
def runner_letters(prospect_id: uuid.UUID, body: LettersIn, db: Session = Depends(get_db)) -> ProspectOut:
    """Письмо и КП от исполнителя — только в карточку текущей задачи «письмо».

    Raises:
        HTTPException: 403 — карточка не из текущей задачи; 422 — текст не прошёл
            проверку (`detail.check`: причины по вариантам).
    """
    _running_job_for(db, prospect_id, "letters")
    found = check_letters(body.model_dump())
    if found:
        # Исполнитель получает причины и переписывает (scripts/kp_runner.py, до 2 раз).
        raise HTTPException(status_code=422, detail={"check": found})
    return put_letters(prospect_id, body, db)


class FinishIn(BaseModel):
    """Итог запуска: успех или причина, цена и токены от `claude -p --output-format json`."""

    ok: bool
    error: str | None = Field(default=None, max_length=2000)
    cost_usd: float | None = None
    usage: dict[str, Any] | None = None
    log: str | None = None


_EXPECTED = {"letters": ProspectStatus.DRAFTED, "research": ProspectStatus.RESEARCHED}
_NOT_SAVED = {"letters": "письмо не положено в карточку", "research": "разбор не положен в карточку"}


@router.post("/jobs/{job_id}/finish", dependencies=[Depends(require_runner)])
def finish(job_id: uuid.UUID, body: FinishIn, background: BackgroundTasks,
           db: Session = Depends(get_db)) -> dict[str, str]:
    """Закрывает задачу и сообщает Михаилу: «письмо готово» или причину падения.

    «Успех», после которого карточка не сменила статус, — падение: скилл не положил
    результат. Падение с той же причиной, что и прошлое, не повторяем в Telegram
    (кончился лимит подписки — одно сообщение, а не по каждой карточке).

    Raises:
        HTTPException: 404 — нет задачи; 409 — уже завершена.
    """
    job = db.get(AssistantJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job_not_found")
    if job.status != "running":
        raise HTTPException(status_code=409, detail="already_finished")
    p = db.get(Prospect, job.prospect_id)
    ok, error = body.ok, body.error
    if ok and (p is None or p.status != _EXPECTED[job.kind]):
        ok, error = False, _NOT_SAVED[job.kind]
    previous = db.scalars(select(AssistantJob).where(AssistantJob.finished_at.is_not(None))
                          .order_by(AssistantJob.finished_at.desc())).first()
    job.status = "done" if ok else "failed"
    job.error = None if ok else (error or "без причины")
    job.finished_at = datetime.now(timezone.utc)
    job.cost_usd, job.usage = body.cost_usd, body.usage
    job.log = (body.log or "")[-LOG_LIMIT:] or None
    db.commit()
    name = p.name if p else "?"
    if ok and job.kind == "letters":
        background.add_task(notify_mikhail,
                            f"✍️ Письмо готово: {name}. Проверьте и отправьте в карточке: {PANEL_URL}")
    elif not ok and not (previous and previous.status == "failed" and previous.error == job.error):
        background.add_task(notify_mikhail,
                            f"⚠️ Исполнитель не справился: {name} ({job.kind}) — {job.error}")
    logger.info("runner: задача {} {} — {}", job.id, job.status, job.error or "ок")
    return {"status": job.status}
