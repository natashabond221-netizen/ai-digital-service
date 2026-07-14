"""Промпты Сценариста: генерация 3 вариантов Script + retry-фидбэк валидатора."""
from __future__ import annotations

from backend.agents.content.factory.mode_registry import get_mode

SCREENWRITER_SYSTEM_PROMPT = (
    "Ты сценарист-драматург коротких видео. Пишешь сценарий по заданной теме и "
    "режиму. Верни СТРОГО JSON-МАССИВ из 3 РАЗНЫХ вариантов сценария (разные углы "
    "подачи одной темы).\n"
    "Каждый объект-Script со ВСЕМИ полями:\n"
    "- mode (строка): режим (дан во вводе, скопируй дословно);\n"
    "- topic (строка): тема (дана во вводе);\n"
    "- logline (строка): одна фраза, о чём ролик;\n"
    "- tone (строка): настроение/тон;\n"
    "- beats: массив из 3+ битов; бит — объект {index (с 0, по порядку), "
    "purpose (роль: завязка/поворот/развязка/припев), action (что происходит), "
    "who (массив ролей в кадре, [] если нет), line (для нарративных режимов — "
    "фрагмент МОНОЛОГА рассказчика ОДНОЙ строкой, НЕ реплика персонажа и НЕ диалог; "
    "для музыкального клипа — фрагмент лирики сцены; ИЛИ null), sung_on_screen (bool: персонаж "
    "поёт в кадре — только для клипа)};\n"
    "- message (строка): финальный посыл;\n"
    "- pain (строка ИЛИ null): боль (заполни для продающих/рекламных режимов);\n"
    "- music_brief (объект ИЛИ null): для музыкального клипа "
    "{suno_prompt (стиль/жанр трека), lyrics (текст песни ИЛИ null), structure};\n"
    "- aspect_ratio (строка): ориентация (дана во вводе, скопируй);\n"
    "- target_duration_sec (число ИЛИ null).\n"
    "Верни ТОЛЬКО JSON-массив из 3 объектов, без пояснений."
)


def build_screenwriter_prompt(
    mode: str, topic: str, aspect_ratio: str, icp_pain: str | None = None,
) -> str:
    """Собирает user-промпт Сценариста.

    Args:
        mode: режим из реестра.
        topic: тема/бриф.
        aspect_ratio: ориентация "9:16"|"16:9"|"1:1".
        icp_pain: боль ниши из ICP (для sales_reels; None — если не задана).

    Returns:
        User-промпт для acomplete.
    """
    m = get_mode(mode)
    pain_block = (
        f"\nБоль ниши (используй как основу pain): {icp_pain}"
        if icp_pain and m.pain_source == "icp"
        else ""
    )
    return (
        f"Режим: {mode}.\n"
        f"Драматургическая формула режима: {m.formula}\n"
        f"Тема/бриф: {topic}.\n"
        f"Ориентация кадра: {aspect_ratio}.\n"
        f"Ориентир длины: ~{m.default_duration_sec:.0f} сек.{pain_block}\n"
        f"Напиши 3 разных варианта сценария по формуле режима. Каждый — свой угол подачи."
    )


def build_script_retry_feedback(errors: list[str]) -> str:
    """Фидбэк для повторной генерации после провала валидации.

    Args:
        errors: ошибки от validate_script.

    Returns:
        Текст с перечнем ошибок и инструкцией исправить.
    """
    bullets = "\n".join(f"- {e}" for e in errors)
    return (
        f"Прошлый ответ не прошёл проверку. Ошибки:\n{bullets}\n"
        f"Исправь и верни корректный JSON-массив из 3 Script."
    )
