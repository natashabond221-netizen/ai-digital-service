"""Загрузка знания о ремесле ведущего из YAML (паттерн consultant/config.py).

Почему знание в конфиге, а не в коде: список «баянов» и правила площадок —
это опыт, который уточняется после каждого разбора с живым ведущим. Правка
YAML не требует программиста и не роняет тесты логики.
"""
from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field

_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config" / "contest"


class Craft(BaseModel):
    """Правила ремесла, которые уезжают в промпт.

    Attributes:
        rules: правила ведения, каждое формулировкой «делай/не делай, потому что».
        banned: запрещённые приёмы-«баяны» — сверяются валидатором по тексту.
        banned_why: объяснение запрета для промпта (модель без «почему»
            обходит запрет синонимом).
    """

    rules: list[str] = Field(default_factory=list)
    banned: list[str] = Field(default_factory=list)
    banned_why: list[str] = Field(default_factory=list)


class Toasts(BaseModel):
    """Правила ремесла для блока поздравлений.

    Отдельно от конкурсов: у тостов своя драматургия (иерархия слова,
    симметрия сторон, лимит на вечер) и свой набор штампов, который с
    конкурсными «баянами» не пересекается.

    Attributes:
        rules: правила ведения блока поздравлений.
        banned: запрещённые штампы — сверяются валидатором по тексту.
        banned_why: объяснение запрета для промпта.
        by_event: правила, зависящие от повода.
    """

    rules: list[str] = Field(default_factory=list)
    banned: list[str] = Field(default_factory=list)
    banned_why: list[str] = Field(default_factory=list)
    by_event: dict[str, list[str]] = Field(default_factory=dict)


class ContestConfig(BaseModel):
    """Конфиг агента-конкурсника и агента поздравлений.

    Attributes:
        craft: общие правила ремесла для любого праздника.
        by_event: правила конкурсов, зависящие от повода.
        by_venue: правила конкурсов, зависящие от площадки.
        toasts: правила блока поздравлений.
    """

    craft: Craft
    by_event: dict[str, list[str]] = Field(default_factory=dict)
    by_venue: dict[str, list[str]] = Field(default_factory=dict)
    toasts: Toasts = Field(default_factory=Toasts)


def load_contest_config(name: str = "craft") -> ContestConfig:
    """Читает YAML со знанием о ремесле и валидирует его.

    Args:
        name: имя файла без .yaml в backend/config/contest/.

    Returns:
        Провалидированный ContestConfig.

    Raises:
        FileNotFoundError: если файла конфига нет.
    """
    path = _CONFIG_DIR / f"{name}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"Конфиг конкурсов не найден: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return ContestConfig(**data)
