"""Реестр режимов Сценариста: формат = данные, не хардкод логики.

Каждый режим несёт свою драматургическую формулу (для промпта), источник боли/
оффера и дефолты. Добавить режим = добавить запись в MODES.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScriptMode:
    """Один режим сценария.

    Attributes:
        name: идентификатор режима.
        formula: драматургическая формула — вставляется в промпт Сценариста.
        pain_source: откуда берётся боль/оффер ("icp" | "brief" | "none").
        default_aspect: дефолтная ориентация ("9:16" | "16:9" | "1:1").
        has_dialogue: есть ли речь героев (False — клип/инструментал).
        default_duration_sec: ориентир длины ролика.
    """

    name: str
    formula: str
    pain_source: str
    default_aspect: str
    has_dialogue: bool
    default_duration_sec: float


MODES: dict[str, ScriptMode] = {
    "sales_reels": ScriptMode(
        "sales_reels",
        "Формат «закадр-нарратив»: ОДИН закадровый голос-рассказчик ведёт весь ролик. "
        "Боль владельца бизнеса → почему это проблема → как AI-агент её решает → выгода. "
        "НЕ диалог: реплики НЕ распределяй между персонажами, весь текст произносит "
        "рассказчик одной непрерывной мыслью на бит.",
        "icp", "9:16", True, 20.0,
    ),
    "ad_custom": ScriptMode(
        "ad_custom",
        "Реклама продукта заказчика: боль клиента заказчика → оффер продукта → CTA.",
        "brief", "9:16", True, 20.0,
    ),
    "music_clip": ScriptMode(
        "music_clip",
        "Образный видеоряд под музыкальный трек: настроение и ритм ведут. "
        "Биты — визуальные образы под структуру песни (куплет/припев).",
        "none", "9:16", False, 30.0,
    ),
    "promo": ScriptMode(
        "promo",
        "Промо: продукт → его ценность → призыв к действию.",
        "brief", "9:16", True, 25.0,
    ),
    "cartoon": ScriptMode(
        "cartoon",
        "Мультфильм: сюжет с завязкой, развитием и развязкой; арка персонажа.",
        "none", "16:9", True, 45.0,
    ),
    "short_film": ScriptMode(
        "short_film",
        "Короткометражка: многосценный нарратив, арки персонажей, кульминация.",
        "none", "16:9", True, 120.0,
    ),
}


def get_mode(name: str) -> ScriptMode:
    """Возвращает режим по имени.

    Args:
        name: идентификатор режима.

    Returns:
        Запись ScriptMode.

    Raises:
        ValueError: если режим неизвестен (в сообщении — список валидных).
    """
    try:
        return MODES[name]
    except KeyError:
        raise ValueError(
            f"неизвестный режим {name!r}; валидные: {', '.join(sorted(MODES))}"
        )
