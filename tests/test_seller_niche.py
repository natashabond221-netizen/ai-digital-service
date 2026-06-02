"""Sprint 15.x — ниша «Авто-Селлер» (47.91): preset, niche_key_for_okved, ICP-возраст, pain-mapper, briefer, pricing.

Task 9 (feat/marketplace-seller-niche): webhook whitelist — "seller" должен проходить
валидацию в _extract_submission (ROI-webhook) и _extract_audit_submission (Audit-webhook),
а не занулять niche_type.
"""
from __future__ import annotations

from backend.agents.hunter.niche_presets import NICHE_PRESETS, niche_key_for_okved
from backend.agents.hunter.icp_filter import passes_icp, IcpThresholds


# ============================================================
# Task 9: whitelist "seller" в обоих парсерах payload
# ============================================================


def _make_roi_data(niche: str) -> dict:
    """Минимальный payload ROI-формы с заданной нишей."""
    return {
        "inn": "1234567890",
        "type": niche,
        "submitted_at": "2026-06-02T10:00:00+00:00",
    }


def _make_audit_data(niche: str) -> dict:
    """Минимальный payload Audit-формы с заданной нишей."""
    return {
        "utm_inn": "1234567890",
        "type": niche,
        "submitted_at": "2026-06-02T10:00:00+00:00",
    }


def test_extract_submission_seller_not_nulled():
    """_extract_submission: niche_type='seller' должен оставаться 'seller', не None.

    До фикса Task 9 whitelist не содержал 'seller' → niche_type обнулялся.
    """
    from backend.api.webhooks import _extract_submission

    result = _extract_submission(_make_roi_data("seller"))
    assert result["niche_type"] == "seller", (
        f"Ожидали niche_type='seller', получили {result['niche_type']!r}. "
        "Добавь 'seller' в whitelist _extract_submission (~строка 116 webhooks.py)."
    )


def test_extract_audit_submission_seller_not_nulled():
    """_extract_audit_submission: niche_type='seller' должен оставаться 'seller', не None.

    До фикса Task 9 whitelist не содержал 'seller' → niche_type обнулялся,
    затем Audit-webhook возвращал 403 (niche_type обязателен для подписи).
    """
    from backend.api.webhooks import _extract_audit_submission

    inn, submitted_at, raw_answers, niche_type = _extract_audit_submission(
        _make_audit_data("seller")
    )
    assert niche_type == "seller", (
        f"Ожидали niche_type='seller', получили {niche_type!r}. "
        "Добавь 'seller' в whitelist _extract_audit_submission (~строка 640 webhooks.py)."
    )


def test_extract_submission_existing_niches_unaffected():
    """Регресс: существующие ниши всё ещё проходят whitelist без изменений."""
    from backend.api.webhooks import _extract_submission

    for niche in ("manufacturing", "legal", "wholesale", "services"):
        result = _extract_submission(_make_roi_data(niche))
        assert result["niche_type"] == niche, f"Ниша {niche!r} неожиданно занулилась"


def test_extract_audit_submission_existing_niches_unaffected():
    """Регресс: существующие ниши в Audit-webhook всё ещё проходят без изменений."""
    from backend.api.webhooks import _extract_audit_submission

    for niche in ("manufacturing", "legal", "wholesale", "services"):
        _, _, _, niche_type = _extract_audit_submission(_make_audit_data(niche))
        assert niche_type == niche, f"Ниша {niche!r} неожиданно занулилась в audit"


def test_extract_submission_garbage_niche_still_nulled():
    """Мусорные типы ниш по-прежнему зануляются (whitelist продолжает работать)."""
    from backend.api.webhooks import _extract_submission

    result = _extract_submission(_make_roi_data("хакер"))
    assert result["niche_type"] is None


def test_seller_preset_exists():
    keys = {p["key"] for p in NICHE_PRESETS}
    assert "marketplace_seller" in keys
    preset = next(p for p in NICHE_PRESETS if p["key"] == "marketplace_seller")
    assert preset["okveds"] == ["47.91"]


def test_niche_key_for_okved_47_91():
    assert niche_key_for_okved("47.91") == "marketplace_seller"
    assert niche_key_for_okved("47.91.2") == "marketplace_seller"


