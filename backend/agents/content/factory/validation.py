"""Детерминированный валидатор storyboard (инвариант GEST).

LLM решает ЧТО снять, backend проверяет, что РАЗРЕШЕНО — невалидный бриф
отклоняется ДО дорогой генерации, не жжёт кредиты. Ошибки — списком строк,
чтобы Режиссёр мог перегенерировать с фидбэком.
"""
from __future__ import annotations

from backend.agents.content.factory.schemas import ASSISTANT_ROLE, NARRATOR_ROLE, VideoBrief

MAX_SCENES = 8
MAX_TOTAL_SEC = 60.0
MIN_HERO_APPEARANCE = 20
# Видео-сцена немого b-roll = 5с (KIE Kling принимает только 5/10с). TTS-темп
# ~2 слова/сек → реплика длиннее ~10 слов не влезает в 5с, голос+субтитр уезжают
# в следующую сцену/аутро (боевой ролик 2026-07-15). Валидатор рубит до генерации.
MAX_NARRATOR_WORDS = 10


class StoryboardError(ValueError):
    """Бриф не прошёл валидацию (см. .args[0] — список причин)."""


def validate_brief(
    brief: VideoBrief, known_roles: set[str] | None = None, is_music_clip: bool = False,
    is_narrator: bool = False,
) -> list[str]:
    """Проверяет бриф по детерминированным правилам continuity/хронометража.

    Args:
        brief: storyboard-бриф от Режиссёра.
        known_roles: множество валидных ролей каста; если передано — каждая роль сцены обязана в нём быть.
        is_music_clip: режим music_clip — Kling Avatar реально делает липсинк одному
            поющему лицу, поэтому только тут проверяются on_screen-инварианты
            (≤1 on_screen-реплика на сцену, assistant всегда закадром). Для
            остальных режимов (sales_reels и т.п.) весь звук закадровый
            (voice-over) — on_screen на генерацию не влияет, инварианты не нужны.
        is_narrator: формат «закадр-нарратив» (sales_reels) — каждая сцена обязана
            нести ровно одну реплику role==NARRATOR_ROLE, других ролей быть не должно.

    Returns:
        Список человекочитаемых ошибок; пустой список = бриф валиден.
    """
    errors: list[str] = []
    scenes = brief.scenes

    if not (1 <= len(scenes) <= MAX_SCENES):
        errors.append(f"Ожидалось 1..{MAX_SCENES} сцен, получено {len(scenes)}")

    for pos, sc in enumerate(scenes):
        if sc.index != pos:
            errors.append(f"scene index должен идти подряд с 0: позиция {pos} имеет index={sc.index}")
        if sc.continuity_from_prev and pos == 0:
            errors.append("continuity_from_prev запрещён у первой сцены (стыковаться не с чем)")
        if sc.continuity_from_prev and pos > 0 and not scenes[pos - 1].last_frame_desc.strip():
            errors.append(f"сцена {pos}: continuity_from_prev=True, но у предыдущей пустой last_frame_desc")

        if is_music_clip:
            on_screen = [ln for ln in sc.lines if ln.on_screen]
            if len(on_screen) > 1:
                errors.append(
                    f"сцена {pos}: более одной on_screen-реплики ({len(on_screen)}) — "
                    f"Kling Avatar делает липсинк только одному лицу")
            for ln in sc.lines:
                if ln.role == ASSISTANT_ROLE:
                    if ln.on_screen:
                        errors.append(
                            f"сцена {pos}: роль '{ASSISTANT_ROLE}' допустима только "
                            f"закадром (on_screen=False)")
                    continue
                if ln.on_screen and ln.role not in sc.cast_in_scene:
                    errors.append(
                        f"сцена {pos}: on_screen-реплика роли '{ln.role}' отсутствует "
                        f"в cast_in_scene {sc.cast_in_scene}")

        if is_narrator:
            narrator_lines = [ln for ln in sc.lines if ln.role == NARRATOR_ROLE]
            if len(narrator_lines) != 1:
                errors.append(
                    f"сцена {pos}: формат нарратив требует ровно 1 реплику narrator, "
                    f"получено {len(narrator_lines)}")
            non_narrator = [ln for ln in sc.lines if ln.role != NARRATOR_ROLE]
            if non_narrator:
                errors.append(
                    f"сцена {pos}: в нарративе допустима только роль '{NARRATOR_ROLE}', "
                    f"найдены другие: {[ln.role for ln in non_narrator]}")
            for ln in narrator_lines:
                n_words = len(ln.text.split())
                if n_words > MAX_NARRATOR_WORDS:
                    errors.append(
                        f"сцена {pos}: реплика нарратора {n_words} слов > "
                        f"{MAX_NARRATOR_WORDS} — не влезет в 5с видео, голос и субтитр "
                        f"уедут в следующую сцену; сократи фразу")

    total = sum(sc.duration_sec for sc in scenes)
    if total > MAX_TOTAL_SEC:
        errors.append(f"суммарный хронометраж {total:.1f}s превышает лимит {MAX_TOTAL_SEC:.0f}s")

    if len(brief.hero.appearance.strip()) < MIN_HERO_APPEARANCE:
        errors.append(f"hero.appearance слишком короткий (<{MIN_HERO_APPEARANCE} симв.) — будет рассинхрон героя")

    if known_roles is not None:
        for pos, sc in enumerate(scenes):
            for role in sc.cast_in_scene:
                if role not in known_roles:
                    errors.append(f"сцена {pos}: роль '{role}' отсутствует в касте ролика")

    return errors


def assert_valid_brief(brief: VideoBrief) -> None:
    """Бросает StoryboardError, если бриф невалиден.

    Args:
        brief: storyboard-бриф.

    Raises:
        StoryboardError: если validate_brief вернул непустой список.
    """
    errors = validate_brief(brief)
    if errors:
        raise StoryboardError(errors)
