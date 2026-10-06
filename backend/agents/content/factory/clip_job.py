"""Жизненный цикл сборки клипа. Зеркалит song_job."""
from __future__ import annotations

import os
import shutil
import time
import uuid as _uuid
import itertools
from datetime import datetime, timedelta, timezone
from pathlib import Path

from loguru import logger
from sqlalchemy import update

from sqlalchemy import select

from backend.core.llm_router import router as default_router
from backend.db.models import ClipJob, ClipPhoto, SongDraft
from backend.db.session import get_session

from .clip_pipeline import (assemble_clip, deliver_clip,
                            ensure_budget, render_scenes)
from .clip_pipeline import scenes_seconds, timings_to_lines
from .assembler import _probe_duration
from .clip_storyboard import build_clip_storyboard, scenes_for_song
from .name_gender import gender_of
from .media_clients import fetch_lyric_timings
from .media_config import MEDIA_DIR

CLIP_DIR = MEDIA_DIR / "clip"


def _adopt_photo(path: str, job_id: str, slot: str) -> str:
    """Копирует фото участника в папку прогона, отдавая путь к КОПИИ.

    Конвейер удаляет фото после сборки, а удалять он вправе только то, что
    создал сам. Реальный инцидент 2026-07-20: отладочный прогон получил путь
    к фото на Рабочем столе и стёр личный файл пользователя. Копия внутри
    папки прогона делает удаление безопасным при любом источнике пути.

    Args:
        path: исходный путь к фото (может быть где угодно на диске).
        job_id: идентификатор задачи — имя папки прогона.
        slot: роль с номером ("hero", "guest_0") — имя файла копии, чтобы
            фото участников не затирали друг друга.

    Returns:
        Путь к копии внутри папки прогона.
    """
    workdir = CLIP_DIR / job_id
    workdir.mkdir(parents=True, exist_ok=True)
    copy = workdir / f"photo_{slot}{Path(path).suffix}"
    shutil.copyfile(path, copy)
    return str(copy)


def _drop_photo(path: str | None) -> None:
    """Удаляет КОПИЮ фото из папки прогона: дольше сборки она не хранится.

    Путь вне папки клипа игнорируется: чужие файлы конвейер не трогает —
    см. `_adopt_photo`.

    Args:
        path: путь к копии фото или None.
    """
    if not path:
        return
    try:
        if CLIP_DIR.resolve() not in Path(path).resolve().parents:
            logger.warning("фото {} вне папки клипа — не трогаем", path)
            return
        os.remove(path)
    except OSError:
        logger.warning("не удалось удалить фото {}", path)


def _drop_photos(session_factory, jid: _uuid.UUID,
                 photos: dict[str, str]) -> None:
    """Стирает копии фото всех участников и обнуляет пути в БД.

    Зовётся и на успехе, и на падении: чужие лица не должны оставаться на
    диске дольше сборки, чем бы она ни кончилась. Строки clip_photos
    остаются — роль участника это часть истории задачи.

    Args:
        session_factory: фабрика сессий.
        jid: идентификатор задачи.
        photos: пути к копиям по ролям.
    """
    for path in photos.values():
        _drop_photo(path)
    try:
        with session_factory() as s:
            s.execute(update(ClipPhoto).where(ClipPhoto.job_id == jid)
                      .values(path=None))
            s.commit()
    except Exception:
        # Файлы уже стёрты — это главное. Провал записи не должен
        # подменять собой настоящую причину падения задачи.
        logger.warning("не удалось обнулить пути фото задачи {}", jid)


