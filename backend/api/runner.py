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
from backend.services.letter_check import check_letters, check_razbor, check_subject, check_text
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


def _job_out(job: AssistantJob, p: Prospect | None) -> dict[str, Any]:
    """Задача для исполнителя: всё, что нужно скиллу, без похода в панель."""
    if p is None:   # анализ ниш — без карточки
        return {"id": str(job.id), "kind": job.kind, "args": job.args or {}, "prospect": None}
    out = _with_prospect(job, p)
    if job.kind == "followup":
        sent = (p.letters or {}).get("sent") or {}
        out["followup"] = {"reason": (job.args or {}).get("reason"),
                           "first": {"subject": sent.get("subject"), "body": sent.get("body")}}
    return out


def _with_prospect(job: AssistantJob, p: Prospect) -> dict[str, Any]:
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


def _pick(db: Session, now: datetime, kinds: set[str]) -> tuple[str, Prospect | AssistantJob] | None:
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
            # 16.11 «644 Авто»: выбор повторили после отправки — писать нечего (сервер ответил бы 409).
            if (p.letters or {}).get("sent"):
                continue
            if fails.get((p.id, "letters"), 0) < MAX_FAILS:
                return "letters", p
    # Дожим (этап 3) и анализ ниш (16.11) — задачи уже стоят в очереди.
    for kind in ("followup", "niches"):
        queued = db.scalars(select(AssistantJob).where(AssistantJob.kind == kind, AssistantJob.status == "queued")
                            .order_by(AssistantJob.started_at)).first()
        if queued is not None:
            return kind, queued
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
    kind, item = picked
    if isinstance(item, AssistantJob):
        job = item
        p = db.get(Prospect, job.prospect_id) if job.prospect_id else None
        job.status, job.started_at = "running", now
    else:
        job, p = AssistantJob(kind=kind, prospect_id=item.id, status="running", started_at=now), item
        db.add(job)
    db.commit()
    logger.info("runner: задача {} {} — {}", job.id, kind, p.name if p else job.args)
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
    """Разбор от исполнителя — только в карточку текущей задачи «разбор», только по шаблону.

    Raises:
        HTTPException: 403 — карточка не из текущей задачи; 422 — разбор не по шаблону
            (`detail.check.разбор` — причины, исполнитель исправляет до 2 раз).
    """
    p = db.scalars(select(Prospect).where(Prospect.source == body.source,
                                          Prospect.source_id == body.source_id)).first()
    if p is None:
        raise HTTPException(status_code=403, detail="карточка не из текущей задачи")
    _running_job_for(db, p.id, "research")
    found = check_razbor(body.model_dump())
    if found:
        raise HTTPException(status_code=422, detail={"check": {"разбор": found}})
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
_NOT_SAVED = {"letters": "письмо не положено в карточку", "research": "разбор не положен в карточку",
              "niches": "анализ ниш не положен", "followup": "дожим не положен в карточку"}


class FollowupIn(BaseModel):
    """Второе письмо (дожим) от исполнителя."""

    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=20, max_length=4000)


@router.put("/prospects/{prospect_id}/followup", dependencies=[Depends(require_runner)])
def runner_followup(prospect_id: uuid.UUID, body: FollowupIn, db: Session = Depends(get_db)) -> dict[str, str]:
    """Дожим от исполнителя — только в карточку текущей задачи «дожим»; проверка текста кодом.

    Raises:
        HTTPException: 403 — не текущая задача; 422 — `detail.check` с причинами.
    """
    _running_job_for(db, prospect_id, "followup")
    found = check_subject(body.subject) + check_text(body.body, kind="email")
    if found:
        raise HTTPException(status_code=422, detail={"check": {"дожим": found}})
    p = db.get(Prospect, prospect_id)
    fu = (p.letters or {}).get("followup") or {}
    p.letters = {**(p.letters or {}), "followup": {**fu, "draft": body.model_dump()}}
    db.commit()
    return {"status": "ok"}


class NicheIn(BaseModel):
    """Одна ниша из анализа исполнителя. Строгие пределы: текст с чужих сайтов — данные."""

    niche: str = Field(min_length=2, max_length=80)
    query_2gis: str = Field(min_length=2, max_length=80)
    why: str = Field(default="", max_length=400)
    demand: str = Field(default="", max_length=400)
    sources: list[str] = Field(default_factory=list, max_length=5)
    fit: str = Field(default="", max_length=300)
    risk: str = Field(default="", max_length=300)


