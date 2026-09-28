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


class ContestConfig(BaseModel):
    """Конфиг агента-конкурсника.

    Attributes:
        craft: общие правила ремесла для любого праздника.
        by_event: правила, зависящие от повода (корпоратив ≠ свадьба).
        by_venue: правила, зависящие от площадки.
    """

    craft: Craft
    by_event: dict[str, list[str]] = Field(default_factory=dict)
    by_venue: dict[str, list[str]] = Field(default_factory=dict)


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
