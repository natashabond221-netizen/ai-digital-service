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
from loguru import logger
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.clip_job import create_clip_job, run_clip_job
from backend.core import clip_signing, quotas
from backend.core.settings import settings
from backend.core.face_crop import crop_to_face
from backend.core.image_validation import (EXT_BY_FORMAT, PhotoRejected,
                                           validate_photo)
from backend.db import session as _session_module
from backend.db.models import ClipJob, ClipPhoto, SongDraft, Subscriber

from backend.api.studio import требуется_вход, требуется_доступ

router = APIRouter(prefix="/clip", tags=["clip"])

UPLOAD_DIR = cfg.MEDIA_DIR / "clip" / "upload"
# Фото людей, загруженные ещё в карточках мастера песни (`/studio/photo`).
# Сюда клип ходит только читать: оригиналы стирает санация по возрасту,
# а конвейер удаляет лишь свои копии внутри папки прогона.
SONG_PHOTO_DIR = cfg.MEDIA_DIR / "song_photo"
DAILY_LIMIT = int(os.environ.get("CLIP_DAILY_LIMIT", "5"))

# Приметы «свободного» повода — песни без героев («Что у тебя на душе»).
# Сверяемся по подписи плитки с фронта (`EventScreen.tsx`), а не по id: до
# клипа доезжает именно подпись, id в черновик не пишется. Держим и эмодзи,
# и слово: подпись правят в UI чаще, чем думают, а совпадения хватает по
# любой из двух примет.
FREEFORM_EVENT_MARKS = ("💜", "на душе")


def _check_quota(db: Session, sub: Subscriber | None) -> None:
    """Не пускает подписчика за пределы оплаченной квоты клипов.

    Отказ обязан случиться ДО первой платной сцены: недособранный клип
    бесполезен целиком, а деньги за него уже списаны (та же логика, что у
    `ensure_budget` в clip_pipeline).

    Вход по общему коду (`sub is None`) квоты не имеет — его ограничивает
    только глобальный суточный потолок.

    Args:
        db: сессия БД.
        sub: подписчик или None.

    Raises:
        HTTPException: личная квота на период исчерпана (429).
    """
    if sub is None:
        return
    # Блокировка до подсчёта: держится до коммита после вставки задачи в
    # start_clip, и второй параллельный запуск считает уже с ней.
    sub = quotas.lock_subscriber(db, sub)
    used = quotas.clips_used(db, sub)
    if used >= sub.clips_limit:
        logger.info("квоты: {} исчерпал клипы {}/{}",
                    sub.name or sub.id, used, sub.clips_limit)
        # Разовая покупка не обновляется — обещать ей «следующий период»
        # значило бы врать (до 02.10.2026 она и правда обновлялась).
        if quotas.is_one_off(sub):
            detail = (f"Купленные клипы закончились ({used} из "
                      f"{sub.clips_limit}). Купите ещё один клип — он "
                      f"добавится к вашему доступу")
        else:
            detail = (f"Клипы на этот месяц закончились ({used} из "
                      f"{sub.clips_limit}). Квота обновится в следующем "
                      f"периоде — или напишите нам, чтобы докупить клип")
        raise HTTPException(status_code=429, detail=detail)


