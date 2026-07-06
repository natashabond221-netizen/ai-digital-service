"""Узлы графа B2a (генератор): load_storyboard → generate_voices →
ensure_ref_frames → generate_scene_frames → generate_videos → generate_music.

Все медиа-узлы graceful (сбой → path=None + errors+, идём дальше). load_storyboard
фатал (без approved нечего производить). Порядок обязателен: голос — вход Kling
Avatar, поэтому generate_voices раньше видео. См. спеку B2.
"""
from __future__ import annotations

import uuid
from pathlib import Path

import httpx
from loguru import logger
from sqlalchemy import select

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.media_clients import upload_file
from backend.agents.content.factory.media_state import GeneratorState
from backend.agents.content.factory.storyboard_repo import load_approved
from backend.db.models import ContentHero
from backend.db.session import get_session


async def _download(url: str, dest: Path) -> None:
    """Скачивает файл по URL в dest (per-call httpx, паттерн контентщика).

    ВАЖНО: CDN KIE (aiquickdraw/redpandaai) отдаёт 403 без User-Agent — доказано
    в R&D 2026-07-02. Заголовок обязателен.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(
        timeout=120.0, headers={"User-Agent": cfg.DOWNLOAD_UA}
    ) as c:
        r = await c.get(url)
        r.raise_for_status()
        dest.write_bytes(r.content)


def load_storyboard_node(
    state: GeneratorState, *, session_factory=get_session,
) -> dict:
    """Читает approved-раскадровку в стейт. ФАТАЛ если approved нет.

    Args:
        state: стейт генератора (niche, опц. storyboard_id).
        session_factory: фабрика сессии.

    Returns:
        dict с полями брифа/промптов/провайдера.

    Raises:
        ValueError: нет approved-раскадровки (нечего производить).
    """
    data = load_approved(
        session_factory=session_factory, niche=state["niche"],
        storyboard_id=state["storyboard_id"])
    if data is None:
        raise ValueError(f"нет approved-раскадровки для ниши {state['niche']}")
    logger.info("load_storyboard: {} topic={}", data["id"], data["topic"])
    return {
        "storyboard_id": data["id"], "topic": data["topic"],
        "video_provider": data["video_provider"],
        "subtitles_enabled": data["subtitles_enabled"],
        "brief": data["brief"], "scene_prompts": data["scene_prompts"],
    }


async def generate_voices_node(state: GeneratorState, *, client) -> dict:
    """Озвучка реплик (TTS). Первым из медиа: голос — вход Kling Avatar.

    Только сцены с dialogue. Graceful: сбой сцены → path=None, errors+.

    Args:
        state: стейт (brief со сценами).
        client: KieClient (или совместимый TTS-клиент).

    Returns:
        dict со scene_voices [{index, path|None}] и errors.
    """
    brief = state["brief"]
    errors = list(state["errors"])
    voices: list[dict] = []
    for sc in brief.scenes:
        if not sc.dialogue:
            voices.append({"index": sc.index, "path": None})
            continue
        try:
            # ElevenLabs text-to-dialogue-v3: input = dialogue-МАССИВ + язык
            # (доказано R&D; {"text","voice"} даёт 422)
            url, _ = await client.create_and_wait(
                model=cfg.TTS_MODEL,
                input={"dialogue": [{"text": sc.dialogue, "voice": cfg.TTS_VOICE}],
                       "language_code": cfg.TTS_LANGUAGE},
                max_wait=cfg.VOICE_MAX_WAIT, poll_interval=cfg.VOICE_POLL)
            dest = cfg.MEDIA_DIR / state["niche"] / f"voice_{sc.index}.mp3"
            await _download(url, dest)
            voices.append({"index": sc.index, "path": str(dest)})
        except Exception as e:  # noqa: BLE001 — graceful по дизайну
            logger.warning("voice scene {} failed: {}", sc.index, e)
            errors.append(f"voice[{sc.index}]: {e}")
            voices.append({"index": sc.index, "path": None})
    return {"scene_voices": voices, "errors": errors}


async def ensure_ref_frames_node(
    state: GeneratorState, *, client, session_factory=get_session,
) -> dict:
    """«Паспортное фото» каждого персонажа каста (first-frame reference).

    Генерит, если у героя ещё нет ref_image_path; сохраняет в content_heroes
    для переиспользования. Graceful: сбой персонажа → пропускаем, errors+.

    Args:
        state: стейт (brief.cast).
        client: KieClient.
        session_factory: фабрика сессии (обновление ref_image_path).

    Returns:
        dict с ref_frames {role: path} и errors.
    """
    brief = state["brief"]
    errors = list(state["errors"])
    frames: dict = {}
    for hero in brief.cast:
        if hero.ref_image_path:
            frames[hero.role] = hero.ref_image_path
            continue
        try:
            url, _ = await client.create_and_wait(
                model=cfg.KIE_REF_MODEL,
                input={"prompt": hero.appearance, "aspect_ratio": "9:16",
                       "output_format": "png"},
                max_wait=cfg.REF_MAX_WAIT, poll_interval=cfg.REF_POLL)
            dest = cfg.MEDIA_DIR / state["niche"] / f"ref_{hero.role}.png"
            await _download(url, dest)
            frames[hero.role] = str(dest)
            with session_factory() as s:
                rows = s.execute(
                    select(ContentHero)
                    .where(ContentHero.niche == state["niche"])
                    .where(ContentHero.role == hero.role)
                ).scalars().all()
                for r in rows:
                    r.ref_image_path = str(dest)
                s.commit()
        except Exception as e:  # noqa: BLE001 — graceful по дизайну
            logger.warning("ref_frame role {} failed: {}", hero.role, e)
            errors.append(f"ref[{hero.role}]: {e}")
    return {"ref_frames": frames, "errors": errors}


async def generate_scene_frames_node(state: GeneratorState, *, client) -> dict:
    """Фото героя В ОБСТАНОВКЕ (Nano Pro) для говорящих сцен.

    Ключевое звено «дорогого» ролика: паспорт + промпт обстановки → герой в
    сцене. Только сцены с dialogue. Graceful: сбой → path=None, errors+.

    Args:
        state: стейт (brief, ref_frames).
        client: KieClient.

    Returns:
        dict со scene_frames [{index, path|None}] и errors.
    """
    brief = state["brief"]
    errors = list(state["errors"])
    ref_frames = state["ref_frames"]
    frames: list[dict] = []
    for sc in brief.scenes:
        if not sc.dialogue:
            frames.append({"index": sc.index, "path": None})
            continue
        role = sc.cast_in_scene[0] if sc.cast_in_scene else None
        ref = ref_frames.get(role) if role else None
        try:
            # Nano Pro image-to-image: промпт ОБЯЗАН требовать сохранение лица
            # с референса (доказано R&D — иначе герой «плывёт» между сценами).
            # Реквизит по visual_desc; общий props_invariant — в бэклоге.
            prompt = (f"Тот же самый человек с референс-фото, сохрани лицо и "
                      f"внешность без изменений. Обстановка: {brief.world}. "
                      f"В кадре: {sc.visual_desc}. Вертикальный кадр 9:16.")
            input_payload = {"prompt": prompt, "aspect_ratio": "9:16",
                             "output_format": "png"}
            if ref:
                # image-to-image требует ПУБЛИЧНЫЙ URL, локальный путь не примут
                input_payload["image_url"] = await upload_file(ref)
            url, _ = await client.create_and_wait(
                model=cfg.KIE_SCENE_FRAME_MODEL, input=input_payload,
                max_wait=cfg.FRAME_MAX_WAIT, poll_interval=cfg.FRAME_POLL)
            dest = cfg.MEDIA_DIR / state["niche"] / f"frame_{sc.index}.png"
            await _download(url, dest)
            frames.append({"index": sc.index, "path": str(dest)})
        except Exception as e:  # noqa: BLE001 — graceful по дизайну
            logger.warning("scene_frame {} failed: {}", sc.index, e)
            errors.append(f"scene_frame[{sc.index}]: {e}")
            frames.append({"index": sc.index, "path": None})
    return {"scene_frames": frames, "errors": errors}
