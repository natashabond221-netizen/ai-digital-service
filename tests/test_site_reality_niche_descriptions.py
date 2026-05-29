"""Sprint 15: niche_descriptions -- istochnik istiny dlya promtpa Reality Check."""
from __future__ import annotations

import pytest

from backend.agents.hunter.niche_presets import NICHE_PRESETS
from backend.agents.site_reality.niche_descriptions import NICHE_DESCRIPTIONS


def test_niche_descriptions_covers_all_hunter_presets() -> None:
    """Esli preset est' v Hunter, no opisaniya net -- Reality Check upadyot pri vyzove."""
    hunter_keys = {p["key"] for p in NICHE_PRESETS}
    assert hunter_keys <= set(NICHE_DESCRIPTIONS.keys()), (
        f"NICHE_DESCRIPTIONS ne pokryvaet vse Hunter-presety. "
        f"Otsutstvuyut: {hunter_keys - set(NICHE_DESCRIPTIONS.keys())}"
    )


def test_niche_descriptions_are_non_empty_russian() -> None:
    """Strakhovka ot urezannykh opisaniy ("Юристы.") i ot ASCII-only zaglushek."""
    for niche, descr in NICHE_DESCRIPTIONS.items():
        # 80 simvolov -- minimum dlya osmyslennykh 1-2 predlozheniy na russkom.
        assert len(descr) >= 80, f"opisanie '{niche}' slishkom korotkoe ({len(descr)} simv)"
        # Prostoy chek na kirillitsu (ne ASCII-only)
        assert any("а" <= ch <= "я" or ch == "ё" for ch in descr.lower()), (
            f"opisanie '{niche}' ne na russkom"
        )


@pytest.mark.parametrize(
    "niche,keywords",
    [
        # Klyuchevye slova: kazhdoe DOLZHNO fakticheski vstrechat'sya v sootvetstvuyushchem
        # opisanii. Esli pri pravke teksta opisaniya kakoe-to slovo isk'lyucheno --
        # zameni ego zdes', inache "dead keyword" budet prikryvat' realnyy regress.
        ("auto_service", ["сервис", "ремонт", "автомобил", "шиномонтаж"]),
        ("furniture", ["мебел", "произв", "корпусн", "мягк"]),
        ("legal", ["юр", "право", "суд", "договор"]),
        ("wholesale", ["опт", "снабжен", "поставщик", "торгов"]),
        ("manufacturing", ["производ", "цех", "матери", "склад"]),
    ],
)
def test_each_niche_mentions_target_audience(niche: str, keywords: list[str]) -> None:
    descr = NICHE_DESCRIPTIONS[niche].lower()
    found = any(kw.lower() in descr for kw in keywords)
    assert found, f"v opisanii '{niche}' net ni odnogo iz {keywords}"
