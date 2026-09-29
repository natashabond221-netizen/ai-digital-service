# backend/agents/content/factory/production_nodes.py
"""Узлы графа B1: load_topic → ensure_cast → direct_storyboard → engineer_prompts.

Режиссёр — validation-retry ×3 → фатал (бриф ядро). Каст и тема обязательны.
prompt_library — graceful (few-shot опционален). Обсервабельность: факт
деградации пишется в errors (урок Task 5 фундамента).
"""
from __future__ import annotations

import json
import uuid

from loguru import logger
from sqlalchemy import select

from backend.agents.content.factory.director_prompts import (
    DIRECTOR_SYSTEM_PROMPT, build_director_prompt, build_retry_feedback,
)
from backend.agents.content.factory.hero_prompts import (
    CAST_SYSTEM_PROMPT, build_cast_prompt,
)
from backend.agents.content.factory import media_config as media_cfg
from backend.agents.content.factory.prompt_engineer import engineer_all
from backend.agents.content.factory.production_state import ProductionState
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief
from backend.agents.content.factory.storyboard_repo import save_storyboard
from backend.agents.content.factory.validation import validate_brief
from backend.agents.content.factory.voice_casting import (
    assign_voices, voices_match_provider,
)
from backend.db.models import ContentHero, ContentPlan, PromptLibrary
from backend.db.session import get_session

MAX_DIRECTOR_RETRIES = 3


def _strip_json(raw: str) -> str:
    """Убирает markdown-обёртку ```json ... ``` из ответа LLM.

    Args:
        raw: сырой текстовый ответ LLM.

    Returns:
        Строка, готовая к json.loads.
    """
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("```", 2)[1] if "```" in raw[3:] else raw[3:]
        if raw.startswith("json"):
            raw = raw[4:]
    return raw.strip("` \n")


def load_topic_node(state: ProductionState, *, session_factory=get_session) -> dict:
    """Берёт тему для ролика: forced_topic или ближайшая planned-тема плана.

    Если задан ``forced_topic`` — используется без похода в БД. Иначе
    достаётся первая тема ниши со статусом ``planned`` из ``content_plan``
    и переводится в ``in_production``. Тема обязательна для производства —
    при отсутствии подходящей записи узел фатально падает.

    Args:
        state: состояние графа (нужны niche, forced_topic).
        session_factory: фабрика сессий БД (для тестов подменяется).

    Returns:
        dict с ключами ``topic`` (и ``plan_id``, если тема взята из плана).

    Raises:
        ValueError: если forced_topic пуст и в content_plan нет
            запланированных тем для ниши.
    """
    if state["forced_topic"]:
        return {"topic": state["forced_topic"]}
    with session_factory() as s:
        rows = s.execute(
            select(ContentPlan)
            .where(ContentPlan.niche == state["niche"])
            .where(ContentPlan.status == "planned")
            .limit(1)
        ).scalars().all()
        if not rows:
            raise ValueError(f"нет запланированных тем для ниши {state['niche']}")
        plan = rows[0]
        plan.status = "in_production"
        s.commit()
        logger.info("load_topic: niche={} topic={}", state["niche"], plan.topic)
        return {"topic": plan.topic, "plan_id": str(plan.id)}


