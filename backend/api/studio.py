"""API дашборда песни Studio (тонкий слой над song_agent/song_job/stt)."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from typing import Annotated, Literal

import httpx

from fastapi import (APIRouter, BackgroundTasks, Cookie, Depends, File,
                     HTTPException, UploadFile)
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from loguru import logger
from PIL import Image
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.song_agent import (
    fallback_title, song_lyrics_node)
from backend.agents.content.factory.photo_portrait import describe_person
from backend.agents.content.factory.song_job import create_song_job, run_song_job
from backend.agents.content.factory.song_watermark import ensure_watermarked
from backend.agents.content.factory import song_cover
from backend.agents.content.factory.stt_client import transcribe
from backend.core import access, clip_signing, quotas, usage
from backend.core.image_validation import (EXT_BY_FORMAT, PhotoRejected,
                                           validate_photo)
from backend.core.llm_router import LLMChainExhaustedError, router as default_router
from backend.db import session as _session_module
from backend.db.models import SongDraft, SongJob, Subscriber
from backend.services.kie_client import KieClient

router = APIRouter(prefix="/studio", tags=["studio"])

# Фото людей с этапа песни. Отдельно от media/clip/upload: там лежат копии
# конкретного прогона, а здесь — снимок, который человек загрузил в карточке
# героя ещё до того, как черновик песни вообще создан. Уборка своя, по
# возрасту (`sanate_song_photos`).
SONG_PHOTO_DIR = cfg.MEDIA_DIR / "song_photo"
# Обложки релизов. Рядом с треками под /media-mount: обложка не содержит ПДн
# (лиц на ней нет по решению задания), и отдаётся она так же, как трек.
COVER_DIR = cfg.MEDIA_DIR / "song_cover"
# Сколько заявка на обложку считается живой. С запасом над ожиданием KIE
# (cfg.REF_MAX_WAIT, 3 мин) и скачиванием: раньше этого срока вторая
# обложка не покупается, позже — заявка считается брошенной (рестарт).
COVER_CLAIM_TTL = timedelta(minutes=15)


def get_db() -> Session:
    """FastAPI-зависимость: открывает сессию на запрос, закрывает по выходу."""
    db = _session_module.SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _кто_платит(db: Session, session_cookie: str, invite: str) -> Subscriber | None:
    """Пускает вошедшего по ссылке из письма либо по общему коду.

    Два пути намеренно (тем же путём с 02.10.2026 пускает и запуск клипа
    в `backend/api/clip.py`): сессия несёт личную квоту оплатившего, а общий
    `CLIP_INVITE_CODE` остаётся для своих и демо, у них квоты нет и их
    держит глобальный суточный потолок.

    До этой правки генерация песни не проверяла НИЧЕГО: единственной
    защитой был общий пароль nginx, то есть любой, кто его знал, жёг
    кредиты без счёта.

    Args:
        db: сессия БД.
        session_cookie: cookie `studio_session`.
        invite: общий код, если его прислали параметром.

    Returns:
        Подписчик, если вошли по оплаченной сессии; None — если по общему
        коду (у такого входа квоты нет).

    Raises:
        HTTPException: не подошёл ни один путь (401).
    """
    user = access.user_by_session(db, session_cookie)
    if user is not None and user.subscriber_id is not None:
        sub = db.get(Subscriber, user.subscriber_id)
        if sub is not None and sub.is_active:
            return sub

    expected = os.environ.get("CLIP_INVITE_CODE", "")
    if expected and invite == expected:
        return None
    raise HTTPException(status_code=401,
                        detail="Войдите по ссылке из письма")


def требуется_вход(invite: str = "",
                   studio_session: str = Cookie(default=""),
                   db: Session = Depends(get_db)) -> Subscriber | None:
    """Зависимость FastAPI: пускает вошедшего либо владельца общего кода.

    Только «кто ты», без срока пакета — для ручек, которые ОТДАЮТ уже
    купленное (песни, клипы, статус). Непродливший пакет ведущего
    заплатил за сделанное раньше и вправе его видеть. Всё, что тратит,
    идёт через `требуется_доступ`.

    Именно ЗАВИСИМОСТЬ, а не вызов внутри функции: FastAPI разбирает тело
    запроса до входа в обработчик, и проверка внутри тела срабатывала
    позже валидации. Посторонний получал 422 с текстом ошибки вместо 401
    и видел устройство запроса (прод 24.09.2026).

    Args:
        invite: общий код из строки запроса.
        studio_session: cookie сессии.
        db: сессия БД.

    Returns:
        Подписчик, если вошли по оплаченной сессии; None — по общему коду.

    Raises:
        HTTPException: не подошёл ни один путь (401).
    """
    return _кто_платит(db, studio_session, invite)


def _проверить_срок(sub: Subscriber | None) -> None:
    """Не пускает тратить по истёкшему пакету.

    Единственное место правила срока. Его получают все платные ручки через
    зависимость `требуется_доступ` (текст песни, голос, фото, портрет,
    обложка, запуск клипа, конкурсы через `требуется_ведущий`) и
    `generate_track` напрямую — после идемпотентности, как и квоту. До
    02.10.2026 срок не проверялся нигде, кроме конкурсов: непродлённый
    пакет ведущего бесконечно получал 8 песен и 8 клипов в месяц.

    Срок заполнен только у пакета ведущего (`access.grant_access`, 31 день)
    и у кодов, выданных `scripts/subscribers.py add --months`; разовые
    покупки (song/bundle/clip) не истекают — `expires_at` у них пуст.

    403, а не 401: человек опознан, его сессия жива, повторный вход по
    ссылке ничего не изменит — не хватает оплаты, а не входа. Фронт на
    401 зовёт «войдите по ссылке из письма», и это был бы ложный совет.

    Args:
        sub: подписчик или None (общий код).

    Raises:
        HTTPException: пакет истёк (403).
    """
    if sub is None or sub.expires_at is None:
        return
    expires = sub.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)  # SQLite отдаёт naive
    if expires <= datetime.now(timezone.utc):
        logger.info("доступ: пакет {} истёк {}", sub.name or sub.id, expires)
        raise HTTPException(
            status_code=403,
            detail="Срок пакета истёк — продлите его, чтобы создавать "
                   "новые песни и клипы. Готовые остаются в «Моих песнях»")


def требуется_доступ(
        sub: Subscriber | None = Depends(требуется_вход)) -> Subscriber | None:
    """Зависимость FastAPI для всего, что ТРАТИТ: вход плюс срок пакета.

    Args:
        sub: подписчик из `требуется_вход` или None (общий код).

    Returns:
        Тот же подписчик или None.

    Raises:
        HTTPException: пакет истёк (403).
    """
    _проверить_срок(sub)
    return sub


def свой_черновик(db: Session, draft_id: str,
                  sub: Subscriber | None) -> SongDraft:
    """Отдаёт черновик песни, если он виден этому входу; иначе 404.

    Вход по общему коду (`sub is None`) видит всё — свои и демо. Подписчик
    видит свой черновик и ещё ничей: после экрана текста владелец не
    записан (квота песен считается по черновикам с владельцем, и запись
    на шаге текста съела бы песню без трека) — его закрепляет генерация.
    Чужой — 404, а не 403: существование не подтверждаем.

    Args:
        db: сессия БД.
        draft_id: UUID черновика строкой.
        sub: подписчик или None.

    Returns:
        Черновик.

    Raises:
        HTTPException: черновика нет, id битый или он чужой (404).
    """
    try:
        did = uuid.UUID(draft_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Черновик не найден")
    draft = db.get(SongDraft, did)
    if draft is None or (sub is not None and draft.subscriber_id is not None
                         and draft.subscriber_id != sub.id):
        raise HTTPException(status_code=404, detail="Черновик не найден")
    return draft


def _проверить_квоту_песен(db: Session, sub: Subscriber | None) -> None:
    """Не пускает подписчика за пределы оплаченной квоты песен.

    Вход по общему коду (`sub is None`) квоты не имеет.

    Args:
        db: сессия БД.
        sub: подписчик или None.

    Raises:
        HTTPException: квота песен на период исчерпана (429).
    """
    if sub is None:
        return
    # Блокировка до подсчёта: иначе два параллельных запуска при остатке 1
    # проходят оба. Держится до коммита, записывающего расход.
    sub = quotas.lock_subscriber(db, sub)
    used = quotas.songs_used(db, sub)
    if used >= sub.songs_limit:
        logger.info("квоты: {} исчерпал песни {}/{}",
                    sub.name or sub.id, used, sub.songs_limit)
        if quotas.is_one_off(sub):
            detail = (f"Купленные песни закончились ({used} из "
                      f"{sub.songs_limit}). Купите ещё одну — она добавится "
                      f"к вашему доступу")
        else:
            detail = (f"Песни на этот период закончились ({used} из "
                      f"{sub.songs_limit}). Напишите нам, чтобы докупить")
        raise HTTPException(status_code=429, detail=detail)


def потолок_llm(db: Session, kind: str, sub: Subscriber | None) -> None:
    """Не пускает за суточный потолок вызовов LLM-ручки.

    Подписчик считается сам по себе (`usage.DAILY_LIMITS[kind]`), вход по
    общему коду — одним счётом на все ручки (`usage.SHARED_DAILY_LIMIT`):
    код мог утечь, и личного счёта у него нет.

    Args:
        db: сессия БД.
        kind: ключ ручки из `usage.DAILY_LIMITS`.
        sub: подписчик или None (общий код).

    Raises:
        HTTPException: потолок на сегодня исчерпан (429).
    """
    if sub is None:
        ok = usage.try_spend(db, kind, limit=usage.SHARED_DAILY_LIMIT,
                             any_kind=True)
    else:
        limits = (usage.FREE_DAILY_LIMITS if access.is_free(sub)
                  else usage.DAILY_LIMITS)
        ok = usage.try_spend(db, kind, limit=limits[kind], subscriber=sub)
    if not ok:
        raise HTTPException(
            status_code=429,
            detail="На сегодня запросов достаточно — продолжим завтра")


class PhotoCard(BaseModel):
    """Общее у карточек героя и гостя: фото и его судьба в клипе.

    `card_id` заводит фронт (`crypto.randomUUID()`) при создании карточки и
    больше не меняет: он и связывает снимок с человеком, когда карточку
    из середины списка удаляют, а порядковые номера съезжают.
    """

    card_id: str = Field(default="", max_length=64)
    photo_path: str | None = None
    photo_sig: str | None = None
    in_clip: bool = False
    # Пол участника — для раскадровки клипа: без него «он» и «она» из
    # песни не на кого положить, и действия раздаются наугад (прод-ревью
    # 2026-09-14 — кофе Максима достался Ане). Обычные имена разбирает
    # справочник (`name_gender`), поле нужно двуполым: Валя, Женя, Саша.
    # Опционально намеренно: пустое = как раньше, старые черновики целы.
    gender: Literal["m", "f"] | None = None


class Hero(PhotoCard):
    name: str
    surname: str = ""
    bio: str = ""
    traits: str = ""     # характер, качества
    habits: str = ""     # привычки, любимые дела
    phrase: str = ""     # коронная фраза


class Guest(PhotoCard):
    name: str
    role: str = ""       # кем приходится герою
    wish: str = ""       # пожелание герою (из голоса или руками)
    audio_path: str | None = None
    transcript: str | None = None


class SoundIn(BaseModel):
    """Ручки «Звучание». По умолчанию — «как обычно», тегов не добавляет."""

    tempo: Literal["slow", "normal", "fast"] = "normal"
    bass: Literal["soft", "normal", "strong"] = "normal"
    energy: Literal["soft", "normal", "strong"] = "normal"
    festive: Literal["none", "some", "full"] = "none"
    instruments: list[Literal["guitar", "piano", "strings", "accordion",
                              "sax", "brass"]] = Field(default=[], max_length=6)


class LyricsIn(BaseModel):
    event: str = Field(min_length=1, max_length=64)
    # Потолок героев: карточка героя теперь несёт фото, а форма без
    # ограничения принимала список любой длины — лишний способ раздуть
    # запрос и промпт песни.
    heroes: list[Hero] = Field(default=[], max_length=8)
    guests: list[Guest] = []
    theme: str = Field(default="", max_length=500)
    theme_audio_path: str | None = None
    genre: str = Field(min_length=1, max_length=32)
    mood: str = Field(default="", max_length=500)
    about: str = Field(default="", max_length=500)
    special: str = Field(default="", max_length=500)
    # Короткие факты списком — каждый обязан прозвучать в песне.
    facts: list[Annotated[str, Field(max_length=120)]] = Field(default=[], max_length=7)
    vocal_gender: Literal["m", "f", "mixed"] | None = None
    vocal_timbre: Literal["normal", "deep", "raspy", "smooth"] | None = None
    own_lyrics: bool = False                       # свой текст без обращения к LLM
    lyrics: str = Field(default="", max_length=5000)  # текст при own_lyrics
    # Необязательно: фронт без панели «Звучание» и старые клиенты шлют без него.
    sound: SoundIn | None = None

    @model_validator(mode="after")
    def _heroes_or_feeling(self) -> "LyricsIn":
        has_hero = any(h.name.strip() for h in self.heroes)
        has_feeling = bool(self.mood.strip() or self.about.strip())
        if not has_hero and not has_feeling:
            raise ValueError("нужен герой с именем или заполненное поле о чём песня")
        return self


class LyricsOut(BaseModel):
    draft_id: str
    lyrics: str
    title: str


@router.post("/song/lyrics", response_model=LyricsOut)
async def create_lyrics(body: LyricsIn,
                        sub: Subscriber | None = Depends(требуется_доступ),
                        db: Session = Depends(get_db)) -> LyricsOut:
    """Создаёт черновик песни и генерит чистый текст (теги ставит song_tagger_node).

    Args:
        body: событие, герои, гости, тема, жанр.
        db: сессия БД (FastAPI-зависимость).

    Returns:
        Идентификатор черновика и сгенерированный текст.

    Raises:
        HTTPException: 503, если LLM-цепочка исчерпана.
    """
    if body.own_lyrics:
        # Человек вставил свой текст — LLM не зовём, название по первой строке.
        lyrics = body.lyrics
        title = fallback_title(lyrics) or None
    else:
        потолок_llm(db, "lyrics", sub)
        payload = body.model_dump()
        try:
            out = await song_lyrics_node(payload, router=default_router)
        except LLMChainExhaustedError as e:
            logger.warning("studio lyrics LLM down: {}", e)
            raise HTTPException(status_code=503,
                                detail="LLM недоступен, попробуйте позже")
        lyrics = out["lyrics"]
        title = out.get("title") or None
    draft = SongDraft(
        event=body.event, genre=body.genre, theme=body.theme,
        theme_audio_path=body.theme_audio_path,
        heroes=[h.model_dump() for h in body.heroes],
        guests=[g.model_dump() for g in body.guests],
        lyrics=lyrics, title=title,
        mood=body.mood or None, about=body.about or None,
        special=body.special or None,
        vocal_gender=body.vocal_gender, vocal_timbre=body.vocal_timbre,
        sound=body.sound.model_dump() if body.sound else None)
    db.add(draft)
    db.commit()
    return LyricsOut(draft_id=str(draft.id), lyrics=lyrics, title=title or "")


class GenerateIn(BaseModel):
    lyrics: str | None = None  # правленый вручную текст (опц.)


@router.post("/song/{draft_id}/generate")
async def generate_track(draft_id: str, body: GenerateIn,
                         bg: BackgroundTasks,
                         sub: Subscriber | None = Depends(требуется_вход),
                         db: Session = Depends(get_db)) -> dict:
    """Запускает фоновую Suno-генерацию трека, возвращает job_id.

    Args:
        draft_id: UUID черновика песни.
        body: опциональный правленый текст песни.
        bg: фоновые задачи FastAPI.
        sub: подписчик из проверки доступа (None — вход по общему коду).
        db: сессия БД (FastAPI-зависимость).

    Returns:
        {"job_id": str}.

    Raises:
        HTTPException: 404 — черновик не найден или чужой; 401 — не
            вошёл; 403 — пакет истёк; 429 — квота песен исчерпана.
    """
    # Чужой черновик — 404: иначе трек списывался бы с ЧУЖОЙ квоты
    # (songs_used считает по владельцу черновика), а текст перезаписывался.
    draft = свой_черновик(db, draft_id, sub)
    did = draft.id
    if body.lyrics is not None:
        draft.lyrics = body.lyrics
        if not draft.title:
            draft.title = fallback_title(body.lyrics) or draft.event
        db.commit()
    # Идемпотентность: живой/успешный job для draft — не платим за Suno второй раз.
    existing = _live_song_job(db, did)
    if existing is not None:
        return {"job_id": str(existing.id)}

    # Срок и квота — ПОСЛЕ идемпотентности: повторное нажатие кнопки
    # отдаёт прежний job и не должно съедать оплаченную песню, а ссылка
    # /app/song/<id> на готовую песню тоже идёт через эту ручку — истёкший
    # пакет не должен закрывать уже сделанное.
    _проверить_срок(sub)
    # Квота берёт блокировку подписчика; коммит ниже — запись расхода —
    # её отпускает. Между ними коммитов быть не должно.
    _проверить_квоту_песен(db, sub)
    # Песня записывается на подписчика — иначе расход не с кого считать:
    # quotas.songs_used ищет черновики именно по subscriber_id.
    if sub is not None and draft.subscriber_id is None:
        draft.subscriber_id = sub.id
    db.commit()

    # Гонку одного черновика закрывает БД: уникальный индекс на живую
    # задачу (`uq_song_jobs_live_draft`), как у клипа.
    try:
        job_id = create_song_job(draft_id)
    except IntegrityError:
        existing = _live_song_job(db, did)
        if existing is None:
            raise
        logger.warning("песня: гонка запуска черновика {} — отдаём задачу {}",
                       did, existing.id)
        return {"job_id": str(existing.id)}
    bg.add_task(run_song_job, job_id, draft_id)
    return {"job_id": job_id}


def _live_song_job(db: Session, did: uuid.UUID) -> SongJob | None:
    """Отдаёт живую или успешную задачу песни черновика, если она есть.

    Args:
        db: сессия БД.
        did: идентификатор черновика.

    Returns:
        Последнюю задачу в статусе running/done или None.
    """
    return db.execute(
        select(SongJob).where(SongJob.draft_id == did)
        .where(SongJob.status.in_(("running", "done")))
        .order_by(SongJob.started_at.desc())).scalars().first()


@router.get("/song/{draft_id}/audio")
async def get_audio(draft_id: str, variant: int = 1, download: int = 0,
                    sub: Subscriber | None = Depends(требуется_вход),
                    db: Session = Depends(get_db)) -> FileResponse:
    """Отдаёт песню: бесплатному — копию с меткой, оплатившему — чистую.

    Единственная дверь к звуку песни (06.10.2026): папка с чистыми
    файлами закрыта в /media, иначе бесплатную песню забирали бы без
    метки по прямой ссылке. Права проверяются на КАЖДОМ запросе, поэтому
    после оплаты та же ссылка сама начинает отдавать чистую версию.

    Args:
        draft_id: UUID черновика песни.
        variant: 1 или 2 — у Suno два варианта трека.
        download: 1 — отдать файлом на скачивание.
        sub: подписчик или None (общий код).
        db: сессия БД.

    Returns:
        mp3.

    Raises:
        HTTPException: 404 — трека нет; 402 — скачивание без оплаты;
            503 — метку наложить не удалось (чистый файл не отдаём).
    """
    d = свой_черновик(db, draft_id, sub)
    path = d.track_path_2 if variant == 2 else d.track_path
    if not path or not Path(path).exists():
        raise HTTPException(status_code=404, detail="Трека нет")
    if access.is_free(sub):
        if download:
            raise HTTPException(status_code=402, detail=(
                "Скачать песню без голосовой метки можно после оплаты"))
        try:
            path = await run_in_threadpool(ensure_watermarked, path)
        except RuntimeError:
            raise HTTPException(status_code=503, detail=(
                "Песня готовится к прослушиванию — обновите страницу "
                "через минуту"))
    name = f"{(d.title or 'Песня').strip()}.mp3" if download else None
    return FileResponse(path, media_type="audio/mpeg", filename=name)


@router.get("/song/{draft_id}")
async def get_draft(draft_id: str,
                    sub: Subscriber | None = Depends(требуется_вход),
                    db: Session = Depends(get_db)) -> dict:
    """Возвращает черновик песни (для дашборда клипа).

    Args:
        draft_id: UUID черновика песни.
        db: сессия БД (FastAPI-зависимость).

    Returns:
        Словарь с полями черновика.

    Raises:
        HTTPException: 404, если черновик не найден, чужой или draft_id
            невалиден (герои и гости в нём — ПДн).
    """
    d = свой_черновик(db, draft_id, sub)
    return {"draft_id": str(d.id), "event": d.event, "genre": d.genre,
            "theme": d.theme, "theme_audio_path": d.theme_audio_path,
            "heroes": d.heroes, "guests": d.guests, "title": d.title,
            "lyrics": d.lyrics, "track_path": d.track_path,
            "track_path_2": d.track_path_2, "status": d.status}


class SongCard(BaseModel):
    draft_id: str
    title: str | None
    event: str
    genre: str
    created_at: datetime
    track_path: str | None
    track_path_2: str | None
    status: str


@router.get("/songs", response_model=list[SongCard])
async def list_songs(ids: str = "",
                     sub: Subscriber | None = Depends(требуется_вход),
                     db: Session = Depends(get_db)) -> list[SongCard]:
    """История песен по списку ID (whitelist полей, без ПДн гостей).

    Args:
        ids: CSV UUID (макс. 50). Битые/несуществующие ID молча отбрасываются.
        db: сессия БД.

    Returns:
        Список карточек песен (без heroes/guests/lyrics — security-boundary).

    Raises:
        HTTPException: 400 если > 50 ID.
    """
    raw = [x for x in ids.split(",") if x.strip()]
    if len(raw) > 50:
        raise HTTPException(status_code=400, detail="слишком много ID (макс. 50)")
    valid: list[uuid.UUID] = []
    for x in raw:
        try:
            valid.append(uuid.UUID(x.strip()))
        except ValueError:
            continue
    if not valid:
        return []
    q = select(SongDraft).where(SongDraft.id.in_(valid))
    if sub is not None:
        # Чужие черновики молча отбрасываются, как битые ID; ничьи (после
        # экрана текста) — видны, см. `свой_черновик`.
        q = q.where((SongDraft.subscriber_id == sub.id)
                    | SongDraft.subscriber_id.is_(None))
    rows = db.execute(q.order_by(SongDraft.created_at.desc())).scalars().all()
    return [SongCard(
        draft_id=str(d.id), title=d.title, event=d.event, genre=d.genre,
        created_at=d.created_at, track_path=d.track_path,
        track_path_2=d.track_path_2, status=d.status) for d in rows]


@router.get("/song/{draft_id}/events")
async def song_events(draft_id: str,
                      sub: Subscriber | None = Depends(требуется_вход),
                      db: Session = Depends(get_db)):
    """SSE-прогресс генерации песни по стадиям до терминального статуса.

    Args:
        draft_id: UUID черновика песни.
        db: сессия БД (FastAPI-зависимость).

    Returns:
        StreamingResponse (text/event-stream) с {stage, status} по job'у.

    Raises:
        HTTPException: 404, если черновика нет, он чужой или draft_id
            невалиден — сразу, а не потоком «queued» на 10 минут.
    """
    did = свой_черновик(db, draft_id, sub).id

    async def gen():
        for _ in range(600):   # ~максимум ожидания, шаг 1с
            db.expire_all()  # сбросить снапшот — увидеть статус, записанный ДРУГОЙ сессией (run_song_job)
            job = db.execute(
                select(SongJob).where(SongJob.draft_id == did)
                .order_by(SongJob.started_at.desc())).scalars().first()
            if job is None:
                yield f"data: {json.dumps({'stage': 'queued', 'status': 'running'})}\n\n"
            else:
                payload = json.dumps({"stage": job.stage, "status": job.status})
                yield f"data: {payload}\n\n"
                if job.status in ("done", "failed"):
                    return
            await asyncio.sleep(1)

    return StreamingResponse(gen(), media_type="text/event-stream")


# Потолок размера голосовой записи. Пожелание гостя — минута-две; webm
# Opus это ~1 МБ в минуту, 10 МБ — с большим запасом.
STT_MAX_BYTES = int(os.environ.get("STUDIO_STT_MAX_BYTES", str(10 * 1024 * 1024)))


class SttOut(BaseModel):
    audio_path: str
    transcript: str | None


def _to_mp3(src: Path) -> Path:
    """Конвертирует аудио-файл в mp3 через ffmpeg.

    Args:
        src: путь к исходному аудио (webm/ogg/любой).

    Returns:
        Путь к сгенерированному mp3 (рядом с src).

    Raises:
        RuntimeError: ffmpeg вернул ошибку или превысил таймаут.
    """
    dst = src.with_suffix(".mp3")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(src), "-codec:a", "libmp3lame",
             "-q:a", "4", str(dst)],
            check=True, capture_output=True, timeout=30,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"ffmpeg конвертация не удалась: {e}") from e
    return dst


@router.post("/stt", response_model=SttOut)
async def stt(file: UploadFile = File(...),
              sub: Subscriber | None = Depends(требуется_доступ),
              db: Session = Depends(get_db)) -> SttOut:
    """Сохраняет голос, конвертирует в mp3, распознаёт речь.

    При сбое конвертации/STT transcript=None, audio_path="" (graceful).

    Args:
        file: загруженный аудио-файл (multipart, обычно webm от MediaRecorder).

    Returns:
        Путь к mp3 и распознанный текст (либо None).
    """
    data = await file.read(STT_MAX_BYTES + 1)
    if len(data) > STT_MAX_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Запись слишком длинная — уложитесь в пару минут")
    потолок_llm(db, "stt", sub)
    media_dir = cfg.MEDIA_DIR / "song_voice"
    media_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(file.filename or "voice.webm").suffix or ".webm"
    src = media_dir / f"{uuid.uuid4()}{suffix}"
    src.write_bytes(data)
    # ffmpeg и whisper синхронные и долгие: в async-ручке они держали event
    # loop воркера, и все его запросы стояли, пока идёт распознавание.
    try:
        mp3 = await run_in_threadpool(lambda: _to_mp3(src))
    except RuntimeError as e:
        logger.warning("stt конвертация упала: {}", e)
        return SttOut(audio_path="", transcript=None)
    text = await run_in_threadpool(lambda: transcribe(str(mp3)))
    return SttOut(audio_path=str(mp3), transcript=text)


class PhotoOut(BaseModel):
    """Сохранённое фото человека: путь, подпись владения и габариты."""

    photo_path: str
    photo_sig: str
    width: int
    height: int


@router.post("/photo", response_model=PhotoOut)
async def upload_photo(file: UploadFile = File(...),
                       sub: Subscriber | None = Depends(требуется_доступ),
                       db: Session = Depends(get_db)) -> PhotoOut:
    """Принимает фото человека в карточке героя или гостя.

    Черновика песни в этот момент ещё нет (draft_id появляется на экране
    текста), поэтому привязать файл к владельцу нечем. Вместо привязки —
    подпись пути: клип примет снимок обратно, только если форма принесёт
    её вместе с путём (`clip_signing.verify_song_photo_sig`).

    Формат распознаётся по СОДЕРЖИМОМУ: имя от клиента в путь не попадает
    (обход каталога), а расширение берётся из распознанного формата —
    файловый хост KIE определяет тип по имени (инцидент 2026-07-21).

    Args:
        file: загруженный файл (multipart).

    Returns:
        Путь к сохранённому файлу, подпись пути и габариты кадра.

    Raises:
        HTTPException: 400 — фото не прошло проверку (размер, формат,
            габариты); текст показывается пользователю.
    """
    data = await file.read()
    try:
        # Байты берём из валидатора: у MPO с айфона он отдаёт
        # пересохранённый первый кадр, а не исходный HDR-контейнер.
        fmt, w, h, data = validate_photo(data, name=file.filename or "",
                                         with_data=True)
    except PhotoRejected as exc:
        logger.warning("фото песни отвергнуто — {}", exc)
        raise HTTPException(status_code=400, detail=str(exc))

    SONG_PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    path = SONG_PHOTO_DIR / (uuid.uuid4().hex + EXT_BY_FORMAT[fmt])
    path.write_bytes(data)
    return PhotoOut(photo_path=str(path),
                    photo_sig=clip_signing.sign_song_photo(str(path)),
                    width=w, height=h)


class PortraitIn(BaseModel):
    """Запрос портрета: подписанный путь к фото и настроение песни."""

    photo_path: str
    photo_sig: str
    mood: str = Field(default="", max_length=500)


class PortraitOut(BaseModel):
    """Фраза о характере; пустая строка — портрет не получился."""

    bio: str


@router.post("/photo/portrait", response_model=PortraitOut)
async def photo_portrait(body: PortraitIn,
                         sub: Subscriber | None = Depends(требуется_доступ),
                         db: Session = Depends(get_db)) -> PortraitOut:
    """Описывает впечатление о характере человека по его фото.

    Тот же щит, что у клипа: путь принимается только с верной подписью и
    только из папки фото песни — иначе перебор путей описывал бы чужие
    лица. Сбой vision-цепочки не ошибка запроса: приходит пустая строка,
    и мастер песни продолжается без портрета.

    Args:
        body: путь к фото, его подпись и настроение песни.

    Returns:
        Фразу для поля «биография» карточки героя (может быть пустой).

    Raises:
        HTTPException: 400 — фото не наше или его больше нет.
    """
    path = Path(body.photo_path)
    root = Path(SONG_PHOTO_DIR).resolve()
    resolved = path.resolve()
    if (not clip_signing.verify_song_photo_sig(body.photo_path, body.photo_sig)
            or resolved.parent != root or not resolved.is_file()):
        logger.warning("портрет: фото {} не наше или пропало", body.photo_path)
        raise HTTPException(
            status_code=400,
            detail="Это фото сюда не подходит — загрузите его заново")
    потолок_llm(db, "portrait", sub)
    return PortraitOut(bio=await describe_person(str(resolved),
                                                 router=default_router,
                                                 mood=body.mood))


class CoverIn(BaseModel):
    """Заказ обложки: нужен ли текст и какой именно.

    Текст необязателен и по умолчанию выключен: правила площадок его не
    требуют, а чистая картинка проходит всегда. Если человек его заказал —
    буквы рисует Pillow, а не модель (кириллица у генеративных моделей
    выходит кривой, и релиз отклонят).
    """

    # Правила допускают на обложке ТОЛЬКО название релиза и имя артиста,
    # слово в слово. Длину режем по полю названия в БД.
    title: str = Field(default="", max_length=80)
    artist: str = Field(default="", max_length=80)


class CoverOut(BaseModel):
    """Готовая обложка: путь, фактический размер и цена прогона."""

    cover_path: str
    width: int
    height: int
    cost_credits: int


@router.post("/song/{draft_id}/cover", response_model=CoverOut)
async def make_cover(draft_id: str, body: CoverIn,
                     sub: Subscriber | None = Depends(требуется_доступ),
                     db: Session = Depends(get_db)) -> CoverOut:
    """Рисует обложку релиза для дистрибуции по готовой песне.

    Обложка нужна дистрибьютору (Яндекс.Музыка, ВК, МТС), и без неё
    человек с готовой песней упирается в стену на последнем шаге.

    Генерация платная (`song_cover.COVER_COST_CREDITS`), поэтому результат
    пишется в БД: повторный заказ на той же песне ОТДАЁТ УЖЕ ОПЛАЧЕННУЮ
    обложку, а не покупает вторую. Перерисовать — только явным `force`,
    которого здесь намеренно нет: он заводится тогда, когда человек этого
    попросит, а не «на всякий случай».

    Args:
        draft_id: UUID черновика песни.
        body: нужен ли текст на обложке и какой.
        db: сессия БД (FastAPI-зависимость).

    Returns:
        Путь к JPG, его фактические габариты и списанную цену.

    Raises:
        HTTPException: 404 — черновика нет или он чужой; 409 — песня ещё
            не готова; 502 — модель не ответила.
    """
    draft = свой_черновик(db, draft_id, sub)
    did = draft.id
    # Обложка делается к ГОТОВОЙ песне: заказывать её к черновику без
    # трека незачем, а деньги спишутся настоящие.
    if not draft.track_path:
        raise HTTPException(status_code=409,
                            detail="Песня ещё не готова — обложку делаем к готовой")
    if draft.cover_path and Path(draft.cover_path).is_file():
        with Image.open(draft.cover_path) as img:
            w, h = img.size
        return CoverOut(cover_path=draft.cover_path, width=w, height=h,
                        cost_credits=0)

    api_key = os.environ.get("KIE_API_KEY", "")
    if not api_key:
        logger.error("обложка: KIE_API_KEY не задан")
        raise HTTPException(status_code=503,
                            detail="Обложки временно недоступны — попробуйте позже")

    # Заявка вместо блокировки: генерация идёт минуты, держать транзакцию
    # всё это время нельзя. Кто первым поставил время — тот и платит;
    # второй параллельный заказ получает 409 и KIE не трогает.
    now = datetime.now(timezone.utc)
    claimed = db.execute(
        update(SongDraft)
        .where(SongDraft.id == did,
               or_(SongDraft.cover_claimed_at.is_(None),
                   SongDraft.cover_claimed_at
                   < quotas._db_bound(db, now - COVER_CLAIM_TTL)))
        .values(cover_claimed_at=now)).rowcount
    db.commit()
    if claimed != 1:
        raise HTTPException(status_code=409,
                            detail="Обложка уже рисуется — загляните через минуту")

    prompt = song_cover.build_cover_prompt(
        event=draft.event or "", mood=draft.mood or "",
        genre=draft.genre or "", theme=draft.theme or draft.about or "")
    client = KieClient(base_url=cfg.KIE_BASE_URL,
                       api_key=api_key)
    try:
        url, _ = await client.create_and_wait(
            model=song_cover.COVER_MODEL,
            input={"prompt": prompt, **song_cover.COVER_INPUT_EXTRA},
            max_wait=cfg.REF_MAX_WAIT, poll_interval=cfg.REF_POLL)
        async with httpx.AsyncClient(
                timeout=120, headers={"User-Agent": cfg.DOWNLOAD_UA}) as http:
            resp = await http.get(url)
            resp.raise_for_status()
            raw = resp.content
    except Exception as exc:  # noqa: BLE001 — сторонний сбой не роняет сервис
        logger.warning("обложка: генерация не удалась — {}", exc)
        # Заявку снимаем: иначе повторить заказ можно было бы только
        # через COVER_CLAIM_TTL.
        db.execute(update(SongDraft).where(SongDraft.id == did)
                   .values(cover_claimed_at=None))
        db.commit()
        raise HTTPException(status_code=502,
                            detail="Обложка не нарисовалась — попробуйте ещё раз")

    dest = COVER_DIR / f"{did.hex}.jpg"
    w, h = song_cover.postprocess_cover(raw, str(dest), title=body.title,
                                        artist=body.artist)
    draft.cover_path = str(dest)
    db.commit()
    logger.info("обложка песни {}: {}×{} → {}", did, w, h, dest)
    return CoverOut(cover_path=str(dest), width=w, height=h,
                    cost_credits=song_cover.COVER_COST_CREDITS)