def create_clip_job(draft_id: str, *, contact: str, contact_kind: str,
                    photos: list[tuple],
                    subscriber_id: str | None = None,
                    session_factory=get_session) -> str:
    """Создаёт запись задачи в статусе running с фото всех участников.

    Args:
        draft_id: идентификатор SongDraft.
        contact: куда доставить ссылку.
        contact_kind: telegram или email.
        photos: список `(путь, роль, порядок)` либо
            `(путь, роль, порядок, card_id)`; роль — hero/guest/together/place.
            Короткая форма остаётся ради старых вызовов: `card_id` тогда
            None, и раскадровка соберётся по `ord`, как раньше.
            Оригиналы не изменяются — в задачу ложатся копии внутри папки
            прогона.
        subscriber_id: чья квота расходуется; None — вход по общему коду.
        session_factory: фабрика сессий (подменяется в тестах).

    Returns:
        Идентификатор созданного ClipJob строкой.
    """
    jid = _uuid.uuid4()
    copies = [(_adopt_photo(item[0], str(jid), f"{item[1]}_{item[2]}"),
               item[1], item[2], item[3] if len(item) > 3 else None)
              for item in photos]
    with session_factory() as s:
        s.add(ClipJob(id=jid, status="running", stage="queued",
                      draft_id=_uuid.UUID(draft_id), contact=contact,
                      contact_kind=contact_kind,
                      subscriber_id=(_uuid.UUID(subscriber_id)
                                     if subscriber_id else None),
                      consent_at=datetime.now(timezone.utc)))
        s.add_all([ClipPhoto(job_id=jid, path=p, role=role, ord=ord_,
                             card_id=card_id)
                   for p, role, ord_, card_id in copies])
        s.commit()
    return str(jid)


def _photo_key(role: str, ord_: int) -> str:
    """Ключ фото для раскадровки: «hero», «guest:0», «place:0», «together».

    Нумеруются роли, которых бывает несколько: без номера три фото мест
    схлопнулись бы в один ключ `place`, и в клип попало бы только последнее.
    """
    return f"{role}:{ord_}" if role in ("guest", "place") else role


def _card_position(cards: list, card_id: str | None) -> int | None:
    """Позиция карточки с таким `card_id` в списке черновика.

    Args:
        cards: `SongDraft.heroes` или `SongDraft.guests`.
        card_id: идентификатор карточки из ClipPhoto (может быть None).

    Returns:
        Индекс карточки или None, если её в черновике нет.
    """
    if not card_id:
        return None
    for i, card in enumerate(cards or []):
        if isinstance(card, dict) and card.get("card_id") == card_id:
            return i
    return None


def _photo_keys(rows: list, *, heroes: list, guests: list) -> list[str]:
    """Ключи раскадровки для строк ClipPhoto — по позиции карточки человека.

    `ord` фото перестал быть надёжным идентификатором: снимок живёт в
    карточке героя или гостя всё время заполнения мастера, а карточку из
    середины списка можно удалить. Тогда карточки сдвигаются, а `ord`
    остаются прежними — имя из `_photo_names` (оно берётся по позиции
    карточки) село бы на чужое лицо.

    Фолбэк на `ord` — в двух случаях: `card_id` нет вовсе (задача старше
    этой правки) и карточка в черновике не нашлась (её удалили уже ПОСЛЕ
    загрузки фото). Терять снимок молча хуже, чем поставить его по
    прежнему номеру.

    Args:
        rows: строки ClipPhoto одной задачи.
        heroes: `SongDraft.heroes`.
        guests: `SongDraft.guests`.

    Returns:
        Ключи в порядке строк: «hero», «guest:0», «place:0», «together».
    """
    out: list[str] = []
    for r in rows:
        pos = None
        if r.role == "guest":
            pos = _card_position(guests, getattr(r, "card_id", None))
        elif r.role == "hero":
            pos = _card_position(heroes, getattr(r, "card_id", None))
        out.append(_photo_key(r.role, r.ord if pos is None else pos))

    # Ключи гостей считаются двумя разными способами — по позиции карточки
    # и по `ord` фолбэком, — и могут сойтись на одном номере. Лишние герои
    # (они едут ролью `guest`, своей карточки в списке гостей не имеют и
    # всегда идут фолбэком) эту вероятность заметно подняли. Столкновение
    # не безобидно: `photos` — словарь, и одно лицо молча вытеснило бы
    # другое, то есть человек, отмеченный «в клип» и оплаченный, в клип бы
    # не попал. Сдвигаем повтор на первый свободный номер: место в
    # раскадровке дороже красивой нумерации.
    seen: set[str] = set()
    for i, key in enumerate(out):
        if key in seen and key.startswith("guest:"):
            free = next(n for n in itertools.count()
                        if f"guest:{n}" not in seen)
            logger.warning("clip: ключ {} занят, фото card_id={} уходит в "
                           "guest:{}", key,
                           getattr(rows[i], "card_id", None), free)
            key = f"guest:{free}"
            out[i] = key
        seen.add(key)
    return out


