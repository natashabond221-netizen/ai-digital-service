"""Sprint 15: kontrakt SiteRealityResult i Pydantic-raw."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.agents.site_reality.models import (
    SiteRealityResult,
    _RealityRaw,
)


def test_site_reality_result_to_enrichment_dict_happy_path() -> None:
    res = SiteRealityResult(
        inn="7707083893",
        site_summary="Юридические услуги для бизнеса в Москве",
        network_type="hq",
        is_matched=True,
        confidence=0.85,
        branch_of_name=None,
        evidence=["Юр. сопровождение бизнеса"],
        skip_reason=None,
        elapsed_ms=1234,
        prompt_version="v1.0",
    )
    d = res.to_enrichment_dict()
    assert d["site_summary"] == "Юридические услуги для бизнеса в Москве"
    assert d["network_type"] == "hq"
    assert d["is_matched"] is True
    assert d["confidence"] == 0.85
    assert d["evidence"] == ["Юр. сопровождение бизнеса"]
    assert d["skip_reason"] is None
    assert d["prompt_version"] == "v1.0"
    # inn ne idyot v enrichment-blok (on uzhe v Lead.inn)
    assert "inn" not in d


def test_site_reality_result_skipped_no_website() -> None:
    res = SiteRealityResult(
        inn="7707083893",
        site_summary=None,
        network_type=None,
        is_matched=None,
        confidence=0.0,
        branch_of_name=None,
        evidence=[],
        skip_reason="no_website",
        elapsed_ms=0,
        prompt_version="v1.0",
    )
    d = res.to_enrichment_dict()
    assert d["skip_reason"] == "no_website"
    assert d["site_summary"] is None
    assert d["evidence"] == []


def test_reality_raw_accepts_valid_json() -> None:
    raw = _RealityRaw.model_validate(
        {
            "site_summary": "Юристы и адвокаты в Москве",
            "network_type": "hq",
            "branch_of_name": None,
            "is_matched": True,
            "confidence": 0.9,
            "evidence": ["Цитата с сайта"],
        }
    )
    assert raw.network_type == "hq"
    assert raw.confidence == 0.9


def test_reality_raw_rejects_invalid_network_type() -> None:
    with pytest.raises(ValidationError):
        _RealityRaw.model_validate(
            {
                "site_summary": "X" * 50,
                "network_type": "branch_office",  # ne v enume
                "is_matched": False,
                "confidence": 0.5,
            }
        )


def test_reality_raw_rejects_confidence_out_of_range() -> None:
    with pytest.raises(ValidationError):
        _RealityRaw.model_validate(
            {
                "site_summary": "X" * 50,
                "network_type": "hq",
                "is_matched": True,
                "confidence": 1.5,
            }
        )


def test_reality_raw_caps_evidence_to_three() -> None:
    with pytest.raises(ValidationError):
        _RealityRaw.model_validate(
            {
                "site_summary": "X" * 50,
                "network_type": "hq",
                "is_matched": True,
                "confidence": 0.8,
                "evidence": ["a", "b", "c", "d"],
            }
        )


def test_site_reality_result_invariant_unknown_requires_skip_reason() -> None:
    """is_matched=None DOLZHEN paritsya so skip_reason -- inache final_stage_decision
    ne razlichit "skip" i "neponyatnyy otvet"."""
    with pytest.raises(ValueError, match="skip_reason"):
        SiteRealityResult(
            inn="7707083893",
            site_summary=None,
            network_type=None,
            is_matched=None,
            confidence=0.0,
            branch_of_name=None,
            evidence=[],
            skip_reason=None,  # narushenie invarianta
            elapsed_ms=0,
            prompt_version="v1.0",
        )


def test_site_reality_result_invariant_empty_summary_skip_is_ok() -> None:
    """is_matched=None + skip_reason='empty_summary' + confidence=0.0 -- validnoe sostoyanie."""
    res = SiteRealityResult(
        inn="7707083893",
        site_summary="Сайт в разработке",
        network_type="independent",
        is_matched=None,
        confidence=0.0,
        branch_of_name=None,
        evidence=[],
        skip_reason="empty_summary",
        elapsed_ms=500,
        prompt_version="v1.0",
    )
    assert res.is_matched is None
    assert res.skip_reason == "empty_summary"
