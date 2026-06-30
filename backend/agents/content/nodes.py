# backend/agents/content/nodes.py
"""Узлы графа агента-контентщика.

Деградация по слоям важности: текст фатален (нет текста → стоп), картинка и
видео graceful (сбой → None/failed, errors+, идём дальше). Принцип CLAUDE.md:
система не падает при недоступности стороннего API.
"""
from __future__ import annotations

import uuid
from pathlib import Path

import httpx
from loguru import logger
from sqlalchemy import func, select

from backend.agents.content import config, prompts
from backend.agents.content.rotation import next_pair
from backend.agents.content.state import ContentState
from backend.db.models import ContentDraft
from backend.db.session import get_session


async def _download(url: str, dest: Path) -> None:
    """Скачивает файл по URL в dest (per-call httpx-клиент)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=60.0) as c:
        r = await c.get(url)
        r.raise_for_status()
        dest.write_bytes(r.content)


def select_topic_node(state: ContentState, *, session_factory=get_session) -> dict:
    """Выбирает рубрику+нишу: manual → forced, auto → ротация по COUNT(*)."""
    if state["trigger"] == "manual" and state["forced_rubric"] and state["forced_niche"]:
        return {"rubric": state["forced_rubric"], "niche": state["forced_niche"]}
    with session_factory() as s:
        step = s.execute(select(func.count()).select_from(ContentDraft)).scalar() or 0
    rubric, niche = next_pair(step)
    logger.info("content select_topic: step={} rubric={} niche={}", step, rubric, niche)
    return {"rubric": rubric, "niche": niche}


async def generate_text_node(state: ContentState, *, router) -> dict:
    """Генерит текст поста. ФАТАЛЬНО при падении LLM (текст — ядро)."""
    prompt = prompts.build_post_prompt(state["rubric"], state["niche"])
    text = await router.acomplete(
        prompt=prompt, system_prompt=prompts.SYSTEM_PROMPT,
        task_type="content", raise_on_exhausted=True,
    )
    return {"post_text": text.strip()}


async def generate_image_node(
    state: ContentState, *, client, aspect_ratio: str = "9:16",
) -> dict:
    """Генерит обложку через KIE. Graceful: сбой → image_path=None.

    Args:
        state: состояние контентщика.
        client: KieClient.
        aspect_ratio: формат картинки (9:16 | 16:9 | 1:1). Дефолт 9:16 —
            обратная совместимость с графом/CLI.
    """
    errors = list(state["errors"])
    task_ids = dict(state["kie_task_ids"])
    try:
        url, task_id = await client.create_and_wait(
            model=config.KIE_IMAGE_MODEL,
            input={"prompt": _visual_prompt(state), "aspect_ratio": aspect_ratio,
                   "output_format": "png"},
            max_wait=config.IMAGE_MAX_WAIT, poll_interval=config.IMAGE_POLL_INTERVAL,
        )
        task_ids["image"] = task_id
        dest = config.MEDIA_DIR / f"{_draft_slug(state)}_cover.png"
        await _download(url, dest)
        return {"image_path": str(dest), "kie_task_ids": task_ids}
    except Exception as e:  # noqa: BLE001 — graceful по дизайну
        logger.warning("content image failed: {}", e)
        errors.append(f"image: {e}")
        return {"image_path": None, "errors": errors, "kie_task_ids": task_ids}


async def generate_video_node(
    state: ContentState, *, client, aspect_ratio: str = "9:16",
) -> dict:
    """Генерит Reels через KIE. Graceful: сбой → video_status=failed.

    Args:
        state: состояние контентщика.
        client: KieClient.
        aspect_ratio: формат видео (9:16 | 16:9 | 1:1). Дефолт 9:16.
    """
    errors = list(state["errors"])
    task_ids = dict(state["kie_task_ids"])
    try:
        url, task_id = await client.create_and_wait(
            model=config.KIE_VIDEO_MODEL,
            input={"prompt": _visual_prompt(state), "aspect_ratio": aspect_ratio,
                   "resolution": "720p", "duration": 10},
            max_wait=config.VIDEO_MAX_WAIT, poll_interval=config.VIDEO_POLL_INTERVAL,
        )
        task_ids["video"] = task_id
        dest = config.MEDIA_DIR / f"{_draft_slug(state)}_reel.mp4"
        await _download(url, dest)
        return {"video_path": str(dest), "video_status": "ok", "kie_task_ids": task_ids}
    except Exception as e:  # noqa: BLE001 — graceful по дизайну
        logger.warning("content video failed: {}", e)
        errors.append(f"video: {e}")
        return {"video_status": "failed", "errors": errors, "kie_task_ids": task_ids}


def persist_draft_node(state: ContentState, *, session_factory=get_session) -> dict:
    """Сохраняет черновик в content_drafts (status=review)."""
    draft = ContentDraft(
        rubric=state["rubric"], niche=state["niche"],
        post_text=state["post_text"], image_path=state["image_path"],
        video_path=state["video_path"], video_status=state["video_status"],
        status="review", errors=state["errors"] or None,
        kie_task_ids=state["kie_task_ids"] or None,
    )
    # id генерится default=uuid.uuid4 (как OutreachAttempt). Берём через uuid4()
    # заранее, чтобы вернуть его без обращения к БД после commit.
    draft.id = uuid.uuid4()
    with session_factory() as s:
        s.add(draft)
        s.commit()
    logger.info("content draft saved: {}", draft.id)
    return {"draft_id": str(draft.id)}


def _visual_prompt(state: ContentState) -> str:
    """Промпт визуала: метафора порядка из хаоса (визуальный код бренда)."""
    return (
        f"Dark tech background, AI agents orchestrating business routine, "
        f"theme: {state['niche']}, brand AI Digital Service, no text overlay, "
        f"premium minimal style"
    )


def _draft_slug(state: ContentState) -> str:
    return f"{state['rubric']}_{state['niche']}"
