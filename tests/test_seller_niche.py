"""Sprint 15.x — ниша «Авто-Селлер» (47.91): preset, niche_key_for_okved, ICP-возраст, pain-mapper, briefer, pricing."""
from __future__ import annotations

from backend.agents.hunter.niche_presets import NICHE_PRESETS, niche_key_for_okved


def test_seller_preset_exists():
    keys = {p["key"] for p in NICHE_PRESETS}
    assert "marketplace_seller" in keys
    preset = next(p for p in NICHE_PRESETS if p["key"] == "marketplace_seller")
    assert preset["okveds"] == ["47.91"]


def test_niche_key_for_okved_47_91():
    assert niche_key_for_okved("47.91") == "marketplace_seller"
    assert niche_key_for_okved("47.91.2") == "marketplace_seller"
