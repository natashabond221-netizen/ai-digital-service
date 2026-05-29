"""Sprint 15: final_stage_decision -- chistaya funktsiya vybora stadii lida.

Tabletsa pravil (sm. spec Sprint 15 §2.4):
  1. chosen_email is None -> DROPPED
  2. is_low_quality -> LOW_CONTACT_QUALITY
  3. reality_result is None -> DISCOVERED
  4. reality_result.skip_reason != None -> DISCOVERED
  5. is_matched=False & confidence >= 0.7 -> REALITY_CHECK_FAILED
  6. is_matched=False & confidence < 0.7 -> DISCOVERED
  7. is_matched=True -> DISCOVERED
"""
from __future__ import annotations

from backend.agents.hunter.contact_finder import ContactSearchResult
from backend.agents.hunter.email_classifier import EmailClass
from backend.agents.hunter.runner import final_stage_decision
from backend.agents.site_reality.models import SiteRealityResult
from backend.db.models import LeadStage


def _contact(
    *,
    chosen_email: str | None = "a@example.ru",
    is_low_quality: bool = False,
    website: str | None = "https://example.ru",
) -> ContactSearchResult:
    return ContactSearchResult(
        inn="7707083893",
        chosen_email=chosen_email,
        chosen_class=EmailClass.PERSONAL if chosen_email else None,
        chosen_score=80,
        is_low_quality=is_low_quality,
        is_public_provider=False,
        email_source="dadata" if chosen_email else None,
        website=website,
    )


def _reality(
    *,
    is_matched: bool | None,
    confidence: float,
    network_type: str | None = "hq",
    skip_reason: str | None = None,
) -> SiteRealityResult:
    return SiteRealityResult(
        inn="7707083893",
        site_summary=("X" * 60) if skip_reason is None else None,
        network_type=network_type,
        is_matched=is_matched,
        confidence=confidence,
        branch_of_name=None,
        evidence=[],
        skip_reason=skip_reason,
        elapsed_ms=100,
        prompt_version="v1.0",
    )


def test_rule_1_no_email_drops() -> None:
    stage = final_stage_decision(_contact(chosen_email=None), None)
    assert stage == LeadStage.DROPPED


def test_rule_2_low_quality_quarantines() -> None:
    stage = final_stage_decision(_contact(is_low_quality=True), None)
    assert stage == LeadStage.LOW_CONTACT_QUALITY


def test_rule_3_reality_none_discovers() -> None:
    """Skip-uslovie ili kill-switch -> DISCOVERED."""
    stage = final_stage_decision(_contact(), None)
    assert stage == LeadStage.DISCOVERED


def test_rule_4_reality_skipped_discovers() -> None:
    """Fail-soft: Perplexity upal -> DISCOVERED, ne blokiruem voronku."""
    stage = final_stage_decision(
        _contact(),
        _reality(is_matched=None, confidence=0.0, skip_reason="perplexity_error"),
    )
    assert stage == LeadStage.DISCOVERED


def test_rule_5_mismatch_high_confidence_fails() -> None:
    stage = final_stage_decision(
        _contact(),
        _reality(is_matched=False, confidence=0.85),
    )
    assert stage == LeadStage.REALITY_CHECK_FAILED


def test_rule_5_threshold_exact_07_fails() -> None:
    """Granitsa porogа >= 0.7 vklyuchitel'no."""
    stage = final_stage_decision(
        _contact(),
        _reality(is_matched=False, confidence=0.7),
    )
    assert stage == LeadStage.REALITY_CHECK_FAILED


def test_rule_5_just_below_threshold_discovers() -> None:
    """Zerkalo k _exact_07: 0.699 -> DISCOVERED. Lovit zamenu >= na > i naoborot."""
    stage = final_stage_decision(
        _contact(),
        _reality(is_matched=False, confidence=0.699),
    )
    assert stage == LeadStage.DISCOVERED


def test_rule_6_mismatch_low_confidence_discovers() -> None:
    stage = final_stage_decision(
        _contact(),
        _reality(is_matched=False, confidence=0.5),
    )
    assert stage == LeadStage.DISCOVERED


def test_rule_7_matched_discovers() -> None:
    stage = final_stage_decision(
        _contact(),
        _reality(is_matched=True, confidence=0.9),
    )
    assert stage == LeadStage.DISCOVERED


def test_rule_7_matched_branch_discovers() -> None:
    """Filial'y NE idut v karantin: tselevaya kompaniya, drugoy pitch."""
    stage = final_stage_decision(
        _contact(),
        _reality(is_matched=True, confidence=0.85, network_type="branch"),
    )
    assert stage == LeadStage.DISCOVERED


def test_rule_priority_no_email_beats_everything() -> None:
    """Pravilo 1 srabatyvaet, dazhe esli reality vyglyadit otlichno."""
    stage = final_stage_decision(
        _contact(chosen_email=None),
        _reality(is_matched=True, confidence=0.95),
    )
    assert stage == LeadStage.DROPPED


def test_rule_priority_low_quality_beats_reality() -> None:
    """Esli kontakt info@-uroven', stadia LOW_CONTACT_QUALITY, daze pri matched site."""
    stage = final_stage_decision(
        _contact(is_low_quality=True),
        _reality(is_matched=True, confidence=0.95),
    )
    assert stage == LeadStage.LOW_CONTACT_QUALITY