def _photo_names(heroes: list, guests: list, *,
                 rows: list | None = None) -> dict[str, str]:
    """Имена участников по ключам фото — для привязки к слотам `@ImageN`.

    Именованная роль рядом со ссылкой на слот («Сергей references
    @Image1») держит лицо лучше голого индекса: похожие лица иначе
    усредняются в гибрид. Индекс тот же, что у `ord` фото, — карточки
    героев и гостей и фото к ним пользователь заполняет одним списком.

    Args:
        heroes: `SongDraft.heroes` — карточки героев с полем `name`.
        guests: `SongDraft.guests` — карточки гостей с полем `name`.

    Returns:
        Словарь вида `{"hero": "Сергей", "guest:0": "Дмитрий"}`; безымянные
        карточки пропускаются — промпт возьмёт ролевое обозначение.

    Героев в черновике может быть несколько, а фото героя в клипе одно
    (`_photo_key` не нумерует роль `hero`). Имя берётся у ТОЙ карточки,
    чьё фото поехало: в клип отмечают того, кого хотят видеть, и это не
    обязательно первый в списке. Без строк фото (старый вызов) — у первой
    карточки, как было.

    Остальные отмеченные герои едут ролью `guest` — они такие же участники
    кадра, просто не главные. Их имена ищутся среди карточек ГЕРОЕВ по
    `card_id`: искать по номеру среди гостей значит подписать чужим именем
    (прод-ревью 2026-09-11).

    Args:
        rows: строки ClipPhoto задачи; по `card_id` фото роли `hero` ищется
            карточка героя, давшая снимок.
    """
    out: dict[str, str] = {}
    hero_card_id = next((getattr(r, "card_id", None) for r in rows or []
                         if r.role == "hero" and getattr(r, "card_id", None)),
                        None)
    cards = [h for h in heroes or [] if isinstance(h, dict)]
    first = next((h for h in cards if h.get("card_id") == hero_card_id), None) \
        if hero_card_id else None
    if first is None:
        first = next(iter(cards), None)
    if first and str(first.get("name") or "").strip():
        out["hero"] = str(first["name"]).strip()
    for i, g in enumerate(guests or []):
        if isinstance(g, dict) and str(g.get("name") or "").strip():
            out[f"guest:{i}"] = str(g["name"]).strip()

    # Лишние герои приезжают ролью `guest` (роль `hero` не нумеруется, и
    # второй-третий отмеченный герой в неё не укладывается). Их имя живёт в
    # карточке ГЕРОЯ, а не гостя: без этого прохода Ирина подписалась бы
    # именем гостя, стоящего на её номере, — или осталась бы без имени.
    # Ключ берётся из `_photo_keys`, чтобы имя и лицо считались одинаково.
    by_card = {str(c.get("card_id")): str(c.get("name") or "").strip()
               for c in cards if c.get("card_id")}
    for row, key in zip(rows or [],
                        _photo_keys(list(rows or []), heroes=heroes,
                                    guests=guests)):
        if row.role != "guest":
            continue
        name = by_card.get(str(getattr(row, "card_id", "") or ""))
        if name:
            out[key] = name
    return out


def cast_from_draft(*, photo_keys: list[str], heroes: list, guests: list,
                    rows: list) -> list[dict]:
    """Карточки участников по порядку слотов — для промпта раскадровки.

    Прод-ревью 2026-09-14 (демо-клип, Аня и Максим): в раскадровку
    уезжало одно ЧИСЛО гостей, и действия раздавались наугад — кофе
    Максима достался Ане. Имена в системе были, но доезжали только до
    промпта СЦЕНЫ (`build_scene_prompt`), а действия раздаёт раскадровка.

    Состав считается тем же проходом и по тем же ключам, что и фото
    (`_photo_keys`): иначе имя село бы на чужое лицо — `photos` словарь,
    а слоты считаются по позиции.

    ⚠ Порядок списка — это порядок слотов `@ImageN`. Сортировать его
    нельзя (`tests/test_clip_image_refs.py`).

    Args:
        photo_keys: ключи фото по порядку строк (`_photo_keys`).
        heroes: `SongDraft.heroes` — у них есть `habits`.
        guests: `SongDraft.guests` — у них есть `role` (кем приходится).
        rows: строки ClipPhoto той же задачи, в том же порядке.

    Returns:
        Список карточек `{role, name, gender, habits, kinship}` по
        порядку слотов; людей без фото в нём нет.
    """
    hero_cards = {str(h.get("card_id")): h for h in heroes or []
                  if isinstance(h, dict) and h.get("card_id")}
    guest_cards = {str(g.get("card_id")): g for g in guests or []
                   if isinstance(g, dict) and g.get("card_id")}

    out: list[dict] = []
    for key, row in zip(photo_keys, rows or []):
        if key == "together" or key.startswith("place:"):
            continue
        card_id = str(getattr(row, "card_id", "") or "")
        # Лишние герои едут ролью `guest`, но карточка у них геройская —
        # с привычками. Ищем сначала среди героев, иначе Ирина получила
        # бы родство чужого гостя (тот же разбор, что в `_photo_names`).
        card = hero_cards.get(card_id) or guest_cards.get(card_id) or {}
        out.append({
            "role": key,
            "name": str(card.get("name") or "").strip(),
            "gender": gender_of(card),
            "habits": str(card.get("habits") or "").strip(),
            "kinship": str(card.get("role") or "").strip(),
        })
    return out