def _seller_lead(reg_iso: str) -> dict:
    return {
        "inn": "1234567890", "name": "ООО Селлер",
        "state_status": "ACTIVE", "okved": "47.91.2",
        "registration_date_iso": reg_iso,
        "revenue_rub": None, "employees": None,
    }


def test_seller_passes_at_1_5_years():
    # ~1.5 года на 2026-06-02: для seller (порог 1) проходит, для дефолта (2) — нет
    lead = _seller_lead("2024-12-01")
    assert passes_icp(lead, IcpThresholds(), niche_preset_key="marketplace_seller").passed is True
    assert passes_icp(lead, IcpThresholds()).passed is False


def test_seller_rejected_under_1_year():
    # ~0.5 года: даже для seller отсекается
    lead = _seller_lead("2025-12-01")
    assert passes_icp(lead, IcpThresholds(), niche_preset_key="marketplace_seller").passed is False


def test_process_one_passes_niche_key_to_icp():
    """_process_one должен пробросить niche_preset_key в passes_icp."""
    import asyncio
    from unittest.mock import AsyncMock, patch
    from backend.agents.hunter import runner
    from backend.agents.hunter.runner import HunterStats
    from backend.agents.hunter.icp_filter import FilterDecision

    lead = {"inn": "1234567890", "name": "ООО Селлер", "okved": "47.91.2",
            "state_status": "ACTIVE", "registration_date_iso": "2024-12-01",
            "revenue_rub": None, "employees": None}

    captured = {}
    def fake_passes_icp(l, thresholds=None, niche_preset_key=None):
        captured["niche_preset_key"] = niche_preset_key
        return FilterDecision.reject("stub")  # reject → ранний выход, contact_finder не зовём

    with patch("backend.agents.hunter.runner._extract_lead_from_dadata", return_value=lead), \
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner.passes_icp", side_effect=fake_passes_icp), \
         patch("backend.agents.hunter.runner._upsert_lead"):
        asyncio.run(runner._process_one(
            {"data": {"inn": "1234567890"}}, client=AsyncMock(), thresholds=None,
            stats=HunterStats(), enrich=False, niche_preset_key="marketplace_seller",
        ))

    assert captured["niche_preset_key"] == "marketplace_seller"


def test_pain_mapper_seller_dicts():
    from backend.agents.pain_mapper.prompts import (
        NICHE_INTRO, NICHE_PAIN_HINT, NICHE_PRODUCT_DESC,
        PACKAGE_TO_TYPE, NICHE_QUESTIONS,
    )
    assert PACKAGE_TO_TYPE["Авто-Селлер"] == "seller"
    assert "Авто-Селлер" in NICHE_INTRO
    assert "Авто-Селлер" in NICHE_PAIN_HINT
    assert "Авто-Селлер" in NICHE_PRODUCT_DESC
    assert "seller" in NICHE_QUESTIONS
    assert len(NICHE_QUESTIONS["seller"]) >= 4
    assert "Wildberries" in NICHE_INTRO["Авто-Селлер"] or "Ozon" in NICHE_INTRO["Авто-Селлер"]


def test_briefer_seller_hot_when_no_monitoring():
    from backend.agents.briefer.runner import calculate_score, NICHE_SELLER
    answers = {
        "qsl1_marketplaces": "несколько", "qsl2_card_count": "500",
        "qsl3_price_check": "никак", "qsl4_lost_positions": "ежедневно",
        "qsl5_revenue_mp": "3000000",
    }
    res = calculate_score(answers, niche_type=NICHE_SELLER)
    assert res["recommended_package"] == "Авто-Селлер"
    hot_score = res["score"]

    cold = calculate_score({
        "qsl1_marketplaces": "Wildberries", "qsl2_card_count": "10",
        "qsl3_price_check": "через сервис", "qsl4_lost_positions": "не отслеживаю",
        "qsl5_revenue_mp": "200000",
    }, niche_type=NICHE_SELLER)
    assert cold["recommended_package"] == "Авто-Селлер"
    # острая боль даёт больший балл, чем слабая
    assert hot_score > cold["score"]


def test_pricing_has_seller_package():
    import yaml
    import pathlib
    p = pathlib.Path(__file__).resolve().parent.parent / "backend" / "config" / "pricing.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert "Авто-Селлер" in data["packages"]
    pkg = data["packages"]["Авто-Селлер"]
    assert pkg["base_price"] == 250000
    assert pkg["duration_weeks"] == 6
