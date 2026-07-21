"""API клипа к песне: запуск сборки, прогресс и защищённая выдача файла."""
from __future__ import annotations

import asyncio
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import (APIRouter, BackgroundTasks, Depends, File, Form,
                     HTTPException, UploadFile)
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.clip_job import create_clip_job, run_clip_job
from backend.core import clip_signing
from backend.core.image_validation import (EXT_BY_FORMAT, PhotoRejected,
                                           validate_photo)
from backend.db import session as _session_module
from backend.db.models import ClipJob, SongDraft

router = APIRouter(prefix="/clip", tags=["clip"])

UPLOAD_DIR = cfg.MEDIA_DIR / "clip" / "upload"
DAILY_LIMIT = int(os.environ.get("CLIP_DAILY_LIMIT", "5"))


def _check_invite(invite: str) -> None:
    """Пускает только по коду доступа, если код задан.

    Переменная читается на каждый запрос, а не на импорте: иначе смена
    кода потребует перезапуска сервиса.

    Args:
        invite: код, присланный формой.

    Raises:
        HTTPException: код задан и не совпал (403).
    """
    expected = os.environ.get("CLIP_INVITE_CODE", "")
    if expected and invite != expected:
        raise HTTPException(status_code=403, detail="нужен код доступа")


def _check_rate(db: Session) -> None:
    """Ограничивает число запусков клипа за сутки по всему сервису.

    Считает по БД, а не по словарю в памяти и не по IP: словарь умирает
    при рестарте, IP подделывается заголовком и склеивается за NAT. Один
    клип стоит ~450 кредитов реальных денег, поэтому счётчик обязан
    переживать перезапуск.

    Глобальный счётчик, а не по пользователю: пока фича закрыта
    инвайт-кодом, задача лимита — не справедливость, а потолок трат.

    Args:
        db: сессия БД.

    Raises:
        HTTPException: суточный лимит исчерпан (429).
    """
    since = datetime.now(timezone.utc) - timedelta(days=1)
    started = db.execute(
        select(func.count()).select_from(ClipJob)
        .where(ClipJob.started_at >= since)).scalar_one()
    if started >= DAILY_LIMIT:
        raise HTTPException(status_code=429,
                            detail="лимит генераций на сегодня исчерпан")


def get_db() -> Session:
    """FastAPI-зависимость: открывает сессию на запрос, закрывает по выходу."""
    db = _session_module.SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _uuid_or_404(value: str, what: str) -> uuid.UUID:
    """Разбирает UUID из пути, отдавая 404 вместо 422 на мусоре."""
    try:
        return uuid.UUID(value)
    except ValueError:
        raise HTTPException(status_code=404, detail=what)


@router.post("/{draft_id}/start")
async def start_clip(draft_id: str, bg: BackgroundTasks,
                     photo: UploadFile = File(...),
                     contact: str = Form(...),
                     contact_kind: str = Form(...),
                     consent: str = Form(...),
                     invite: str = Form(""),
                     db: Session = Depends(get_db)) -> dict:
    """Принимает фото героя и запускает фоновую сборку клипа.

    Args:
        draft_id: UUID черновика песни.
        bg: фоновые задачи FastAPI.
        photo: фото героя (проверяется по содержимому).
        contact: куда доставить ссылку.
        contact_kind: telegram или email.
        consent: "true" — пользователь подтвердил права на фото.
        invite: код доступа (если задан CLIP_INVITE_CODE).
        db: сессия БД.

    Returns:
        {"job_id": str}.

    Raises:
        HTTPException: 403 — неверный код; 429 — суточный лимит; 404 —
            черновик не найден; 400 — нет согласия или фото не прошло
            проверку.
    """
    # Порядок намеренный: сперва то, что защищает баланс, — отказ не должен
    # зависеть от валидности остальной формы.
    _check_invite(invite)
    _check_rate(db)
    did = _uuid_or_404(draft_id, "Черновик не найден")
    if db.get(SongDraft, did) is None:
        raise HTTPException(status_code=404, detail="Черновик не найден")
    if consent.strip().lower() != "true":
        raise HTTPException(
            status_code=400,
            detail="Нужно согласие: подтвердите, что имеете право "
                   "использовать это фото")

    data = await photo.read()
    try:
        fmt, _, _ = validate_photo(data)
    except PhotoRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # Идемпотентность: живой или успешный job — не платим за генерацию дважды.
    existing = db.execute(
        select(ClipJob).where(ClipJob.draft_id == did)
        .where(ClipJob.status.in_(("running", "done")))
        .order_by(ClipJob.started_at.desc())).scalars().first()
    if existing is not None:
        return {"job_id": str(existing.id)}

    # Имя файла своё: пользовательское в путь не попадает (обход каталога).
    # Расширение — из формата, распознанного ПО СОДЕРЖИМОМУ, а не из имени,
    # присланного браузером. Без расширения файловый хост KIE отвечает
    # 500 "File type not supported": тип он определяет по имени (инцидент
    # 2026-07-21, клип падал на первой же загрузке фото).
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    photo_path = UPLOAD_DIR / (uuid.uuid4().hex + EXT_BY_FORMAT[fmt])
    photo_path.write_bytes(data)

    job_id = create_clip_job(draft_id, contact=contact,
                             contact_kind=contact_kind,
                             photo_path=str(photo_path))
    bg.add_task(run_clip_job, job_id, draft_id)
    return {"job_id": job_id}


