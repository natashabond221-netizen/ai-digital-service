"""Пресеты ниш для Hunter UI.

Каждый пресет — `key`, `label`, список `okveds` и описание.
Используется в `GET /hunter/niche-presets`. Меняется редко
(добавление новой ниши = 1 PR), поэтому константа в коде, а не БД.

Привязка к niche_routing v10 — см. feedback_pain_mapper_v97_all_niches.md.
"""
from __future__ import annotations

from typing import TypedDict


class NichePreset(TypedDict):
    key: str
    label: str
    okveds: list[str]
    description: str


NICHE_PRESETS: list[NichePreset] = [
    {
        "key": "auto_service",
        "label": "Авто-Сервис (СТО)",
        "okveds": ["45.20"],
        "description": "Техническое обслуживание и ремонт автотранспортных средств",
    },
    {
        "key": "furniture",
        "label": "Мебель",
        "okveds": ["31.0", "31.01", "31.02", "31.09"],
        "description": "Производство мебели",
    },
    {
        "key": "legal",
        "label": "Юристы",
        "okveds": ["69.10"],
        "description": "Деятельность в области права",
    },
    {
        "key": "wholesale",
        "label": "Опт",
        "okveds": ["46.4", "46.6", "46.7"],
        "description": "Оптовая торговля (непродовольственная)",
    },
    {
        "key": "manufacturing",
        "label": "Производство (металл/машины)",
        "okveds": ["25", "28"],
        "description": "Производство металлоизделий и машиностроение",
    },
]


def get_preset(key: str) -> NichePreset | None:
    for p in NICHE_PRESETS:
        if p["key"] == key:
            return p
    return None