async def _lyric_timings(task_id: str | None,
                         audio_id: str | None) -> list[dict] | None:
    """Читает таймкоды пения, если у песни есть идентификаторы Suno.

    Ни один сбой здесь не имеет права уронить задачу: таймкоды нужны для
    нарезки сцен по пению и для субтитров, но клип собирается и без них.
    Нет идентификаторов (песня старше правки) или чтение не удалось —
    сцены идут прежней равной длины, субтитры — равномерным фолбэком.

    Args:
        task_id: `song_drafts.suno_task_id` или None.
        audio_id: `song_drafts.suno_audio_id` или None.

    Returns:
        Строки `{"start", "end", "text"}` или None.
    """
    if not (task_id and audio_id):
        logger.info("таймкодов нет: песня без идентификаторов Suno — фолбэк")
        return None
    try:
        words = await fetch_lyric_timings(task_id, audio_id)
    except Exception:  # noqa: BLE001 — клиент и так мягкий, это страховка
        logger.warning("чтение таймкодов сорвалось — субтитры по фолбэку")
        return None
    if not words:
        return None
    return timings_to_lines(words)


def _set_stage(session_factory, jid: _uuid.UUID, stage: str,
               *, done: int | None = None, total: int | None = None) -> None:
    """Обновляет стадию и heartbeat короткоживущей сессией."""
    values: dict = {"stage": stage,
                    "last_seen_at": datetime.now(timezone.utc)}
    if done is not None:
        values["scenes_done"] = done
    if total is not None:
        values["scenes_total"] = total
    with session_factory() as s:
        s.execute(update(ClipJob).where(ClipJob.id == jid).values(**values))
        s.commit()