def _check_rate(db: Session) -> None:
    """Ограничивает число запусков клипа за сутки по всему сервису.

    Считает по БД, а не по словарю в памяти и не по IP: словарь умирает
    при рестарте, IP подделывается заголовком и склеивается за NAT. Один
    клип стоит ~450 кредитов реальных денег, поэтому счётчик обязан
    переживать перезапуск.

    Предохранитель поверх личных квот (`_check_quota`), а не замена им:
    личные квоты делят деньги справедливо, а этот потолок ловит то, чего
    они поймать не могут, — ошибку в самих квотах и одновременный приход
    всех подписчиков разом. За ночь такой залп выносит баланс KIE целиком.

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


def _needs_hero(event: str) -> bool:
    """Обязательно ли фото героя для этого повода.

    Клип-поздравление без героя бессмыслен — поздравлять некого. А песня «Что
    у тебя на душе» пишется про настроение, город или природу и героев не
    имеет вовсе: мастер песни для неё пропускает экраны героев и гостей
    (`SongWizardContext.routeFor`), так что фото людей взять просто неоткуда.
    Требовать героя там — значит запретить клип к целому режиму продукта.

    Режим определяется поводом, а не отдельным флагом: повод уже едет в клип
    и уже хранится в черновике, лишнее поле было бы вторым источником правды.

    Args:
        event: повод из черновика песни (подпись плитки экрана «Событие»).

    Returns:
        True — фото героя обязательно (поздравление).
    """
    return not any(mark in event for mark in FREEFORM_EVENT_MARKS)


def _role_of(item: dict) -> tuple[str, int]:
    """Достаёт роль и порядок из одного описания фото.

    Args:
        item: словарь с ключами `role` и `ord` (из формы или из JSON).

    Returns:
        Пара `(роль, порядок)`; порядок не бывает отрицательным.

    Raises:
        HTTPException: 400 — роль вне словаря или порядок не число.
    """
    role = str(item.get("role") or "")
    if role not in ClipPhoto.ROLES:
        raise HTTPException(status_code=400,
                            detail=f"Неизвестная роль фото: {role}")
    try:
        ord_ = int(item.get("ord") or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Порядок фото не число")
    return role, max(ord_, 0)


def _parse_roles(raw: str, count: int) -> list[tuple[str, int]]:
    """Разбирает JSON-описание ролей загруженных файлов.

    Состав участников здесь НЕ проверяется: фото приезжают из двух
    источников — файлами и путями с этапа песни, — а инварианты состава
    (один герой, потолки, отсутствие дублей) обязаны считаться по
    объединённому списку. Их держит `_check_composition`.

    Args:
        raw: JSON-массив вида `[{"role":"hero","ord":0}, ...]`, по индексу
            совпадающий с массивом файлов.
        count: сколько файлов пришло.

    Returns:
        Список `(роль, порядок)` в порядке файлов.

    Raises:
        HTTPException: 400 — JSON не разобран или роль не годится.
    """
    try:
        # Пустое поле — законный случай: все фото приехали путями, файлов в
        # запросе нет вовсе.
        items = json.loads(raw or "[]")
    except ValueError:
        raise HTTPException(status_code=400, detail="Роли фото не разобраны")
    if not isinstance(items, list) or len(items) != count:
        raise HTTPException(
            status_code=400,
            detail="Роли должны быть заданы для каждого фото")

    roles: list[tuple[str, int]] = []
    for item in items:
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail="Роль фото не разобрана")
        roles.append(_role_of(item))
    return roles


def _check_composition(roles: list[tuple[str, int]], *,
                       needs_hero: bool = True) -> None:
    """Проверяет состав участников клипа по ОБЪЕДИНЁННОМУ списку фото.

    Проверяется ДО записи файлов на диск: отказ не должен оставлять после
    себя чужие лица в папке загрузок. Список объединяет оба источника —
    файлы формы и пути с этапа песни: иначе потолок гостей обходился бы
    простым разделением фото между полями.

    Args:
        roles: пары `(роль, порядок)` всех фото запуска.
        needs_hero: обязательно ли фото героя (см. `_needs_hero`).

    Raises:
        HTTPException: 400 — состав не годится для сборки клипа.
    """
    # Пара (роль, порядок) — идентификатор участника: по ней строится имя
    # копии фото и ключ в словаре кадров. Дубликат тихо ломает три вещи
    # сразу: вторая копия затирает первую на диске, оба фото схлопываются
    # в один ключ (гость «теряется» для раскадровки), а уборка идёт по
    # значениям словаря — файл с чужим лицом остаётся на диске при
    # обнулённой строке в БД. Фронт нумерует верно, так что защита здесь.
    if len(set(roles)) != len(roles):
        raise HTTPException(
            status_code=400,
            detail="Каждый участник должен быть указан один раз")

    heroes = sum(1 for r, _ in roles if r == "hero")
    if heroes == 0 and needs_hero:
        raise HTTPException(status_code=400,
                            detail="Нужно фото героя — клип поздравляет его")
    if heroes > 1:
        raise HTTPException(status_code=400,
                            detail="Герой в клипе один: оставьте одно фото героя")
    if sum(1 for r, _ in roles if r == "place") > cfg.CLIP_MAX_PLACES:
        raise HTTPException(
            status_code=400,
            detail=f"Фото мест не больше {cfg.CLIP_MAX_PLACES}")
    if sum(1 for r, _ in roles if r == "guest") > cfg.CLIP_MAX_GUESTS:
        raise HTTPException(
            status_code=400,
            detail=f"Гостей не больше {cfg.CLIP_MAX_GUESTS}")
    if sum(1 for r, _ in roles if r == "together") > 1:
        raise HTTPException(status_code=400,
                            detail="Совместное фото может быть только одно")


def _parse_photo_paths(raw: str) -> list[tuple[str, str, int, str | None]]:
    """Разбирает фото, уже лежащие на сервере с этапа песни.

    Второй раз человек снимок не грузит: карточка героя отправила его в
    `/studio/photo` и держит путь с подписью. Подпись здесь и есть
    доказательство владения — черновика песни в момент загрузки ещё не
    было, привязать файл к владельцу было нечем. Без верной подписи путь
    перебираем, а за ним лицо живого человека.

    Проверок две, и обе обязательны: подпись доказывает, что путь выдали
    мы, а сверка каталога — что подписан именно файл из папки фото песни
    (иначе подписанный путь открыл бы любой файл на диске).

    Args:
        raw: JSON-массив `[{"photo_path", "photo_sig", "role", "ord",
            "card_id"}, ...]`.

    Returns:
        Список `(путь, роль, порядок, card_id)`.

    Raises:
        HTTPException: 400 — JSON не разобран, подпись не сошлась, файла
            нет или он лежит вне папки фото песни.
    """
    try:
        items = json.loads(raw or "[]")
    except ValueError:
        raise HTTPException(status_code=400, detail="Фото не разобраны")
    if not isinstance(items, list):
        raise HTTPException(status_code=400, detail="Фото не разобраны")

    root = Path(SONG_PHOTO_DIR).resolve()
    out: list[tuple[str, str, int, str | None]] = []
    for item in items:
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail="Фото не разобрано")
        path = str(item.get("photo_path") or "")
        sig = str(item.get("photo_sig") or "")
        if not path or not clip_signing.verify_song_photo_sig(path, sig):
            logger.warning("клип: фото {} без верной подписи", path)
            raise HTTPException(
                status_code=400,
                detail="Это фото сюда не подходит — загрузите его заново")
        resolved = Path(path).resolve()
        if resolved.parent != root or not resolved.is_file():
            logger.warning("клип: фото {} вне папки песни или пропало", path)
            raise HTTPException(
                status_code=400,
                detail="Это фото сюда не подходит — загрузите его заново")
        role, ord_ = _role_of(item)
        card_id = item.get("card_id")
        out.append((str(resolved), role, ord_,
                    str(card_id)[:64] if card_id else None))
    return out


def _tg_deeplink(db: Session, job_id: str) -> str | None:
    """Ссылка «Получить клип в Telegram» или None, если бот не настроен.

    Нажатие открывает бота и шлёт ему `/start <токен>` — только так мы
    узнаём chat_id заказчика: адресовать сообщение по @username Telegram
    не позволяет, а chat_id человек отдаёт, лишь написав боту первым.

    В ссылке случайный токен, а не job_id (аудит 02.10.2026): id задачи
    светится в адресах Studio. Каждый вызов выпускает новый токен и
    затирает хеш прежнего — сырой токен нигде не хранится. Коммит —
    за вызывающим.

    Args:
        db: сессия БД.
        job_id: идентификатор задачи сборки.

    Returns:
        URL вида `https://t.me/<бот>?start=<токен>` либо None.
    """
    bot = settings.telegram_bot_username
    if not bot:
        return None
    raw, digest = clip_signing.new_tg_token()
    db.execute(update(ClipJob).where(ClipJob.id == uuid.UUID(job_id))
               .values(tg_token_hash=digest))
    return f"https://t.me/{bot.lstrip('@')}?start={raw}"


def _live_job(db: Session, did: uuid.UUID) -> ClipJob | None:
    """Отдаёт живую или уже собранную задачу черновика, если она есть.

    Args:
        db: сессия БД.
        did: идентификатор черновика.

    Returns:
        Последнюю задачу в статусе running/done или None.
    """
    return db.execute(
        select(ClipJob).where(ClipJob.draft_id == did)
        .where(ClipJob.status.in_(("running", "done")))
        .order_by(ClipJob.started_at.desc())).scalars().first()


@router.post("/{draft_id}/start")
async def start_clip(draft_id: str, bg: BackgroundTasks,
                     photos: list[UploadFile] = File(default=[]),
                     roles: str = Form(""),
                     photo_paths: str = Form(""),
                     contact: str = Form(...),
                     contact_kind: str = Form(...),
                     consent: str = Form(...),
                     sub: Subscriber | None = Depends(требуется_доступ),
                     db: Session = Depends(get_db)) -> dict:
    """Принимает фото участников и запускает фоновую сборку клипа.

    Источников фото два, и они смешиваются в одном запуске. Люди приезжают
    путями: их снимки загрузила ещё карточка героя (`/studio/photo`), и
    грузить второй раз человека заставлять незачем. Совместное фото и
    места по-прежнему выбираются прямо здесь и едут файлами.

    Args:
        draft_id: UUID черновика песни.
        bg: фоновые задачи FastAPI.
        photos: фото, выбранные прямо в форме клипа (каждое проверяется по
            содержимому).
        roles: JSON-массив `[{"role":"hero","ord":0}, ...]`, по индексу
            совпадающий с `photos`.
        photo_paths: JSON-массив уже загруженных фото
            `[{"photo_path", "photo_sig", "role", "ord", "card_id"}, ...]`.
        contact: куда доставить ссылку.
        contact_kind: telegram или email.
        consent: "true" — пользователь подтвердил права на ВСЕ фото.
        sub: оплативший из `требуется_доступ` или None — вход по общему
            коду (`?invite=`), свои и демо, без личной квоты.
        db: сессия БД.

    Returns:
        {"job_id": str}.

    Raises:
        HTTPException: 401 — не вошли; 429 — личная квота или
            суточный лимит; 404 — черновик не найден или чужой; 400 — нет
            согласия, негодный состав участников или фото не прошло
            проверку.
    """
    # Порядок намеренный: сперва то, что защищает баланс, — отказ не должен
    # зависеть от валидности остальной формы. Личная квота идёт перед
    # глобальным потолком: подписчику важнее внятное «клипы кончились»,
    # чем «сервис занят».
    # Доступ — зависимостью в сигнатуре, до разбора формы: прод 02.10.2026
    # анонимный запуск при пустом CLIP_INVITE_CODE проходил как «свой».
    _check_quota(db, sub)
    _check_rate(db)
    did = _uuid_or_404(draft_id, "Черновик не найден")
    draft = db.get(SongDraft, did)
    # Чужой черновик — тот же 404: 403 подтвердил бы, что такой есть.
    if draft is None or (sub is not None and draft.subscriber_id != sub.id):
        raise HTTPException(status_code=404, detail="Черновик не найден")
    if consent.strip().lower() != "true":
        raise HTTPException(
            status_code=400,
            detail="Нужно согласие: подтвердите, что имеете право "
                   "использовать эти фото")
    # Пути разбираются ДО чтения файлов: подпись не сошлась — отказ дешевле
    # разбора мегабайтов, а на диске ничего не остаётся.
    ready = _parse_photo_paths(photo_paths)
    parsed_roles = _parse_roles(roles, len(photos))
    if not photos and not ready:
        raise HTTPException(status_code=400, detail="Нужно хотя бы одно фото")
    if len(photos) + len(ready) > cfg.CLIP_MAX_PHOTOS:
        raise HTTPException(
            status_code=400,
            detail=f"Фото не больше {cfg.CLIP_MAX_PHOTOS}: герой, "
                   f"до {cfg.CLIP_MAX_GUESTS} гостей, одно совместное и "
                   f"до {cfg.CLIP_MAX_PLACES} мест")

    # Состав считается по ОБЪЕДИНЁННОМУ списку: инварианты выверены
    # прод-инцидентами, и разделение фото между двумя полями формы не
    # должно давать способ их обойти.
    _check_composition(parsed_roles + [(role, ord_) for _, role, ord_, _ in ready],
                       needs_hero=_needs_hero(draft.event or ""))

    # КАЖДОЕ фото проверяется по содержимому, и всё — ДО записи на диск:
    # одно битое фото роняет запрос целиком, не оставляя мусора и не
    # запуская оплаченный прогон, который развалится на середине.
    blobs: list[tuple[bytes, str]] = []
    for photo, (role, _ord) in zip(photos, parsed_roles):
        data = await photo.read()
        try:
            # Байты берём из валидатора: у MPO с айфона он отдаёт
            # пересохранённый первый кадр, а не исходный контейнер.
            fmt, _, _, data = validate_photo(data, name=photo.filename or "",
                                             with_data=True)
        except PhotoRejected as exc:
            logger.warning("клип: фото отвергнуто — {}", exc)
            raise HTTPException(status_code=400, detail=str(exc))
        if not role.startswith("place:"):
            # Кадрируем на лицо. Снимок с КАМЕРЫ айфона (4284×5712, человек
            # по пояс) уходил в видеомодель целиком, и на кадре 480×854
            # лицу доставалось ~78 пикселей — черты модель не удерживала, а
            # достраивала, сползая к среднему лицу (прод-ревью 2026-09-21:
            # «увеличились носы»). Фото из галереи люди берут уже
            # кадрированными, поэтому там дефекта не было.
            # У МЕСТА лица нет: кроп превратил бы вид в случайный фрагмент.
            cropped = crop_to_face(data)
            if cropped is not data:
                # Расширение идёт за СОДЕРЖИМЫМ: кадрировщик всегда пишет
                # JPEG, но при ненайденном лице отдаёт исходные байты как
                # есть — и тогда png остаётся png. Файловый хост KIE
                # определяет тип по имени, и расхождение даёт 500 «File
                # type not supported» (инцидент 2026-07-21).
                data, fmt = cropped, "JPEG"
        blobs.append((data, EXT_BY_FORMAT[fmt]))

    # Идемпотентность дешёвой проверкой: живой или успешный job — не платим
    # дважды. Отсекает обычный повтор (пользователь жмёт кнопку снова), но
    # НЕ гонку: между этим select и вставкой ниже код пишет фото на диск.
    # Настоящая защита — уникальный индекс, см. ниже.
    existing = _live_job(db, did)
    if existing is not None:
        return {"job_id": str(existing.id)}

    # Имя файла своё: пользовательское в путь не попадает (обход каталога).
    # Расширение — из формата, распознанного ПО СОДЕРЖИМОМУ, а не из имени,
    # присланного браузером. Без расширения файловый хост KIE отвечает
    # 500 "File type not supported": тип он определяет по имени (инцидент
    # 2026-07-21, клип падал на первой же загрузке фото).
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    saved: list[tuple[str, str, int, str | None]] = []
    for (data, ext), (role, ord_) in zip(blobs, parsed_roles):
        path = UPLOAD_DIR / (uuid.uuid4().hex + ext)
        path.write_bytes(data)
        saved.append((str(path), role, ord_, None))
    # Оригиналы с этапа песни остаются на месте: create_clip_job копирует
    # их в папку прогона, а стирает копии только конвейер. Повторный запуск
    # клипа по той же песне обязан быть возможен.
    saved.extend(ready)

    # Гонку закрывает БД, а не код: уникальный индекс на живую задачу
    # черновика. Прод 13.08.2026 — два одновременных запроса прошли
    # проверку выше оба, клип сгенерился дважды и сжёг весь баланс
    # (~1000 кр.), готового клипа не получили ни одного.
    try:
        job_id = create_clip_job(draft_id, contact=contact,
                                 contact_kind=contact_kind, photos=saved,
                                 subscriber_id=str(sub.id) if sub else None)
    except IntegrityError:
        # Проиграли гонку: задачу успел создать параллельный запрос.
        # Подключаемся к ней вместо второй оплаченной генерации.
        db.rollback()
        existing = _live_job(db, did)
        if existing is None:
            # Индекс сработал, а задачи нет — значит дело не в гонке.
            raise
        logger.warning("клип: гонка запуска черновика {} — отдаём задачу {}",
                       did, existing.id)
        link = _tg_deeplink(db, str(existing.id))
        db.commit()
        return {"job_id": str(existing.id), "tg_deeplink": link}

    # Задача вставлена — отпускаем блокировку подписчика из _check_quota.
    # Явно, а не по закрытию сессии: зависимость может закрыться только
    # после фоновой задачи, и подписчик стоял бы запертым весь клип.
    link = _tg_deeplink(db, job_id)
    db.commit()
    bg.add_task(run_clip_job, job_id, draft_id)
    return {"job_id": job_id, "tg_deeplink": link}


def _свой_клип(db: Session, job_id: str, sub: Subscriber | None) -> ClipJob:
    """Отдаёт задачу клипа, если она видна этому входу; иначе 404.

    Вход по общему коду (`sub is None`) видит всё. Подписчик — только
    задачи, запущенные им (`subscriber_id` пишет `start_clip`). Чужая —
    тот же 404, что и несуществующая: существование не подтверждаем.

    Args:
        db: сессия БД.
        job_id: UUID задачи строкой.
        sub: подписчик или None.

    Returns:
        Задача клипа.

    Raises:
        HTTPException: задачи нет, id битый или она чужая (404).
    """
    jid = _uuid_or_404(job_id, "Задача не найдена")
    job = db.get(ClipJob, jid)
    if job is None or (sub is not None and job.subscriber_id != sub.id):
        raise HTTPException(status_code=404, detail="Задача не найдена")
    return job


# Что видит человек при сбое сборки. Сырой `error_msg` — текст исключения
# провайдера: адреса API, коды, иногда куски запроса. Он остаётся в БД и
# логе, наружу не уходит.
CLIP_FAILED_TEXT = ("Не получилось собрать клип. Попробуйте ещё раз — "
                    "если повторится, напишите нам")


@router.get("/by-drafts")
async def list_clips_by_drafts(ids: str = "",
                               sub: Subscriber | None = Depends(требуется_вход),
                               db: Session = Depends(get_db)) -> list[dict]:
    """Готовые клипы по списку черновиков песен — для экрана «Мои клипы».

    Зачем. Прод 03.09.2026: клип собрался, 791 кр. списан, а найти его
    негде — история была только у песен. Ссылка на файл живёт 72 часа
    (`sign_clip_url`), после чего клип терялся навсегда.

    Приватность: только вошедшему и только его клипы (`subscriber_id`);
    вход по общему коду видит все. До 02.10.2026 ручка отвечала без входа
    любому, кто принёс id черновика, — а он ездит в ссылках /app/song/<id>.
    Срок пакета не проверяется: купленное раньше остаётся видно.

    Маршрут объявлен ДО `/{job_id}`, иначе FastAPI примет «by-drafts» за
    идентификатор задачи и вернёт 404.

    Args:
        ids: CSV из UUID черновиков песен (максимум 50).
        sub: подписчик из `требуется_вход` или None (общий код).
        db: сессия БД.

    Returns:
        Список готовых клипов, свежие первыми: job_id, draft_id, дата и
        подписанная ссылка.

    Raises:
        HTTPException: 401 — не вошли; 400, если ID больше 50.
    """
    raw = [x for x in ids.split(",") if x.strip()]
    if len(raw) > 50:
        raise HTTPException(status_code=400, detail="слишком много ID (макс. 50)")
    valid: list[uuid.UUID] = []
    for x in raw:
        try:
            valid.append(uuid.UUID(x.strip()))
        except ValueError:
            continue          # битый ID молча отбрасываем, как в /studio/songs
    if not valid:
        return []
    q = select(ClipJob).where(ClipJob.draft_id.in_(valid),
                              ClipJob.status == "done")
    if sub is not None:
        q = q.where(ClipJob.subscriber_id == sub.id)
    rows = db.execute(q.order_by(ClipJob.started_at.desc())).scalars().all()
    return [{"job_id": str(j.id), "draft_id": str(j.draft_id),
             "finished_at": j.finished_at.isoformat() if j.finished_at else None,
             "url": clip_signing.sign_clip_url(str(j.id))} for j in rows]


@router.get("/{job_id}")
async def get_clip_status(job_id: str,
                          sub: Subscriber | None = Depends(требуется_вход),
                          db: Session = Depends(get_db)) -> dict:
    """Отдаёт статус сборки и подписанную ссылку на готовый клип.

    Args:
        job_id: UUID задачи.
        sub: подписчик из `требуется_вход` или None (общий код).
        db: сессия БД.

    Returns:
        Статус, стадию, прогресс по сценам; при сбое — человеческий текст
        вместо сырой ошибки; при готовности — ссылку.

    Raises:
        HTTPException: 401 — не вошли; 404 — задачи нет или она чужая.
    """
    job = _свой_клип(db, job_id, sub)
    error = None
    if job.status == "failed":
        logger.info("клип {}: отдан статус сбоя, причина — {}",
                    job.id, job.error_msg)
        error = CLIP_FAILED_TEXT
    out = {"status": job.status, "stage": job.stage,
           "scenes_done": job.scenes_done, "scenes_total": job.scenes_total,
           "error": error}
    if job.status == "done":
        out["url"] = clip_signing.sign_clip_url(str(job.id))
    return out


@router.get("/{job_id}/events")
async def clip_events(job_id: str,
                      sub: Subscriber | None = Depends(требуется_вход),
                      db: Session = Depends(get_db)):
    """SSE-прогресс сборки клипа до терминального статуса.

    Задача проверяется ДО открытия потока: несуществующий или чужой id
    получает 404 сразу, а не час кадров «queued» (держал соединение и
    подтверждал, что ручка живая). Задачу `start_clip` создаёт до ответа,
    поэтому у законного клиента она к этому моменту уже есть.

    Args:
        job_id: UUID задачи.
        sub: подписчик из `требуется_вход` или None (общий код).
        db: сессия БД.

    Returns:
        StreamingResponse (text/event-stream).

    Raises:
        HTTPException: 401 — не вошли; 404 — задачи нет или она чужая.
    """
    jid = _свой_клип(db, job_id, sub).id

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