async def ensure_cast_node(
    state: ProductionState, *, router, session_factory=get_session,
) -> dict:
    """Обеспечивает наличие каста ниши: переиспользует существующий или генерирует новый.

    Если для ниши уже есть герои в ``content_heroes`` — они переиспользуются
    и LLM не вызывается (консистентность каста между роликами). Иначе каст
    генерируется через Режиссёра-кастинга и сохраняется в БД.

    Args:
        state: состояние графа (нужна niche).
        router: LLM-роутер с методом ``acomplete``.
        session_factory: фабрика сессий БД.

    Returns:
        dict с ключом ``cast`` — список HeroProfile.

    Raises:
        Exception: при исчерпании LLM-роутера (raise_on_exhausted=True) или
            невалидном JSON-ответе — каст обязателен для производства.
    """
    with session_factory() as s:
        rows = s.execute(
            select(ContentHero).where(ContentHero.niche == state["niche"])
        ).scalars().all()
    if rows:
        cast = [
            HeroProfile(name=r.name, appearance=r.appearance,
                        voice_desc=r.voice_desc, role=r.role,
                        gender=r.gender, age=r.age, voice_id=r.voice_id)
            for r in rows
        ]
        # Пересчёт голосов, если они не соответствуют текущему провайдеру:
        # пустой voice_id (после миграции) ИЛИ ElevenLabs-имя при audio_provider=
        # openrouter (иначе gpt-audio отбивает 400 на 'Adam'/'Sarah' — U4 спеки).
        if not voices_match_provider(cast, state["audio_provider"]):
            assign_voices(cast, provider=state["audio_provider"])
            with session_factory() as s:
                for h in cast:
                    for row in s.execute(
                        select(ContentHero)
                        .where(ContentHero.niche == state["niche"])
                        .where(ContentHero.role == h.role)
                    ).scalars().all():
                        row.voice_id = h.voice_id
                s.commit()
        logger.info("ensure_cast: reuse {} heroes for {}", len(cast), state["niche"])
        return {"cast": cast}

    raw = await router.acomplete(
        prompt=build_cast_prompt(state["niche"]), system_prompt=CAST_SYSTEM_PROMPT,
        task_type="content", raise_on_exhausted=True,
    )
    data = json.loads(_strip_json(raw))
    cast = [
        HeroProfile(name=d["name"], appearance=d["appearance"],
                    voice_desc=d["voice_desc"], role=d["role"],
                    gender=d.get("gender", ""), age=d.get("age", "adult"))
        for d in data
    ]
    assign_voices(cast, provider=state["audio_provider"])
    with session_factory() as s:
        for h in cast:
            row = ContentHero(
                niche=state["niche"], name=h.name, appearance=h.appearance,
                voice_desc=h.voice_desc, role=h.role,
                gender=h.gender, age=h.age, voice_id=h.voice_id,
            )
            row.id = uuid.uuid4()
            s.add(row)
        s.commit()
    logger.info("ensure_cast: generated {} heroes for {}", len(cast), state["niche"])
    return {"cast": cast}


def _build_brief(state: ProductionState, raw: str) -> VideoBrief:
    """Парсит JSON-ответ Режиссёра в VideoBrief.

    Args:
        state: состояние графа (niche, topic, cast, subtitles_enabled).
        raw: сырой текстовый JSON-ответ LLM.

    Returns:
        Собранный VideoBrief.

    Raises:
        Exception: json.JSONDecodeError / KeyError / pydantic.ValidationError
            при невалидном ответе — обрабатывается вызывающим кодом как
            повод для повторной попытки.
    """
    data = json.loads(_strip_json(raw))
    scenes = [Scene(**sc) for sc in data["scenes"]]
    return VideoBrief(
        niche=state["niche"], topic=state["topic"], hero=state["cast"][0],
        world=data["world"], style_preset=data["style_preset"],
        subtitles_enabled=state["subtitles_enabled"], cast=state["cast"], scenes=scenes,
    )


async def direct_storyboard_node(state: ProductionState, *, router) -> dict:
    """Генерирует раскадровку через Режиссёра с validation-retry (до 3 попыток).

    На каждой попытке вызывается LLM, ответ парсится в VideoBrief и
    проверяется детерминированным валидатором. При невалидном результате
    (включая ошибки парсинга JSON/схемы) формируется фидбэк с описанием
    ошибок и добавляется в промпт следующей попытки. После исчерпания
    MAX_DIRECTOR_RETRIES попыток без валидного брифа — узел фатально падает.

    Args:
        state: состояние графа (niche, topic, cast, subtitles_enabled).
        router: LLM-роутер с методом ``acomplete``.

    Returns:
        dict с ключами ``brief`` (VideoBrief) и ``validation_attempts``
        (номер успешной попытки).

    Raises:
        ValueError: если за MAX_DIRECTOR_RETRIES попыток не получен
            валидный бриф.
    """
    known_roles = {h.role for h in state["cast"]}
    base_prompt = build_director_prompt(
        state["niche"], state["topic"], state["cast"], state["subtitles_enabled"],
        script=state.get("script"), aspect_ratio=state.get("aspect_ratio", "9:16"),
    )
    last_errors: list[str] = []
    for attempt in range(1, MAX_DIRECTOR_RETRIES + 1):
        user_prompt = base_prompt
        if last_errors:
            user_prompt = base_prompt + "\n\n" + build_retry_feedback(last_errors)
        raw = await router.acomplete(
            prompt=user_prompt, system_prompt=DIRECTOR_SYSTEM_PROMPT,
            task_type="content", raise_on_exhausted=True,
            # дефолт 1000 обрывал полный JSON (hero+cast+6 сцен) на середине —
            # Unterminated string. 4000 доводит раскадровку до конца (E2E 2026-07-07).
            max_tokens=4000,
            # длинный ответ идёт ~60с; дефолтные 30с в llm_router рвут
            # цепочку и отдают 503 (как в song_lyrics_node).
            timeout_s=90.0,
        )
        try:
            brief = _build_brief(state, raw)
        except Exception as e:  # noqa: BLE001 — невалидный JSON/схема = ещё одна попытка
            last_errors = [f"невалидный VideoBrief: {e}"]
            logger.warning("director attempt {} parse failed: {}", attempt, e)
            continue
        errors = validate_brief(
            brief, known_roles=known_roles,
            is_music_clip=state["niche"] == "music_clip",
            is_narrator=state["niche"] == "sales_reels",
        )
        if not errors:
            logger.info("director ok on attempt {}", attempt)
            return {"brief": brief, "validation_attempts": attempt}
        last_errors = errors
        logger.warning("director attempt {} invalid: {}", attempt, errors)
    raise ValueError(
        f"Режиссёр не выдал валидный бриф за {MAX_DIRECTOR_RETRIES} попыток: {last_errors}"
    )