async def run_clip_job(job_id: str, draft_id: str, *,
                       debug_scenes: int | None = None,
                       session_factory=get_session) -> None:
    """Собирает клип и доставляет ссылку.

    Args:
        job_id: идентификатор ClipJob.
        draft_id: идентификатор SongDraft.
        debug_scenes: ограничение числа сцен для отладки.
        session_factory: фабрика сессий.
    """
    jid = _uuid.UUID(job_id)
    did = _uuid.UUID(draft_id)
    photos: dict[str, str] = {}
    try:
        with session_factory() as s:
            draft = s.get(SongDraft, did)
            job = s.get(ClipJob, jid)
            lyrics = draft.lyrics or ""
            title = draft.title or "Песня"
            event = draft.event
            mood = draft.mood or ""
            track = draft.track_path
            suno_task_id = draft.suno_task_id
            suno_audio_id = draft.suno_audio_id
            contact = job.contact
            contact_kind = job.contact_kind
            rows = s.execute(select(ClipPhoto)
                             .where(ClipPhoto.job_id == jid)).scalars().all()
            names = _photo_names(draft.heroes, draft.guests, rows=rows)
            keys = _photo_keys(rows, heroes=draft.heroes, guests=draft.guests)
            photos = {k: r.path for k, r in zip(keys, rows) if r.path}
            # Состав — по тем же строкам, что дали фото: участник без
            # снимка в кадр не попадёт, и обещать его раскадровщику нельзя.
            shot = [(k, r) for k, r in zip(keys, rows) if r.path]
            cast = cast_from_draft(photo_keys=[k for k, _ in shot],
                                   heroes=draft.heroes, guests=draft.guests,
                                   rows=[r for _, r in shot])

        if not photos:
            # Достижимо на повторе уже убранной задачи: пути обнулены, а
            # строки остались. Без этой проверки в seedream ушёл бы пустой
            # image_urls — модель нарисовала бы случайное лицо, и клип за
            # ~350 кредитов оказался бы про постороннего человека.
            raise ValueError("нет ни одного фото участника — клип не о ком собирать")

        guests = sum(1 for k in photos if k.startswith("guest:"))
        places = sum(1 for k in photos if k.startswith("place:"))
        # Режим определяется фактическим составом фото, а не поводом: API уже
        # решил, обязателен ли герой, а сюда важно лишь то, есть он или нет —
        # без него раскадровка ведётся местами, а кадр не ищет лицо.
        has_hero = "hero" in photos

        _set_stage(session_factory, jid, "storyboard")
        # Сцен столько, чтобы клип шёл не короче песни: прод-ревью
        # 2026-08-13 — клип обрывался раньше музыки, потому что сцен всегда
        # просили 7 независимо от трека. Трека нет (клип без музыки) —
        # scenes_for_song(0.0) вернёт прежний минимум.
        song_s = _probe_duration(track) if track else 0.0
        want_scenes = scenes_for_song(song_s)
        logger.info("clip: песня {:.1f} с → {} сцен", song_s, want_scenes)
        # Таймкоды пения — ДО раскадровки: из них сцены режутся по смыслу и
        # длятся столько, сколько поётся их кусок. Прод-ревью 06.10 (клип
        # родителям): при равных сценах «мама Тоня несёт пирог» шла, пока
        # пели уже про папу Вову. Чтение бесплатное, и те же строки дальше
        # идут в субтитры. Нет таймкодов — прежние равные сцены.
        timings = await _lyric_timings(suno_task_id, suno_audio_id)
        # `cast` несёт имена, пол и привычки — без них раскадровщик
        # раздаёт действия наугад: прод-ревью 2026-09-14, кофе Максима
        # достался Ане. Имена доезжали только до промпта СЦЕНЫ, а действия
        # раздаёт раскадровка.
        storyboard = await build_clip_storyboard(
            lyrics, event=event, title=title, guests=guests,
            has_together="together" in photos, router=default_router,
            scenes=want_scenes, has_hero=has_hero, places=places, mood=mood,
            cast=cast, lines=timings)
        if debug_scenes:
            # Режем ПОСЛЕ раскадровки, а не просьбой к LLM: и модель, и
            # фолбэк всё равно выдают 6-8 сцен, а отладочный прогон обязан
            # стоить ровно столько сцен, сколько попросили — это живые
            # деньги (6.5+45 кредитов за сцену).
            storyboard = storyboard[:debug_scenes]
        _set_stage(session_factory, jid, "frames",
                   total=len(storyboard), done=0)

        # Баланс проверяется здесь: число сцен уже известно, а платить ещё
        # не начали. Прод 13.08.2026 — денег хватило на 5 сцен из 7, ~370
        # кредитов ушло впустую (недособранный клип бесполезен целиком).
        # Секундами, а не числом сцен: сцены по пению разной длины.
        await ensure_budget(scenes=len(storyboard),
                            seconds=scenes_seconds(storyboard))

        _set_stage(session_factory, jid, "video")

        def _progress(done: int, total: int) -> None:
            _set_stage(session_factory, jid, "video", done=done, total=total)

        # Сборщика кадра между фото и видео больше нет: фото участников
        # уходят прямо в видеомодель. Стадия «frames» осталась в БД ради
        # старых задач, но прогон её больше не проходит.
        videos = await render_scenes(storyboard, photos=photos,
                                     names=names, on_progress=_progress,
                                     cache_dir=str(CLIP_DIR / job_id / "cache"))

        _set_stage(session_factory, jid, "assembly")
        path = await assemble_clip(videos, music_path=track, lyrics=lyrics,
                                   job_id=job_id, timings=timings,
                                   song_sec=song_s,
                                   # Повод и имена — на финальную карточку.
                                   event=event, names=names)

        _drop_photos(session_factory, jid, photos)
        with session_factory() as s:
            s.execute(update(ClipJob).where(ClipJob.id == jid).values(
                status="done", stage="done", clip_path=path,
                finished_at=datetime.now(timezone.utc)))
            s.commit()

        _set_stage(session_factory, jid, "delivery")
        await deliver_clip(job_id, contact=contact, kind=contact_kind)
    except Exception as exc:
        logger.exception("clip job {} упал", job_id)
        _drop_photos(session_factory, jid, photos)
        with session_factory() as s:
            s.execute(update(ClipJob).where(ClipJob.id == jid).values(
                status="failed", stage="failed",
                error_msg=str(exc)[:512],
                finished_at=datetime.now(timezone.utc)))
            s.commit()


