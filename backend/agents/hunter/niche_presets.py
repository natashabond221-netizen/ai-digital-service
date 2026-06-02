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
    {
        "key": "marketplace_seller",
        "label": "Селлеры маркетплейсов",
        "okveds": ["47.91"],
        "description": "Розничная торговля через интернет (Wildberries, Ozon и др.)",
    },
]


def get_preset(key: str) -> NichePreset | None:
    for p in NICHE_PRESETS:
        if p["key"] == key:
            return p
    return None


def niche_key_for_okved(okved: str | None) -> str | None:
    """Vernut' klyuch preseta po OKVEDu lida.

    Pri sovpadenii OKVEDa s nachalom okveds[*] preseta -- vozvrashchaem key.
    None esli ne podkhodit ni odin preset (Site Reality Check propuskayetsya).

    Args:
        okved: Osnovnoy OKVED lida (naprimer "69.10", "45.20").

    Returns:
        Klyuch preseta (naprimer "legal") ili None.

    Examples:
        >>> niche_key_for_okved("69.10")
        'legal'
        >>> niche_key_for_okved("25.11")
        'manufacturing'
        >>> niche_key_for_okved("99.99")
        None
    """
    if not okved:
        return None
    for p in NICHE_PRESETS:
        for prefix in p["okveds"]:
            if okved == prefix:
                return p["key"]
            # Podderzka iyerarkhii OKVEDov:
            # "25" -> "25.11" (cherez tochku), "46.4" -> "46.41" (priamoe prodolzhenie).
            # NB: digit-prodolzhenie razresheno tol'ko esli v prefixe uzhe est'
            # tochka -- inache "25" + "1" = "251" lozhno matchitsya na "manufacturing".
            if okved.startswith(prefix) and len(okved) > len(prefix):
                next_char = okved[len(prefix)]
                has_dot_in_prefix = "." in prefix
                if next_char == "." or (next_char.isdigit() and has_dot_in_prefix):
                    return p["key"]
    return None
