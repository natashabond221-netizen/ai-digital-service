"""Sprint 15: integratsiya Site Reality Check v Hunter _process_one.

Pokryvaet:
  1. niche_key_for_okved — unit-test basic mapping.
  2. Reality propuskaetsya pri site_reality_enabled=False (kill-switch).
  3. Reality propuskaetsya pri website is None.
  4. Reality vyzyvaetsya, lid v DISCOVERED, site_reality_called++.
  5. Reality vernul mismatch + conf>=0.7 -> REALITY_CHECK_FAILED.
  6. Reality vernul branch -> DISCOVERED, branch_detected_count++.

V proekte net pytest-asyncio: async vyzyvayem cherez asyncio.run v sync-testakh.
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from backend.agents.hunter.niche_presets import niche_key_for_okved
from backend.agents.site_reality.models import SiteRealityResult


# ---------------------------------------------------------------- helper
# niche_key_for_okved

def test_niche_key_for_okved_basic_mapping() -> None:
    assert niche_key_for_okved("69.10") == "legal"
    assert niche_key_for_okved("45.20") == "auto_service"
    assert niche_key_for_okved("31.01") == "furniture"
    assert niche_key_for_okved("46.41") == "wholesale"      # nachinaetsya s 46.4
    assert niche_key_for_okved("25.11") == "manufacturing"  # nachinaetsya s 25
    assert niche_key_for_okved("99.99") is None             # ne v NICHE_PRESETS
    assert niche_key_for_okved(None) is None


# ---------------------------------------------------------------- factories

def _good_contact(inn: str = "7707083893", website: str = "https://example.ru"):
    from backend.agents.hunter.contact_finder import ContactSearchResult
    from backend.agents.hunter.email_classifier import EmailClass
    return ContactSearchResult(
        inn=inn,
        chosen_email="director@example.ru",
        chosen_class=EmailClass.PERSONAL,
        is_low_quality=False,
        email_source="dadata",
        website=website,
    )


def _reality_match() -> SiteRealityResult:
    return SiteRealityResult(
        inn="7707083893",
        site_summary="X" * 60,
        network_type="hq",
        is_matched=True,
        confidence=0.9,
        branch_of_name=None,
        evidence=[],
        skip_reason=None,
        elapsed_ms=200,
        prompt_version="v1.0",
    )


def _reality_mismatch(confidence: float = 0.85) -> SiteRealityResult:
    return SiteRealityResult(
        inn="7707083893",
        site_summary="X" * 60,
        network_type="hq",
        is_matched=False,
        confidence=confidence,
        branch_of_name=None,
        evidence=[],
        skip_reason=None,
        elapsed_ms=200,
        prompt_version="v1.0",
    )


def _reality_branch() -> SiteRealityResult:
    return SiteRealityResult(
        inn="7707083893",
        site_summary="X" * 60,
        network_type="branch",
        is_matched=True,
        confidence=0.88,
        branch_of_name="OOO Set",
        evidence=[],
        skip_reason=None,
        elapsed_ms=200,
        prompt_version="v1.0",
    )


def _failed_reality(reason: str = "perplexity_error") -> SiteRealityResult:
    return SiteRealityResult(
        inn="7707083893",
        site_summary=None,
        network_type=None,
        is_matched=None,
        confidence=0.0,
        branch_of_name=None,
        evidence=[],
        skip_reason=reason,
        elapsed_ms=100,
        prompt_version="v1.0",
    )


# ---------------------------------------------------------------- common patches

def _run_process_one(stats, contact_result, *, site_reality_enabled: bool = True,
                     reality_return=None, okved: str = "69.10"):
    """Zapuskayem _process_one s patched dependencies.

    contact_result -- zakreplennyy ContactSearchResult.
    reality_return -- chto vernut iz check_site_reality (None = ne patchirovatsya).
    okved -- OKVED lida (dlya niche_key_for_okved).
    """
    from backend.agents.hunter import runner

    lead_data = {
        "inn": "7707083893",
        "name": "OOO Test",
        "okved": okved,
        "website": contact_result.website,
    }

    icp_pass = type("D", (), {"passed": True, "reasons": []})()

    patches = [
        patch("backend.agents.hunter.runner._extract_lead_from_dadata",
              return_value=lead_data),
        patch("backend.agents.hunter.runner.passes_icp", return_value=icp_pass),
        patch("backend.agents.hunter.runner._check_already_contacted", return_value=False),
        patch("backend.agents.hunter.runner.contact_finder.find_contacts",
              new=AsyncMock(return_value=contact_result)),
        patch("backend.agents.hunter.runner._upsert_lead"),
        patch("backend.agents.hunter.runner.settings.site_reality_enabled",
              new=site_reality_enabled, create=False),
    ]

    if reality_return is not None:
        patches.append(
            patch("backend.agents.hunter.runner.check_site_reality",
                  new=AsyncMock(return_value=reality_return))
        )

    ctx_managers = [p.__enter__() for p in patches]
    try:
        asyncio.run(runner._process_one(
            {"data": {"inn": "7707083893"}},
            client=AsyncMock(), thresholds=None, stats=stats, enrich=False,
        ))
    finally:
        for p, c in zip(reversed(patches), reversed(ctx_managers)):
            p.__exit__(None, None, None)

    return ctx_managers


# ---------------------------------------------------------------- tests

def test_reality_skipped_when_kill_switch_off():
    from backend.agents.hunter.runner import HunterStats
    stats = HunterStats()
    contact = _good_contact(website="https://example.ru")

    with patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "7707083893", "name": "OOO Test", "okved": "69.10"}), \
         patch("backend.agents.hunter.runner.passes_icp",
               return_value=type("D", (), {"passed": True, "reasons": []})()),\
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=contact)), \
         patch("backend.agents.hunter.runner._upsert_lead"), \
         patch("backend.agents.hunter.runner.check_site_reality",
               new=AsyncMock(return_value=_reality_match())) as mock_reality, \
         patch.object(
             __import__("backend.core.settings", fromlist=["settings"]).settings,
             "site_reality_enabled", False
         ):
        asyncio.run(__import__("backend.agents.hunter.runner", fromlist=["_process_one"])
                    ._process_one(
                        {"data": {"inn": "7707083893"}},
                        client=AsyncMock(), thresholds=None, stats=stats, enrich=False,
                    ))

    assert stats.site_reality_called == 0
    mock_reality.assert_not_called()


def test_reality_skipped_when_no_website():
    from backend.agents.hunter.runner import HunterStats
    from backend.agents.hunter.contact_finder import ContactSearchResult
    from backend.agents.hunter.email_classifier import EmailClass
    stats = HunterStats()
    # website=None => should_call_reality=False
    contact = ContactSearchResult(
        inn="7707083893",
        chosen_email="director@example.ru",
        chosen_class=EmailClass.PERSONAL,
        is_low_quality=False,
        email_source="dadata",
        website=None,
    )

    with patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "7707083893", "name": "OOO Test", "okved": "69.10"}), \
         patch("backend.agents.hunter.runner.passes_icp",
               return_value=type("D", (), {"passed": True, "reasons": []})()),\
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=contact)), \
         patch("backend.agents.hunter.runner._upsert_lead"), \
         patch("backend.agents.hunter.runner.check_site_reality",
               new=AsyncMock(return_value=_reality_match())) as mock_reality:
        asyncio.run(__import__("backend.agents.hunter.runner", fromlist=["_process_one"])
                    ._process_one(
                        {"data": {"inn": "7707083893"}},
                        client=AsyncMock(), thresholds=None, stats=stats, enrich=False,
                    ))

    assert stats.site_reality_called == 0
    assert stats.site_reality_skipped == 1  # propusk iz-za website=None
    mock_reality.assert_not_called()


def test_reality_called_and_discovered_on_match():
    """Reality vyzyvaetsya, lid v DISCOVERED, site_reality_called++."""
    from backend.agents.hunter.runner import HunterStats
    stats = HunterStats()
    contact = _good_contact(website="https://example.ru")

    with patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "7707083893", "name": "OOO Test", "okved": "69.10"}), \
         patch("backend.agents.hunter.runner.passes_icp",
               return_value=type("D", (), {"passed": True, "reasons": []})()),\
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=contact)), \
         patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert, \
         patch("backend.agents.hunter.runner.check_site_reality",
               new=AsyncMock(return_value=_reality_match())):
        asyncio.run(__import__("backend.agents.hunter.runner", fromlist=["_process_one"])
                    ._process_one(
                        {"data": {"inn": "7707083893"}},
                        client=AsyncMock(), thresholds=None, stats=stats, enrich=False,
                    ))

    assert stats.site_reality_called == 1
    assert stats.site_reality_succeeded == 1
    assert stats.reality_check_failed_count == 0
    _, kwargs = mock_upsert.call_args
    from backend.db.models import LeadStage
    assert kwargs.get("target_stage") == LeadStage.DISCOVERED
    assert kwargs.get("site_reality_blob") is not None


def test_reality_mismatch_high_conf_goes_to_failed():
    """Mismatch + confidence>=0.7 -> REALITY_CHECK_FAILED."""
    from backend.agents.hunter.runner import HunterStats
    stats = HunterStats()
    contact = _good_contact(website="https://example.ru")

    with patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "7707083893", "name": "OOO Test", "okved": "69.10"}), \
         patch("backend.agents.hunter.runner.passes_icp",
               return_value=type("D", (), {"passed": True, "reasons": []})()),\
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=contact)), \
         patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert, \
         patch("backend.agents.hunter.runner.check_site_reality",
               new=AsyncMock(return_value=_reality_mismatch(confidence=0.85))):
        asyncio.run(__import__("backend.agents.hunter.runner", fromlist=["_process_one"])
                    ._process_one(
                        {"data": {"inn": "7707083893"}},
                        client=AsyncMock(), thresholds=None, stats=stats, enrich=False,
                    ))

    assert stats.reality_check_failed_count == 1
    _, kwargs = mock_upsert.call_args
    from backend.db.models import LeadStage
    assert kwargs.get("target_stage") == LeadStage.REALITY_CHECK_FAILED


def test_reality_branch_goes_to_discovered_and_increments_counter():
    """Branch -> DISCOVERED, branch_detected_count++."""
    from backend.agents.hunter.runner import HunterStats
    stats = HunterStats()
    contact = _good_contact(website="https://example.ru")

    with patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "7707083893", "name": "OOO Test", "okved": "69.10"}), \
         patch("backend.agents.hunter.runner.passes_icp",
               return_value=type("D", (), {"passed": True, "reasons": []})()),\
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=contact)), \
         patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert, \
         patch("backend.agents.hunter.runner.check_site_reality",
               new=AsyncMock(return_value=_reality_branch())):
        asyncio.run(__import__("backend.agents.hunter.runner", fromlist=["_process_one"])
                    ._process_one(
                        {"data": {"inn": "7707083893"}},
                        client=AsyncMock(), thresholds=None, stats=stats, enrich=False,
                    ))

    assert stats.branch_detected_count == 1
    assert stats.reality_check_failed_count == 0
    _, kwargs = mock_upsert.call_args
    from backend.db.models import LeadStage
    assert kwargs.get("target_stage") == LeadStage.DISCOVERED


def test_reality_perplexity_error_falls_through_to_discovered():
    """Fail-soft kontrakt: Perplexity upal -> SiteRealityResult so skip_reason,
    stadia DISCOVERED (rule 4 v final_stage_decision), site_reality_failed++.

    Voronka NE blokiruetsya iz-za LLM-sboya -- eto klyuchevoy invariant Sprint 15.
    """
    from backend.agents.hunter.runner import HunterStats
    stats = HunterStats()
    contact = _good_contact(website="https://example.ru")

    with patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "7707083893", "name": "OOO Test", "okved": "69.10"}), \
         patch("backend.agents.hunter.runner.passes_icp",
               return_value=type("D", (), {"passed": True, "reasons": []})()), \
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=contact)), \
         patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert, \
         patch("backend.agents.hunter.runner.check_site_reality",
               new=AsyncMock(return_value=_failed_reality(reason="perplexity_error"))):
        asyncio.run(__import__("backend.agents.hunter.runner", fromlist=["_process_one"])
                    ._process_one(
                        {"data": {"inn": "7707083893"}},
                        client=AsyncMock(), thresholds=None, stats=stats, enrich=False,
                    ))

    # Vyzov byl, no LLM upal -- failed++, ne succeeded.
    assert stats.site_reality_called == 1
    assert stats.site_reality_failed == 1
    assert stats.site_reality_succeeded == 0
    assert stats.reality_check_failed_count == 0  # NE v karantin -- fail-soft v DISCOVERED
    _, kwargs = mock_upsert.call_args
    from backend.db.models import LeadStage
    assert kwargs.get("target_stage") == LeadStage.DISCOVERED
    # Blob s skip_reason vsё ravno popadaet v enrichment (dlya Inbox-aydita).
    assert kwargs.get("site_reality_blob") is not None
    assert kwargs.get("site_reality_blob")["skip_reason"] == "perplexity_error"


# ---------------------------------------------------------------- Sprint 15.1
# email-domain fallback для website

def test_website_fallback_from_corporate_email_when_no_site():
    """contact_finder не нашёл сайт, но email корпоративный ->
    website выводится из домена и попадает в _upsert_lead."""
    from backend.agents.hunter.runner import HunterStats
    from backend.agents.hunter.contact_finder import ContactSearchResult
    from backend.agents.hunter.email_classifier import EmailClass
    stats = HunterStats()
    contact = ContactSearchResult(
        inn="7707083893",
        chosen_email="ekbsales@fiera.ru",
        chosen_class=EmailClass.ROLE_WARM,
        is_low_quality=False,
        email_source="dadata",
        website=None,
    )

    with patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "7707083893", "name": "OOO Test", "okved": "69.10", "website": None}), \
         patch("backend.agents.hunter.runner.passes_icp",
               return_value=type("D", (), {"passed": True, "reasons": []})()), \
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=contact)), \
         patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert, \
         patch("backend.agents.hunter.runner.check_site_reality",
               new=AsyncMock(return_value=_reality_match())) as mock_reality:
        asyncio.run(__import__("backend.agents.hunter.runner", fromlist=["_process_one"])
                    ._process_one(
                        {"data": {"inn": "7707083893"}},
                        client=AsyncMock(), thresholds=None, stats=stats, enrich=False,
                    ))

    # website выведен из email и долетел до upsert.
    lead_arg = mock_upsert.call_args[0][0]
    assert lead_arg["website"] == "https://fiera.ru"
    # Reality НЕ запускается: fallback-домен живьём не проверяли (Reality читает contact_result.website).
    mock_reality.assert_not_called()


def test_no_website_fallback_for_freemail_email():
    """Если email на freemail-домене — website НЕ выводим (это личная почта)."""
    from backend.agents.hunter.runner import HunterStats
    from backend.agents.hunter.contact_finder import ContactSearchResult
    from backend.agents.hunter.email_classifier import EmailClass
    stats = HunterStats()
    contact = ContactSearchResult(
        inn="7707083893",
        chosen_email="ivanov@mail.ru",
        chosen_class=EmailClass.PERSONAL,
        is_low_quality=False,
        email_source="dadata",
        website=None,
    )

    with patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "7707083893", "name": "OOO Test", "okved": "69.10", "website": None}), \
         patch("backend.agents.hunter.runner.passes_icp",
               return_value=type("D", (), {"passed": True, "reasons": []})()), \
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=contact)), \
         patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert, \
         patch("backend.agents.hunter.runner.check_site_reality",
               new=AsyncMock(return_value=_reality_match())):
        asyncio.run(__import__("backend.agents.hunter.runner", fromlist=["_process_one"])
                    ._process_one(
                        {"data": {"inn": "7707083893"}},
                        client=AsyncMock(), thresholds=None, stats=stats, enrich=False,
                    ))

    lead_arg = mock_upsert.call_args[0][0]
    assert lead_arg.get("website") is None