def sanate_stale_clip_jobs(stale_after_minutes: int = 90, *,
                           session_factory=get_session) -> int:
    """Закрывает задачи, не пережившие рестарт сервиса.

    Args:
        stale_after_minutes: порог молчания heartbeat.
        session_factory: фабрика сессий.

    Returns:
        Число закрытых задач.
    """
    threshold = datetime.now(timezone.utc) - timedelta(minutes=stale_after_minutes)
    with session_factory() as s:
        result = s.execute(
            update(ClipJob)
            .where(ClipJob.status == "running")
            .where(ClipJob.last_seen_at < threshold)
            .values(status="failed", stage="failed",
                    finished_at=datetime.now(timezone.utc),
                    error_msg="сервер перезапущен, задача не пережила рестарт"))
        s.commit()
        count = result.rowcount or 0
    if count:
        logger.warning("Clip sanation: {} зависших задач → failed", count)
    return count


# Фото людей с этапа песни: тот же путь, что у `backend.api.studio`.
# Держим здесь константой по умолчанию, чтобы санация не тянула за собой
# импорт слоя API (он тянет FastAPI и всю обвязку роутера).
SONG_PHOTO_DIR = MEDIA_DIR / "song_photo"
# Фото, загруженные прямо в мастере клипа: тот же путь, что у
# `backend.api.clip` (UPLOAD_DIR), по той же причине продублирован здесь.
CLIP_UPLOAD_DIR = MEDIA_DIR / "clip" / "upload"
# Голоса гостей с этапа песни: тот же путь, что у `backend.api.studio`
# (ручка /studio/stt).
SONG_VOICE_DIR = MEDIA_DIR / "song_voice"

# 🔴 ОБЕЩАНИЕ ПОЛИТИКИ, а не настройка. Политика на проде
# (frontend/landing/politika.html, раздел «Сколько мы храним данные»)
# обещает: «Фотографии — 14 дней, затем удаляются автоматически». Этот
# же срок подан в уведомлении в Роскомнадзор.
#
# ⚠ Менять число здесь — значит менять публичный документ и уведомление
# регулятору. Не «подкрутить ретеншен», а переписать политику.
#
# Считаем от возраста ФАЙЛА, хотя политика говорит «после готовности
# клипа». Это сделано намеренно и в пользу человека: клип может не
# собраться вообще (бросил мастер, кончилась квота), и привязка к
# готовности оставила бы такие фото на диске навсегда — ровно тот
# случай, который и надо закрыть. Файл всегда старше своего клипа,
# поэтому фактический срок хранения не превышает обещанный.
PHOTO_RETENTION_DAYS = 14


def _стереть_старые(root: Path, older_than_days: int, что: str) -> int:
    """Стирает файлы старше срока в одной папке.

    Вглубь не ходим: в папке лежат только файлы, а подпапка означала бы
    чужие данные — стирать их санация права не имеет.

    Args:
        root: папка с файлами.
        older_than_days: возраст в сутках, после которого файл стирается.
        что: название для журнала.

    Returns:
        Число удалённых файлов.
    """
    if not root.is_dir():
        return 0
    threshold = time.time() - older_than_days * 86400
    removed = 0
    for item in root.iterdir():
        if not item.is_file():
            continue
        try:
            if item.stat().st_mtime >= threshold:
                continue
            item.unlink()
            removed += 1
        except OSError as exc:
            # Файл мог исчезнуть между обходом и удалением — санация не
            # имеет права уронить старт сервиса.
            logger.warning("уборка {}: {} не стёрт — {}", что, item, exc)
    if removed:
        logger.info("уборка {}: стёрто {} файлов старше {} сут.",
                    что, removed, older_than_days)
    return removed


