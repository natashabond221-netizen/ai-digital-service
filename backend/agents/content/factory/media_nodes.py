"""Узлы графа B2a (генератор): load_storyboard → generate_voices →
ensure_ref_frames → generate_scene_frames → generate_videos → generate_music.

Все медиа-узлы graceful (сбой → path=None + errors+, идём дальше). load_storyboard
фатал (без approved нечего производить). Порядок обязателен: голос — вход Kling
Avatar, поэтому generate_voices раньше видео. См. спеку B2.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import httpx
from loguru import logger
from sqlalchemy import select

from backend.agents.content.factory import assembler as asm
from backend.agents.content.factory import audio_qa
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory import qa_judge
from backend.agents.content.factory.ffmpeg_util import extract_last_frame
from backend.agents.content.factory.media_clients import (
    generate_music_suno, upload_file,
)
from backend.agents.content.factory.media_state import GeneratorState
from backend.agents.content.factory.openrouter_media_client import (
    OpenRouterMediaClient,
)
from backend.agents.content.factory.schemas import ASSISTANT_ROLE, NARRATOR_ROLE, Line
from backend.agents.content.factory.storyboard_repo import load_approved
from backend.core.settings import settings
from backend.db.models import ContentHero
from backend.db.session import get_session

# Единственный инстанс OpenRouter-клиента: 4 медиа-узла выбирают его вместо KIE
# по флагу состояния (image_provider/video_provider_platform/audio_provider).
openrouter_client = OpenRouterMediaClient()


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
        # graceful (R2): старые storyboard/моки без новых ключей → дефолт KIE-путь
        "image_provider": data.get("image_provider", "kie"),
        "video_provider_platform": data.get("video_provider_platform", "kie"),
        "audio_provider": data.get("audio_provider", "kie"),
        "video_model": data.get("video_model", "wan-2.6"),
        # aspect_ratio уже в стейте (из run(); дефолт 9:16) — не перетираем данными storyboard
        "brief": data["brief"], "scene_prompts": data["scene_prompts"],
    }


async def generate_voices_node(state: GeneratorState, *, client) -> dict:
    """Озвучка реплик сцен (TTS). Первым из медиа: голос — вход Kling Avatar.

    Каждая реплика (Line) озвучивается своим голосом: закадровый ассистент —
    ASSISTANT_VOICE_ID, остальные — по роли из каста. Graceful построчно.
    Retry по индексу сцены (audio_retry_indices): перегенерим все реплики сцены.

    Args:
        state: стейт (brief со сценами, audio_retry_indices).
        client: KieClient (или совместимый TTS-клиент).

    Returns:
        dict со scene_voices [{index, lines: [{role, on_screen, path|None}]}] и errors.
    """
    brief = state["brief"]
    errors = list(state["errors"])
    voices: list[dict] = []
    retry_set = set(state.get("audio_retry_indices") or [])
    prev_voices = {v["index"]: v for v in state.get("scene_voices", [])}
    by_role = {h.role: h for h in brief.cast}
    for sc in brief.scenes:
        if retry_set and sc.index not in retry_set:
            voices.append(prev_voices.get(sc.index, {"index": sc.index, "lines": []}))
            continue
        line_results: list[dict] = []
        for li, ln in enumerate(sc.lines):
            openrouter = state.get("audio_provider", "kie") == "openrouter"
            if ln.role == ASSISTANT_ROLE:
                voice = (cfg.OPENROUTER_ASSISTANT_VOICE_ID if openrouter
                         else cfg.ASSISTANT_VOICE_ID)
            elif ln.role == NARRATOR_ROLE:
                # единый голос-рассказчик; под OpenRouter — бренд-голос закадра (onyx),
                # иначе ElevenLabs NARRATOR_VOICE_ID (Charlotte). Симметрично assistant.
                voice = (cfg.OPENROUTER_ASSISTANT_VOICE_ID if openrouter
                         else cfg.NARRATOR_VOICE_ID)
            else:
                hero = by_role.get(ln.role)
                voice = hero.voice_id if (hero and hero.voice_id) else cfg.VOICE_FALLBACK
            try:
                dest = cfg.MEDIA_DIR / state["niche"] / f"voice_{sc.index}_{li}.mp3"
                if openrouter:
                    # OpenRouter (gpt-audio): клиент сам пишет mp3 на dest, БЕЗ _download
                    await openrouter_client.create_and_wait(
                        model=cfg.OPENROUTER_AUDIO_MODEL,
                        input={"_media": "voice", "text": ln.text, "voice": voice,
                               "dest": str(dest)},
                        max_wait=cfg.VOICE_MAX_WAIT, poll_interval=cfg.VOICE_POLL)
                else:
                    # ElevenLabs text-to-dialogue-v3: input = dialogue-МАССИВ + язык
                    # (доказано R&D; {"text","voice"} даёт 422)
                    url, _ = await client.create_and_wait(
                        model=cfg.TTS_MODEL,
                        input={"dialogue": [{"text": ln.text, "voice": voice}],
                               "language_code": cfg.TTS_LANGUAGE},
                        max_wait=cfg.VOICE_MAX_WAIT, poll_interval=cfg.VOICE_POLL)
                    await _download(url, dest)
                path = str(dest)
            except Exception as e:  # noqa: BLE001 — graceful по дизайну
                logger.warning("voice scene {} line {} failed: {}", sc.index, li, e)
                errors.append(f"voice[{sc.index}.{li}]: {e}")
                path = None
            line_results.append({"role": ln.role, "on_screen": ln.on_screen, "path": path})
        voices.append({"index": sc.index, "lines": line_results})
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
            dest = cfg.MEDIA_DIR / state["niche"] / f"ref_{hero.role}.png"
            if state.get("image_provider", "kie") == "openrouter":
                # OpenRouter (v1 text→image): клиент сам пишет png на dest
                await openrouter_client.create_and_wait(
                    model=cfg.OPENROUTER_REF_MODEL,
                    input={"_media": "image", "prompt": hero.appearance,
                           "aspect_ratio": "9:16", "dest": str(dest)},
                    max_wait=cfg.REF_MAX_WAIT, poll_interval=cfg.REF_POLL)
            else:
                url, _ = await client.create_and_wait(
                    model=cfg.KIE_REF_MODEL,
                    input={"prompt": hero.appearance, "aspect_ratio": "9:16",
                           "output_format": "png"},
                    max_wait=cfg.REF_MAX_WAIT, poll_interval=cfg.REF_POLL)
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
    сцене. Только сцены с on_screen-репликой. Graceful: сбой → path=None, errors+.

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
        if _on_screen_line(sc) is None:
            frames.append({"index": sc.index, "path": None})
            continue
        role = _on_screen_line(sc).role  # кадр — под ГОВОРЯЩЕГО в кадре (не первого в касте)
        ref = ref_frames.get(role) if role else None
        try:
            # Nano Pro image-to-image: промпт ОБЯЗАН требовать сохранение лица
            # с референса (доказано R&D — иначе герой «плывёт» между сценами).
            # Реквизит по visual_desc; общий props_invariant — в бэклоге.
            prompt = (f"Тот же самый человек с референс-фото, сохрани лицо и "
                      f"внешность без изменений. Обстановка: {brief.world}. "
                      f"В кадре: {sc.visual_desc}. Вертикальный кадр 9:16.")
            dest = cfg.MEDIA_DIR / state["niche"] / f"frame_{sc.index}.png"
            if state.get("image_provider", "kie") == "openrouter":
                # OpenRouter (v1 text→image): реф image_url НЕ передаём
                await openrouter_client.create_and_wait(
                    model=cfg.OPENROUTER_SCENE_FRAME_MODEL,
                    input={"_media": "image", "prompt": prompt,
                           "aspect_ratio": "9:16", "dest": str(dest)},
                    max_wait=cfg.FRAME_MAX_WAIT, poll_interval=cfg.FRAME_POLL)
            else:
                input_payload = {"prompt": prompt, "aspect_ratio": "9:16",
                                 "output_format": "png"}
                if ref:
                    # image-to-image требует ПУБЛИЧНЫЙ URL, локальный путь не примут
                    input_payload["image_url"] = await upload_file(ref)
                url, _ = await client.create_and_wait(
                    model=cfg.KIE_SCENE_FRAME_MODEL, input=input_payload,
                    max_wait=cfg.FRAME_MAX_WAIT, poll_interval=cfg.FRAME_POLL)
                await _download(url, dest)
            frames.append({"index": sc.index, "path": str(dest)})
        except Exception as e:  # noqa: BLE001 — graceful по дизайну
            logger.warning("scene_frame {} failed: {}", sc.index, e)
            errors.append(f"scene_frame[{sc.index}]: {e}")
            frames.append({"index": sc.index, "path": None})
    return {"scene_frames": frames, "errors": errors}


def _by_index(items: list[dict], index: int) -> dict | None:
    """Находит элемент списка по ключу index (или None)."""
    for it in items:
        if it["index"] == index:
            return it
    return None


def _on_screen_line(sc) -> Line | None:
    """Возвращает единственную on_screen-реплику сцены (или None).

    Инвариант валидатора гарантирует ≤1 такую реплику.
    """
    for ln in sc.lines:
        if ln.on_screen:
            return ln
    return None


def _run_ffmpeg(cmd: list[str]) -> None:
    """Запускает ffmpeg-команду (вырезка сегмента трека для липсинка).

    Args:
        cmd: список аргументов ffmpeg.
    """
    subprocess.run(cmd, check=True, capture_output=True)


# QA-джиттер: Veo-эндпоинт seed не принимает (probe 2026-07-07), поэтому на
# retry варьируем сам промпт — микро-хвост против артефактов (стратегия из спеки
# «страховка на случай игнора seed»).
_JITTER = ", clean anatomy, stable motion, no distortion"


def _public_media_url(dest: Path) -> str:
    """Строит наш публичный /media-URL для файла под MEDIA_DIR (H3-обход).

    MEDIA_DIR (.../media/factory) смонтирована как MEDIA_DIR.parent → '/media'
    (main.py). Файл .../media/factory/<niche>/<f> доступен снаружи по
    api_base_url/media/factory/<niche>/<f> — публично, без TTL, наш хост.

    Args:
        dest: локальный путь файла под MEDIA_DIR.

    Returns:
        Абсолютный URL вида '<api_base_url>/media/factory/<niche>/<file>'.
    """
    rel = dest.relative_to(cfg.MEDIA_DIR.parent)
    return f"{settings.api_base_url.rstrip('/')}/media/{rel.as_posix()}"


async def _silent_start_frame(client, prompt: str, niche: str, index: int,
                              *, frame_host: str = "redpanda",
                              image_provider: str = "kie",
                              ref_path: str | None = None) -> str:
    """Старт-кадр немой сцены: Nano-Banana text→image по промпту сцены.

    Kling/Seedance image→video требует обязательный image_url, а немым сценам
    кадр не генерят (generate_scene_frames_node — только dialogue). Лёгкий кадр
    по provider_prompt → анимируем НАШ кадр (не veo с нуля → чинит этничность).

    Провайдер кадра выбирается флагом image_provider (в voiceover-формате ВСЕ
    сцены немые → это основной поставщик кадров, поэтому флаг обязан влиять сюда).

    Args:
        client: KieClient (KIE-путь).
        prompt: провайдер-промпт сцены.
        niche: ниша (папка ассетов).
        index: индекс сцены.
        frame_host: хостинг URL кадра — "redpanda" (upload_file, дефолт) или
            "media" (наш публичный /media-mount; H3-обход, если модель не берёт
            redpandaai-URL).
        image_provider: "kie" (KIE Nano) | "openrouter" (OpenRouter Nano Banana).
        ref_path: опц. фото-референс героя (клип к песне) — кадр идёт image→image,
            лицо сохраняется. Учитывается ТОЛЬКО на KIE-пути: контракт image→image
            у OpenRouter не выверен, а закадровый формат в проде ходит через него.

    Returns:
        Публичный URL кадра для image_url.

    Raises:
        Exception: сбой генерации/скачивания/загрузки (ловит вызывающий узел).
    """
    dest = cfg.MEDIA_DIR / niche / f"silent_start_{index}.png"
    if image_provider == "openrouter":
        # OpenRouter (v1 text→image): клиент сам пишет png на dest
        await openrouter_client.create_and_wait(
            model=cfg.OPENROUTER_REF_MODEL,
            input={"_media": "image", "prompt": prompt,
                   "aspect_ratio": "9:16", "dest": str(dest)},
            max_wait=cfg.FRAME_MAX_WAIT, poll_interval=cfg.FRAME_POLL)
    else:
        # Референс есть → image→image, лицо героя сохраняется. Без него —
        # прежнее поведение text→image (не ломаем существующие ролики).
        if ref_path:
            # Seedream: image_urls — МАССИВ (строковое image_url не читается),
            # quality обязателен. Контракт выверен пробами 2026-07-20.
            model = cfg.KIE_SCENE_FRAME_MODEL
            payload = {
                "prompt": prompt,
                "image_urls": [await upload_file(ref_path)],
                "aspect_ratio": "9:16",
                "quality": cfg.KIE_SCENE_FRAME_QUALITY,
            }
        else:
            model = cfg.KIE_REF_MODEL
            payload = {"prompt": prompt, "aspect_ratio": "9:16",
                       "output_format": "png"}
        url, _ = await client.create_and_wait(
            model=model, input=payload,
            max_wait=cfg.FRAME_MAX_WAIT, poll_interval=cfg.FRAME_POLL)
        await _download(url, dest)
    if frame_host == "media":
        return _public_media_url(dest)
    return await upload_file(str(dest))


async def generate_videos_node(state: GeneratorState, *, client) -> dict:
    """Видео сцен с развилкой по классу сцены. Graceful посценно.

    sales_reels: ВСЕ сцены немые (закадр+субтитры, липсинка нет). music_clip:
    поющая в кадре (sung_on_screen) — Kling Avatar (публичные URL scene_frame +
    сегмент трека), звук вшит. Немая: Kling v2.5 Turbo image→video (Nano
    старт-кадр как image_url, continuity → last-frame предыдущей НЕМОЙ как
    tail_image_url), muted.

    Args:
        state: стейт (brief, scene_frames, scene_voices, scene_prompts).
        client: KieClient.

    Returns:
        dict со scene_videos [{index, path|None, task_id, status, muted}] и errors.
    """
    brief = state["brief"]
    errors = list(state["errors"])
    is_music_clip = state.get("mode") == "music_clip"
    # music_clip: трек ведёт — он должен быть готов ДО видео (для сегментов липсинка).
    # Граф ставит generate_music после видео, поэтому здесь генерим лениво, если пуст.
    if is_music_clip and not state.get("music_path"):
        try:
            mb = brief.style_preset or "cinematic"
            url = await generate_music_suno(
                f"Music track, {mb} style, theme {state['niche']}",
                callback_url=cfg.SUNO_CALLBACK_URL, model=cfg.SUNO_MODEL,
                max_wait=cfg.MUSIC_MAX_WAIT, poll_interval=cfg.MUSIC_POLL)
            dest = cfg.MEDIA_DIR / state["niche"] / "music.mp3"
            await _download(url, dest)
            state = {**state, "music_path": str(dest)}
        except Exception as e:  # noqa: BLE001 — graceful; поющие сцены упадут по месту
            logger.warning("music_clip track pre-gen failed: {}", e)
            errors.append(f"music_pregen: {e}")
    videos: list[dict] = []
    prev_silent_path: str | None = None   # last-frame берём ТОЛЬКО у немой сцены
    retry_set = set(state.get("retry_indices") or [])
    prev_videos = {v["index"]: v for v in state.get("scene_videos", [])}
    attempts = state.get("scene_attempts") or {}
    sung_offset = 0.0   # смещение поющей сцены в цельном треке (music_clip)
    for sc in brief.scenes:
        if retry_set and sc.index not in retry_set:
            # не в списке на перегенерацию — сохраняем прежний результат
            if sc.index in prev_videos:
                videos.append(prev_videos[sc.index])
            # continuity: прежнее немое видео остаётся источником last-frame
            old = prev_videos.get(sc.index)
            if old and old.get("muted") and old.get("path"):
                prev_silent_path = old["path"]
            continue
        # sales_reels: липсинка нет — ВСЕ сцены немые (закадр+субтитры). Avatar
        # остаётся только для music_clip (пение в кадре под сегмент трека).
        talking = bool(sc.sung_on_screen) if is_music_clip else False
        try:
            if talking:
                frame = _by_index(state["scene_frames"], sc.index)
                if not (frame and frame["path"]):
                    raise RuntimeError("нет scene_frame для avatar-сцены")
                # Kling Avatar требует ПУБЛИЧНЫЕ URL, не локальные пути
                image_url = await upload_file(frame["path"])
                if is_music_clip:
                    # аудио для липсинка = сегмент ЦЕЛЬНОГО трека по таймингу сцены
                    # (не TTS). В финал пойдёт цельный трек — сегмент только для губ.
                    if not state.get("music_path"):
                        raise RuntimeError("music_clip: нет трека для сегмента липсинка")
                    seg = str(cfg.MEDIA_DIR / state["niche"] / f"seg_{sc.index}.mp3")
                    _run_ffmpeg(asm.build_segment_cmd(
                        state["music_path"], sung_offset, sc.duration_sec, seg))
                    audio_url = await upload_file(seg)
                else:
                    sv = _by_index(state["scene_voices"], sc.index) or {}
                    on_line = next(
                        (r for r in sv.get("lines", []) if r["on_screen"]), None)
                    if not (on_line and on_line["path"]):
                        raise RuntimeError("нет voice для on_screen-реплики avatar-сцены")
                    audio_url = await upload_file(on_line["path"])
                url, task_id = await client.create_and_wait(
                    model=cfg.KIE_AVATAR_MODEL,
                    input={"image_url": image_url, "audio_url": audio_url,
                           "prompt": sc.motion or sc.visual_desc},
                    max_wait=cfg.VIDEO_MAX_WAIT, poll_interval=cfg.VIDEO_POLL)
                muted = False
                # говорящая сцена НЕ источник continuity для немых — сбрасываем
                prev_silent_path = None
            else:
                prompt_row = _by_index(state["scene_prompts"], sc.index) or {}
                prompt = prompt_row.get("provider_prompt", sc.visual_desc)
                # QA-retry: Kling seed не принимает — на повторной попытке варьируем
                # промпт микро-джиттером (страховка из спеки VLM-QA).
                if attempts.get(sc.index, 0) >= 1:
                    prompt = prompt + _JITTER
                # обязательный старт-кадр немой сцены (наш Nano-кадр → чинит
                # этничность: Kling анимирует НАШ кадр, не генерит человека с нуля)
                is_or_video = (state.get("video_provider_platform", "kie")
                               == "openrouter")
                # OpenRouter-модели тянут image_url со своей стороны — при H3-блокере
                # redpandaai отдаём кадр через наш публичный /media (cfg.OPENROUTER_FRAME_HOST)
                frame_host = cfg.OPENROUTER_FRAME_HOST if is_or_video else "redpanda"
                start_url = await _silent_start_frame(
                    client, prompt, state["niche"], sc.index, frame_host=frame_host,
                    image_provider=state.get("image_provider", "kie"))
                if is_or_video:
                    # OpenRouter немая: клиент сам пишет mp4 на dest, БЕЗ _download.
                    # tail_image_url для OpenRouter не передаём (v1). model_key →
                    # маппинг модели внутри клиента.
                    or_attempt = attempts.get(sc.index, 0)
                    or_dest = (cfg.MEDIA_DIR / state["niche"]
                               / f"scene_{sc.index}_take{or_attempt}.mp4")
                    await openrouter_client.create_and_wait(
                        model="",
                        input={"_media": "video", "model_key": state["video_model"],
                               "prompt": prompt, "image_url": start_url,
                               "duration": 5, "aspect_ratio": state["aspect_ratio"],
                               "dest": str(or_dest)},
                        max_wait=cfg.OPENROUTER_VIDEO_MAX_WAIT,
                        poll_interval=cfg.OPENROUTER_VIDEO_POLL)
                    url = None            # файл уже на диске — общий _download пропустим
                    task_id = None
                else:
                    kling_input: dict = {
                        "prompt": prompt, "image_url": start_url, "duration": "5",
                        "negative_prompt": cfg.KLING_NEGATIVE_PROMPT,
                        "cfg_scale": cfg.KLING_CFG_SCALE,
                    }
                    # continuity: last-frame ПРЕДЫДУЩЕЙ НЕМОЙ сцены → хвостовой кадр
                    # (Kling tail_image_url, а не костыль veo со стартовым кадром;
                    # лицо из avatar-сцены как хвост заезда машины = мусор → только немые)
                    if prompt_row.get("is_continuity") and prev_silent_path:
                        frame_dest = str(cfg.MEDIA_DIR / state["niche"]
                                         / f"lastframe_{sc.index}.png")
                        last = extract_last_frame(prev_silent_path, frame_dest)
                        if last:
                            kling_input["tail_image_url"] = await upload_file(last)
                    url, task_id = await client.create_and_wait(
                        model=cfg.KIE_SILENT_VIDEO_MODEL, input=kling_input,
                        max_wait=cfg.VIDEO_MAX_WAIT, poll_interval=cfg.VIDEO_POLL)
                muted = True
            attempt = attempts.get(sc.index, 0)
            dest = cfg.MEDIA_DIR / state["niche"] / f"scene_{sc.index}_take{attempt}.mp4"
            if url is not None:            # OpenRouter уже записал файл на dest
                await _download(url, dest)
            if not talking:
                prev_silent_path = str(dest)
            # music_clip: звук финала = цельный трек Suno, потому ВСЕ сцены muted
            # (иначе вокал Kling наложится на трек). sales_reels: как раньше.
            final_muted = True if is_music_clip else muted
            videos.append({"index": sc.index, "path": str(dest),
                           "task_id": task_id, "status": "ok", "muted": final_muted})
        except Exception as e:  # noqa: BLE001 — graceful по дизайну
            logger.warning("video scene {} failed: {}", sc.index, e)
            errors.append(f"video[{sc.index}]: {e}")
            videos.append({"index": sc.index, "path": None, "task_id": None,
                           "status": "failed",
                           "muted": True if is_music_clip else not talking})
        if is_music_clip:
            sung_offset += sc.duration_sec   # трек идёт непрерывно по сценам
    return {"scene_videos": videos, "errors": errors}


def _best_take(scores: list[dict], index: int, current: dict) -> dict:
    """Возвращает scene_video-запись с максимальным score среди дублей сцены.

    Args:
        scores: накопленные scene_scores.
        index: индекс сцены.
        current: текущая (последняя) scene_video-запись сцены.

    Returns:
        scene_video-dict лучшего дубля (path/score).
    """
    takes = [s for s in scores if s["index"] == index and s.get("path")]
    if not takes:
        return current
    best = max(takes, key=lambda s: s.get("score", -1))
    return {**current, "path": best["path"]}


def _qa_router():
    """LLMRouter для судьи (ленивый импорт — не тянуть в модульный уровень)."""
    from backend.core.llm_router import LLMRouter
    return LLMRouter()


async def qa_scene_node(
    state: GeneratorState, *,
    judge=qa_judge.judge_scene,
    extract=qa_judge.extract_frames,
) -> dict:
    """VLM-QA немых сцен: оценка → retry бракованных → финал лучшего дубля.

    Только НЕМЫЕ (muted=True) сцены с path. При QA_ENABLED=False — passthrough.
    Graceful: сбой судьи трактуется как ok (внутри judge_scene).

    Args:
        state: GeneratorState.
        judge: инъектируемый судья (тест подменяет).
        extract: инъектируемый извлекатель кадров.

    Returns:
        dict с scene_scores, retry_indices, qa_retry_budget, scene_attempts,
        scene_videos (финализированные), errors.
    """
    errors = list(state["errors"])
    if not cfg.QA_ENABLED:
        return {"retry_indices": [], "errors": errors}

    scores = list(state["scene_scores"])
    attempts = dict(state["scene_attempts"])
    budget = state["qa_retry_budget"]
    videos = {v["index"]: v for v in state["scene_videos"]}
    reject_pending: list[int] = []

    for idx, v in videos.items():
        if v.get("muted") is not True or not v.get("path"):
            continue  # говорящие / failed — не оцениваем
        frames = qa_judge.frames_to_b64(extract(v["path"], cfg.QA_FRAMES_PER_SCENE))
        verdict = await judge(
            frames, router=_qa_router(), scene_desc=state["niche"],
            threshold=cfg.QA_SCORE_THRESHOLD,
        )
        attempt = attempts.get(idx, 0)
        scores.append({"index": idx, "take": attempt, "score": verdict["score"],
                       "verdict": verdict["verdict"], "reasons": verdict["reasons"],
                       "path": v["path"]})
        if verdict["verdict"] == "reject":
            can_retry = budget > 0 and attempt + 1 < cfg.QA_MAX_ATTEMPTS_PER_SCENE
            if can_retry:
                reject_pending.append(idx)
                attempts[idx] = attempt + 1
                budget -= 1
            else:
                # исчерпали — берём лучший дубль, пишем аудит
                best = _best_take(scores, idx, v)
                videos[idx] = best
                errors.append(
                    f"qa[{idx}]: принят дубль score={max(s['score'] for s in scores if s['index']==idx)}"
                    f" после {attempt+1} попыток (порог {cfg.QA_SCORE_THRESHOLD} не достигнут)")
        else:
            videos[idx] = _best_take(scores, idx, v)  # ok — тоже лучший из имеющихся

    return {
        "scene_scores": scores, "scene_attempts": attempts,
        "qa_retry_budget": budget, "retry_indices": reject_pending,
        "scene_videos": list(videos.values()), "errors": errors,
    }


def _route_after_qa(state: GeneratorState) -> str:
    """Развилка после QA: есть что перегенерить → generate_videos, иначе music."""
    return "generate_videos" if state.get("retry_indices") else "generate_music"


async def audio_qa_node(state: GeneratorState, *, judge=audio_qa.judge_voice) -> dict:
    """Аудио-QA озвучки: STT-сверка каждой реплики (Line) сцены с voice-path.

    Перебирает реплики сцены; сверяет по отдельности (per-line). Retry — по
    индексу сцены: если хотя бы одна реплика забракована, вся сцена уходит в
    reject_pending, budget/attempts инкрементируются ОДИН раз на сцену (не на
    реплику). При AUDIO_QA_ENABLED=False — passthrough. Graceful: judge
    трактует недоступность STT как ok.

    Args:
        state: GeneratorState.
        judge: инъектируемый судья озвучки (тест подменяет).

    Returns:
        dict с audio_scores (per-line записи), audio_scene_attempts,
        audio_qa_budget, audio_retry_indices, errors.
    """
    errors = list(state["errors"])
    if not cfg.AUDIO_QA_ENABLED:
        return {"audio_retry_indices": [], "errors": errors}

    brief = state["brief"]
    scores = list(state.get("audio_scores") or [])
    attempts = dict(state.get("audio_scene_attempts") or {})
    budget = state.get("audio_qa_budget", cfg.AUDIO_QA_RETRY_BUDGET)
    voices = {v["index"]: v for v in state["scene_voices"]}
    reject_pending: list[int] = []

    for sc in brief.scenes:
        sv = voices.get(sc.index)
        if not sv:
            continue
        line_paths = sv.get("lines", [])
        attempt = attempts.get(sc.index, 0)
        scene_flagged = False
        for li, ln in enumerate(sc.lines):
            rec = line_paths[li] if li < len(line_paths) else None
            if not (rec and rec.get("path")):
                continue  # TTS упал ранее — нечего проверять
            verdict = judge(rec["path"], ln.text, threshold=cfg.AUDIO_QA_THRESHOLD)
            scores.append({"index": sc.index, "line_idx": li, "take": attempt,
                           "score": verdict["score"], "verdict": verdict["verdict"],
                           "transcript": verdict["transcript"],
                           "expected": ln.text, "path": rec["path"]})
            if verdict["verdict"] == "reject" and not scene_flagged:
                can_retry = budget > 0 and attempt + 1 < cfg.AUDIO_QA_MAX_ATTEMPTS_PER_SCENE
                if can_retry:
                    reject_pending.append(sc.index)
                    attempts[sc.index] = attempt + 1
                    budget -= 1
                    scene_flagged = True
                else:
                    errors.append(
                        f"audio_qa[{sc.index}.{li}]: озвучка принята после {attempt+1} "
                        f"попыток (score={verdict['score']:.2f} < порог {cfg.AUDIO_QA_THRESHOLD})")
                    scene_flagged = True

    return {
        "audio_scores": scores, "audio_scene_attempts": attempts,
        "audio_qa_budget": budget, "audio_retry_indices": reject_pending,
        "errors": errors,
    }


def _route_after_audio_qa(state: GeneratorState) -> str:
    """Развилка после аудио-QA: есть брак → перегенерить голоса, иначе — дальше."""
    return "generate_voices" if state.get("audio_retry_indices") else "ensure_ref_frames"


async def generate_music_node(state: GeneratorState) -> dict:
    """Фон-музыка под настроение ролика (Suno, отдельный эндпоинт). Graceful.

    Suno НЕ через KieClient (другой эндпоинт /api/v1/generate) — зовём
    generate_music_suno из media_clients. Errors из state сохраняем (граф мёржит,
    но при прямом вызове узла список остаётся полным).

    Args:
        state: стейт (brief.style_preset, niche).

    Returns:
        dict с music_path (или None) и errors.
    """
    brief = state["brief"]
    errors = list(state["errors"])
    # music_clip уже сгенерил цельный трек в generate_videos (он ведёт клип) — не дублируем
    if state.get("music_path"):
        return {"music_path": state["music_path"], "errors": errors}
    try:
        prompt = f"Background music, {brief.style_preset} style, theme {state['niche']}"
        url = await generate_music_suno(
            prompt, callback_url=cfg.SUNO_CALLBACK_URL, model=cfg.SUNO_MODEL,
            max_wait=cfg.MUSIC_MAX_WAIT, poll_interval=cfg.MUSIC_POLL)
        dest = cfg.MEDIA_DIR / state["niche"] / "music.mp3"
        await _download(url, dest)
        return {"music_path": str(dest), "errors": errors}
    except Exception as e:  # noqa: BLE001 — graceful по дизайну
        logger.warning("music failed: {}", e)
        errors.append(f"music: {e}")
        return {"music_path": None, "errors": errors}