def engineer_prompts_node(
    state: ProductionState, *, session_factory=get_session,
) -> dict:
    """Собирает provider-промпты по всем сценам брифа.

    Few-shot примеры подтягиваются из ``prompt_library`` для провайдера
    ниши — это graceful-шаг: при ошибке БД узел не падает, а продолжает
    без few-shot и фиксирует факт деградации в ``errors`` (накопительно).

    Args:
        state: состояние графа (brief, provider, errors).
        session_factory: фабрика сессий БД.

    Returns:
        dict с ключом ``scene_prompts`` (и ``errors``, если few-shot
        не удалось получить).
    """
    brief = state["brief"]
    try:
        with session_factory() as s:
            rows = s.execute(
                select(PromptLibrary.prompt_template)
                .where(PromptLibrary.provider == state["provider"])
                .order_by(PromptLibrary.rating.desc())
                .limit(3)
            ).scalars().all()
        few_shot = list(rows) or None
    except Exception as e:  # noqa: BLE001 — few-shot опционален
        logger.warning("engineer_prompts few_shot skipped: {}", e)
        errors = list(state["errors"])
        errors.append(f"few_shot: {e}")
        prompts = engineer_all(brief, state["provider"], None)
        return {"scene_prompts": prompts, "errors": errors}

    prompts = engineer_all(brief, state["provider"], few_shot)
    logger.info("engineer_prompts: {} scenes, few_shot={}", len(prompts), bool(few_shot))
    return {"scene_prompts": prompts}


def persist_storyboard_node(
    state: ProductionState, *, session_factory=get_session,
) -> dict:
    """Пишет валидированную раскадровку в storyboards (status=draft).

    Довесок к B1: закрывает разрыв «где живёт бриф между запусками B1 и B2».
    Graceful: без brief нечего сохранять — пишем в errors, не падаем.

    ``video_provider`` в storyboards — провайдер НЕМЫХ text-to-video сцен
    (veo | seedance) для B2a. Это НЕ ``state["provider"]`` — тот описывает
    провайдера промпт-инжиниринга B1 (grok|kling|nano-banana, см.
    engineer_prompts_node) и не имеет отношения к генерации видео.

    Args:
        state: состояние B1 (brief должен быть заполнен).
        session_factory: фабрика сессии.

    Returns:
        dict с storyboard_id (или None + errors, если brief пуст).
    """
    brief = state["brief"]
    if brief is None:
        errors = list(state["errors"])
        errors.append("persist_storyboard: brief пуст, нечего сохранять")
        logger.warning("persist_storyboard: brief is None")
        return {"storyboard_id": None, "errors": errors}
    sid = save_storyboard(
        session_factory=session_factory, niche=state["niche"],
        topic=state["topic"], plan_id=state["plan_id"],
        video_provider=media_cfg.DEFAULT_VIDEO_PROVIDER,
        subtitles_enabled=state["subtitles_enabled"],
        image_provider=state["image_provider"],
        video_provider_platform=state["video_provider_platform"],
        audio_provider=state["audio_provider"], video_model=state["video_model"],
        brief=brief, scene_prompts=state["scene_prompts"])
    return {"storyboard_id": sid}