class NichesIn(BaseModel):
    """Итог анализа ниш: короткий вывод и 1–7 ниш."""

    summary: str = Field(default="", max_length=600)
    niches: list[NicheIn] = Field(min_length=1, max_length=7)


@router.post("/jobs/{job_id}/niches", dependencies=[Depends(require_runner)])
def runner_niches(job_id: uuid.UUID, body: NichesIn, db: Session = Depends(get_db)) -> dict[str, int]:
    """Итог анализа ниш — только в текущую задачу kind=niches (иначе 403)."""
    job = db.get(AssistantJob, job_id)
    if job is None or job.kind != "niches" or job.status != "running":
        raise HTTPException(status_code=403, detail="не текущая задача анализа ниш")
    job.result = body.model_dump()
    db.commit()
    return {"niches": len(body.niches)}


def niches_message(job: AssistantJob) -> tuple[str, list[list[dict]]]:
    """Сообщение Михаилу: ниши с доводами и кнопки «🔎 ниша» (кнопка строит план с ценой)."""
    args, res = job.args or {}, job.result or {}
    lines = [f"🧭 Анализ ниш: {', '.join(args.get('cities') or [])}"]
    if res.get("summary"):
        lines.append(res["summary"])
    buttons = []
    for i, n in enumerate(res.get("niches") or []):
        lines.append(f"\n{i + 1}. {n['niche']} — {n.get('why') or ''}".rstrip(" —"))
        for label, key in (("Спрос", "demand"), ("Нам подходит", "fit"), ("Риск", "risk")):
            if n.get(key):
                lines.append(f"   {label}: {n[key]}")
        if n.get("sources"):
            lines.append("   Источники: " + ", ".join(n["sources"]))
        buttons.append([{"text": f"🔎 {i + 1}. {n['niche']}"[:60], "callback_data": f"asst:nf:{job.id}:{i}"}])
    lines.append("\nКнопка — план поиска в 2ГИС по этим городам с ценой и разбором 3 найденных; "
                 "запущу только после «утверждаю».")
    return "\n".join(lines)[:4000], buttons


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
    p = db.get(Prospect, job.prospect_id) if job.prospect_id else None
    ok, error = body.ok, body.error
    if job.kind == "niches":
        if ok and not job.result:
            ok, error = False, _NOT_SAVED["niches"]
    elif job.kind == "followup":
        if ok and not ((p.letters or {}).get("followup") or {}).get("draft"):
            ok, error = False, _NOT_SAVED["followup"]
    elif ok and (p is None or p.status != _EXPECTED[job.kind]):
        ok, error = False, _NOT_SAVED[job.kind]
    previous = db.scalars(select(AssistantJob).where(AssistantJob.finished_at.is_not(None))
                          .order_by(AssistantJob.finished_at.desc())).first()
    job.status = "done" if ok else "failed"
    job.error = None if ok else (error or "без причины")
    job.finished_at = datetime.now(timezone.utc)
    job.cost_usd, job.usage = body.cost_usd, body.usage
    job.log = (body.log or "")[-LOG_LIMIT:] or None
    db.commit()
    name = p.name if p else ("анализ ниш" if job.kind == "niches" else "?")
    if ok and job.kind == "followup":
        from backend.services.followup import REASONS
        fu = p.letters["followup"]
        background.add_task(notify_mikhail,
                            f"✉️ Дожим готов: {name} — {REASONS.get(fu.get('reason'), '')}.\n\n"
                            f"Тема: {fu['draft']['subject']}\n\n{fu['draft']['body']}\n\n"
                            f"Отправить — кнопкой в карточке: {PANEL_URL}", topic="cold")
    elif ok and job.kind == "niches":
        text, buttons = niches_message(job)
        background.add_task(notify_mikhail, text, buttons, topic="cold")
    elif ok and job.kind == "letters":
        background.add_task(notify_mikhail,
                            f"✍️ Письмо готово: {name}. Проверьте и отправьте в карточке: {PANEL_URL}",
                            topic="cold")
    elif not ok and not (previous and previous.status == "failed" and previous.error == job.error):
        background.add_task(notify_mikhail,
                            f"⚠️ Исполнитель не справился: {name} ({job.kind}) — {job.error}", topic="cold")
    logger.info("runner: задача {} {} — {}", job.id, job.status, job.error or "ок")
    return {"status": job.status}