@router.get("/{job_id}")
async def get_clip_status(job_id: str, db: Session = Depends(get_db)) -> dict:
    """Отдаёт статус сборки и подписанную ссылку на готовый клип.

    Args:
        job_id: UUID задачи.
        db: сессия БД.

    Returns:
        Статус, стадию, прогресс по сценам; при готовности — ссылку.

    Raises:
        HTTPException: 404, если задача не найдена.
    """
    jid = _uuid_or_404(job_id, "Задача не найдена")
    job = db.get(ClipJob, jid)
    if job is None:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    out = {"status": job.status, "stage": job.stage,
           "scenes_done": job.scenes_done, "scenes_total": job.scenes_total,
           "error": job.error_msg}
    if job.status == "done":
        out["url"] = clip_signing.sign_clip_url(str(job.id))
    return out


@router.get("/{job_id}/events")
async def clip_events(job_id: str, db: Session = Depends(get_db)):
    """SSE-прогресс сборки клипа до терминального статуса.

    Args:
        job_id: UUID задачи.
        db: сессия БД.

    Returns:
        StreamingResponse (text/event-stream).

    Raises:
        HTTPException: 404, если job_id невалиден.
    """
    jid = _uuid_or_404(job_id, "Задача не найдена")

    async def gen():
        for _ in range(3600):   # клип дольше песни: потолок ожидания выше
            # Сбросить снапшот — статус пишет ДРУГАЯ сессия (run_clip_job).
            db.expire_all()
            job = db.get(ClipJob, jid)
            if job is None:
                yield f"data: {json.dumps({'stage': 'queued', 'status': 'running'})}\n\n"
            else:
                payload = json.dumps({
                    "stage": job.stage, "status": job.status,
                    "scenes_done": job.scenes_done,
                    "scenes_total": job.scenes_total})
                yield f"data: {payload}\n\n"
                if job.status in ("done", "failed"):
                    return
            await asyncio.sleep(1)

    return StreamingResponse(gen(), media_type="text/event-stream")


@router.get("/{job_id}/file")
async def get_clip_file(job_id: str, exp: int = 0, sig: str = "",
                        db: Session = Depends(get_db)) -> FileResponse:
    """Отдаёт готовый клип по подписанной ссылке.

    Args:
        job_id: UUID задачи.
        exp: метка истечения из подписи.
        sig: подпись.
        db: сессия БД.

    Returns:
        Файл клипа.

    Raises:
        HTTPException: 403 — подпись неверна или просрочена; 404 — задачи
            нет, клип не готов или файл отсутствует на диске.
    """
    jid = _uuid_or_404(job_id, "Клип не найден")
    # RuntimeError (секрет не задан) НЕ глушится: это поломка конфигурации,
    # а не отказ в доступе — пусть станет 500 и будет видна.
    if not clip_signing.verify_clip_sig(str(jid), exp, sig):
        raise HTTPException(status_code=403, detail="Ссылка недействительна")

    job = db.get(ClipJob, jid)
    if job is None or job.status != "done" or not job.clip_path:
        raise HTTPException(status_code=404, detail="Клип не найден")
    # Путь берётся из БД, а не собирается из job_id: URL приходит снаружи.
    path = Path(job.clip_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Клип не найден")
    return FileResponse(str(path), media_type="video/mp4",
                        filename="clip.mp4")
