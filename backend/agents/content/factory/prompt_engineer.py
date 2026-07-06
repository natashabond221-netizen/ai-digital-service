"""Детерминированный сборщик provider-специфичного промпта сцены.

Толстый self-contained промпт (паттерн KupkaProd): world + appearance
персонажей сцены verbatim + визуал + движение + план. Continuity-хвост —
только где continuity_from_prev. Few-shot из prompt_library — опционально.
"""
from __future__ import annotations

from backend.agents.content.factory.schemas import Scene, VideoBrief


def _scene_cast_appearances(brief: VideoBrief, scene: Scene) -> list[str]:
    """Возвращает appearance персонажей, чьи роли есть в cast_in_scene сцены.

    Args:
        brief: бриф ролика (в нём каст).
        scene: сцена с ролями cast_in_scene.

    Returns:
        Список строк appearance (только для персонажей этой сцены).
    """
    by_role = {h.role: h for h in brief.cast}
    out: list[str] = []
    for role in scene.cast_in_scene:
        hero = by_role.get(role)
        if hero:
            out.append(f"{role} ({hero.name}): {hero.appearance}")
    return out


def build_scene_prompt(
    brief: VideoBrief, scene: Scene, provider: str,
    few_shot: list[str] | None = None,
) -> str:
    """Собирает provider-специфичный промпт одной сцены.

    Args:
        brief: бриф ролика (world, cast).
        scene: сцена.
        provider: целевой провайдер (grok | kling | nano-banana).
        few_shot: опциональные примеры проверенных промптов из prompt_library.

    Returns:
        Готовый текстовый промпт для видео/картиночной модели.
    """
    parts: list[str] = [f"[{provider}] Сцена {scene.index}."]
    parts.append(f"Мир: {brief.world}. Стиль: {brief.style_preset}.")
    for app in _scene_cast_appearances(brief, scene):
        parts.append(f"Персонаж — {app}")
    parts.append(f"В кадре: {scene.visual_desc}. Движение: {scene.motion}. "
                 f"План: {scene.shot_type}.")
    if scene.continuity_from_prev and scene.index > 0:
        parts.append(f"Кадр продолжается от предыдущей сцены "
                     f"(последний кадр: {brief.scenes[scene.index - 1].last_frame_desc}).")
    if few_shot:
        parts.append("Образцы удачных промптов:\n" + "\n".join(few_shot))
    return "\n".join(parts)


def engineer_all(
    brief: VideoBrief, provider: str, few_shot: list[str] | None = None,
) -> list[dict]:
    """Собирает промпты для всех сцен брифа.

    Args:
        brief: бриф ролика.
        provider: целевой провайдер.
        few_shot: опциональные few-shot примеры.

    Returns:
        Список dict по сценам: index, provider_prompt, is_continuity, cast.
    """
    result: list[dict] = []
    for sc in brief.scenes:
        result.append({
            "index": sc.index,
            "provider_prompt": build_scene_prompt(brief, sc, provider, few_shot),
            "is_continuity": sc.continuity_from_prev,
            "cast": list(sc.cast_in_scene),
        })
    return result