def sanate_uploaded_photos(older_than_days: int = PHOTO_RETENTION_DAYS, *,
                           upload_dir: Path | None = None) -> int:
    """Стирает фото, загруженные прямо в мастере клипа.

    Эта папка не убиралась НИКЕМ: конвейер стирает только свои копии
    внутри папки прогона (`_drop_photo`), а оригиналы оставались на
    диске бессрочно — при том, что политика обещает удалить их через
    14 дней. Оригиналы живут дольше сборки намеренно: повторный запуск
    клипа по той же песне обязан быть возможен, — но не вечно.

    Args:
        older_than_days: возраст в сутках; по умолчанию срок из политики.
        upload_dir: папка с фото; None — общая CLIP_UPLOAD_DIR.

    Returns:
        Число удалённых файлов.
    """
    root = Path(upload_dir) if upload_dir is not None else CLIP_UPLOAD_DIR
    return _стереть_старые(root, older_than_days, "фото клипа")


def sanate_song_photos(older_than_days: int = PHOTO_RETENTION_DAYS, *,
                       photo_dir: Path | None = None) -> int:
    """Стирает фото людей, загруженные в карточках мастера песни.

    Клип может не собраться вообще (человек бросил мастер, не хватило
    квоты) — тогда снимок живого лица остался бы на диске навсегда при
    обещании «удаляем сразу после сборки». Уборкой конвейера это не
    закрывается: он удаляет только СВОИ копии внутри папки прогона.

    Второй долг вида media/clip/upload заводить нельзя, поэтому чистим по
    возрасту той же санацией на старте FastAPI, что закрывает зависшие
    задачи.

    Вглубь не ходим: в папке лежат только файлы, а подпапка означала бы
    чужие данные — стирать их эта функция права не имеет.

    Args:
        older_than_days: возраст в сутках, после которого файл стирается.
        photo_dir: папка с фото; None — общая SONG_PHOTO_DIR.

    Returns:
        Число удалённых файлов.
    """
    root = Path(photo_dir) if photo_dir is not None else SONG_PHOTO_DIR
    return _стереть_старые(root, older_than_days, "фото песни")


def sanate_song_voices(older_than_days: int = PHOTO_RETENTION_DAYS, *,
                       voice_dir: Path | None = None) -> int:
    """Стирает голосовые записи гостей (пожелания из /studio/stt).

    Голос — те же персональные данные, что фото, и тот же срок из
    политики. До 02.10.2026 эту папку не убирал никто.

    Args:
        older_than_days: возраст в сутках; по умолчанию срок из политики.
        voice_dir: папка с записями; None — общая SONG_VOICE_DIR.

    Returns:
        Число удалённых файлов.
    """
    root = Path(voice_dir) if voice_dir is not None else SONG_VOICE_DIR
    return _стереть_старые(root, older_than_days, "голоса гостей")


def sanate_clip_run_dirs(older_than_days: int = PHOTO_RETENTION_DAYS, *,
                         clip_dir: Path | None = None) -> int:
    """Стирает папки прогонов клипа старше срока — с копиями фото внутри.

    Конвейер стирает копии фото сам (`_drop_photos`), но задача, не
    пережившая рестарт, закрывается `sanate_stale_clip_jobs` без уборки —
    и копии лиц с кэшем сцен оставались на диске навсегда.

    Папкой прогона считается только подпапка с именем-UUID: `upload` и
    всё прочее — чужое. Готовый клип `<job_id>.mp4` лежит рядом файлом и
    не трогается. Возраст — по САМОМУ СТАРОМУ файлу внутри: прогон
    длится минуты, и раз в папке есть файл старше срока, значит фото
    оттуда тоже старше срока.

    Args:
        older_than_days: возраст в сутках; по умолчанию срок из политики.
        clip_dir: папка клипов; None — общая CLIP_DIR.

    Returns:
        Число удалённых папок.
    """
    root = Path(clip_dir) if clip_dir is not None else CLIP_DIR
    if not root.is_dir():
        return 0
    threshold = time.time() - older_than_days * 86400
    removed = 0
    for run in root.iterdir():
        if not run.is_dir() or run.is_symlink():
            continue
        try:
            _uuid.UUID(run.name)
        except ValueError:
            continue
        try:
            oldest = min([run.stat().st_mtime]
                         + [f.stat().st_mtime for f in run.rglob("*")
                            if f.is_file()])
            if oldest >= threshold:
                continue
            shutil.rmtree(run)
            removed += 1
        except OSError as exc:
            logger.warning("уборка прогонов клипа: {} не стёрта — {}", run, exc)
    if removed:
        logger.info("уборка прогонов клипа: стёрто {} папок старше {} сут.",
                    removed, older_than_days)
    return removed
