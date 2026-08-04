"""Task 5 / 4bis spec §5.4, §6bis — dvukhfaznyy run_hunter i marshrutizatsiya.

Klyuchevoe: short-circuit contact_finder sokhranyaetsya. V batch Apify popadayut
TOL'KO lidy, u kotorykh posle prokhoda 1 email ne nashelsya — inache platim za
to, chto i tak est' (audit B5/M5).

Marshrutizatsiya posle Apify — po nalichiyu SAYTA, a ne email (reshenie Mikhaila):
  sayt est' -> http_probe -> email est' ? DISCOVERED : PHONE_ONLY
  sayta net -> PHONE_ONLY + flag no_site_opportunity
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from backend.agents.hunter import runner
from backend.agents.hunter.contact_finder import ContactSearchResult
from backend.db.models import LeadStage
from backend.sources.apify_places import ApifyBatchOutcome, ApifyPlacesResult, BatchItem


def _result(**kw) -> ApifyPlacesResult:
    base = dict(fetched_at="2026-08-04T00:00:00+00:00", found=True, matched=True,
                match_score=1.0, match_reason="inn_exact")
    base.update(kw)
    return ApifyPlacesResult(**base)


def _pending(inn="5902000001", city="Пермь", website=None):
    """Lid v bufere pending: proshel ICP, no email ne nashelsya."""
    cr = ContactSearchResult(inn=inn, chosen_email=None, skip_reason="no_website",
                             website=website)
    lead = {"inn": inn, "name": "ООО Фиера", "okved": "69.10", "city": city,
            "address": "ул. Ленина, 1", "emails_raw": [], "phones_raw": []}
    return runner.PendingLead(lead=lead, decision=type("D", (), {"passed": True, "reasons": []})(),
                              contact_result=cr)


# ---------------------------------------------------------------- gruppirovka

def test_group_pending_by_city():
    p1, p2, p3 = _pending("1", "Пермь"), _pending("2", "Москва"), _pending("3", "Пермь")
    groups = runner._group_by_city([p1, p2, p3])
    assert set(groups.keys()) == {"Пермь", "Москва"}
    assert len(groups["Пермь"]) == 2


def test_group_pending_without_city_goes_to_own_bucket():
    p = _pending("1", city=None)
    groups = runner._group_by_city([p])
    assert None in groups


def test_batch_item_carries_address_hint():
    items = runner._to_batch_items([_pending("1", "Пермь")])
    assert isinstance(items[0], BatchItem)
    assert items[0].inn == "1"
    assert items[0].address_hint == "ул. Ленина, 1"


# ---------------------------------------------------------------- kill-switch

def test_apify_phase_skipped_when_disabled(monkeypatch):
    """apify_enabled=False -> lookup_batch ne vyzyvaetsya vovse."""
    monkeypatch.setattr(runner.settings, "apify_enabled", False)
    stats = runner.HunterStats()
    mock = AsyncMock()
    with patch.object(runner.apify_places, "lookup_batch", new=mock):
        asyncio.run(runner._run_apify_phase([_pending()], stats, budget=None))
    mock.assert_not_called()
    assert stats.apify_batches == 0


def test_apify_phase_skips_lead_within_ttl(monkeypatch):
    """Uzhe proveryali nedavno -> ne platim snova."""
    monkeypatch.setattr(runner.settings, "apify_enabled", True)
    stats = runner.HunterStats()
    mock = AsyncMock(return_value=ApifyBatchOutcome())
    with patch.object(runner.apify_budget, "is_within_recheck_ttl", return_value=True), \
         patch.object(runner.apify_places, "lookup_batch", new=mock):
        asyncio.run(runner._run_apify_phase([_pending()], stats, budget=None))
    mock.assert_not_called()
    assert stats.apify_skipped_ttl == 1


def test_apify_phase_stops_on_budget(monkeypatch):
    monkeypatch.setattr(runner.settings, "apify_enabled", True)
    stats = runner.HunterStats()
    guard = runner.apify_budget.BudgetGuard()
    mock = AsyncMock(return_value=ApifyBatchOutcome())
    with patch.object(guard, "can_spend", return_value=False), \
         patch.object(runner.apify_budget, "is_within_recheck_ttl", return_value=False), \
         patch.object(runner.apify_places, "lookup_batch", new=mock):
        asyncio.run(runner._run_apify_phase([_pending()], stats, budget=guard))
    mock.assert_not_called()
    assert stats.apify_skipped_budget == 1


def test_apify_phase_counts_telemetry(monkeypatch):
    monkeypatch.setattr(runner.settings, "apify_enabled", True)
    stats = runner.HunterStats()
    outcome = ApifyBatchOutcome(
        results={"5902000001": _result(website="https://fiera.ru",
                                       emails=["info@fiera.ru"], phones=["+7"])},
        run_id="run1", charged_usd=0.05,
    )
    with patch.object(runner.apify_budget, "is_within_recheck_ttl", return_value=False), \
         patch.object(runner.apify_places, "lookup_batch",
                      new=AsyncMock(return_value=outcome)):
        asyncio.run(runner._run_apify_phase([_pending()], stats, budget=None))
    assert stats.apify_batches == 1
    assert stats.apify_lookups == 1
    assert stats.apify_matched == 1
    assert stats.apify_charged_usd == pytest.approx(0.05)


def test_apify_phase_counts_rejected_and_not_found(monkeypatch):
    monkeypatch.setattr(runner.settings, "apify_enabled", True)
    stats = runner.HunterStats()
    outcome = ApifyBatchOutcome(results={
        "1": _result(matched=False, match_reason="rejected_network"),
        "2": _result(found=False, matched=False, match_reason="not_found"),
    })
    pendings = [_pending("1", "Пермь"), _pending("2", "Пермь")]
    with patch.object(runner.apify_budget, "is_within_recheck_ttl", return_value=False), \
         patch.object(runner.apify_places, "lookup_batch",
                      new=AsyncMock(return_value=outcome)):
        asyncio.run(runner._run_apify_phase(pendings, stats, budget=None))
    assert stats.apify_rejected_match == 1
    assert stats.apify_not_found == 1
    assert stats.apify_matched == 0


def test_apify_phase_counts_batch_error(monkeypatch):
    """Otkaz vsego batcha — fail-soft: lidy vsyo ravno doydut do prokhoda 2."""
    monkeypatch.setattr(runner.settings, "apify_enabled", True)
    stats = runner.HunterStats()
    outcome = ApifyBatchOutcome(results={}, batch_error="apify_auth")
    with patch.object(runner.apify_budget, "is_within_recheck_ttl", return_value=False), \
         patch.object(runner.apify_places, "lookup_batch",
                      new=AsyncMock(return_value=outcome)):
        asyncio.run(runner._run_apify_phase([_pending()], stats, budget=None))
    assert stats.apify_errors == 1


# ---------------------------------------------------------------- marshrutizatsiya

def _finalize(pending, *, probe_emails=None):
    stats = runner.HunterStats()
    probe = type("P", (), {"emails": probe_emails or [], "phones": []})()
    with patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert, \
         patch("backend.agents.hunter.runner.http_probe.probe",
               new=AsyncMock(return_value=probe)), \
         patch("backend.agents.hunter.runner.settings.site_reality_enabled", False):
        asyncio.run(runner._finalize_lead(pending, stats, job_id=None,
                                          niche_preset_key=None, on_progress=None))
    return mock_upsert, stats


def test_no_site_goes_to_phone_only_with_opportunity_flag():
    """Sayta net — eto ne brak, a kvalifitsiruyushchiy priznak pod ofer AI-agenta."""
    p = _pending()
    p.apify_result = _result(website=None, phones=["+7 342 200-00-00"],
                             socials={"telegram": "https://t.me/x"})
    mock_upsert, stats = _finalize(p)
    _, kwargs = mock_upsert.call_args
    assert kwargs["target_stage"] == LeadStage.PHONE_ONLY
    blob = kwargs["contact_search_blob"]["sources_results"]["apify_2gis"]
    assert blob["no_site_opportunity"] is True
    assert blob["has_website"] is False
    assert blob["call_script_hint"] == "no_site_ai_agent"
    assert stats.phone_only == 1


def test_site_with_email_goes_to_discovered():
    """Sayt est' i http_probe nashel email -> obychnaya email-voronka."""
    p = _pending()
    p.apify_result = _result(website="https://fiera.ru", phones=["+7"])
    mock_upsert, _ = _finalize(p, probe_emails=["director@fiera.ru"])
    _, kwargs = mock_upsert.call_args
    assert kwargs["target_stage"] == LeadStage.DISCOVERED


def test_site_without_email_goes_to_phone_only_without_opportunity():
    """Sayt est', pochty net — PHONE_ONLY, no ofer «sdelaem sayt» ne k mestu."""
    p = _pending()
    p.apify_result = _result(website="https://fiera.ru", phones=["+7"])
    mock_upsert, stats = _finalize(p, probe_emails=[])
    _, kwargs = mock_upsert.call_args
    assert kwargs["target_stage"] == LeadStage.PHONE_ONLY
    blob = kwargs["contact_search_blob"]["sources_results"]["apify_2gis"]
    assert blob["no_site_opportunity"] is False
    assert blob["has_website"] is True


def test_apify_email_directly_gives_discovered():
    """Email pryamo v kartochke 2GIS — http_probe ne nuzhen."""
    p = _pending()
    p.apify_result = _result(website="https://fiera.ru", emails=["d.ivanov@fiera.ru"])
    mock_upsert, _ = _finalize(p)
    _, kwargs = mock_upsert.call_args
    assert kwargs["target_stage"] == LeadStage.DISCOVERED


def test_no_apify_result_goes_to_dropped():
    """Apify ne pomog — lid sokhranyaem v DROPPED, a ne vybrasyvaem (reshenie 9.4)."""
    p = _pending()
    p.apify_result = None
    mock_upsert, stats = _finalize(p)
    _, kwargs = mock_upsert.call_args
    assert kwargs["target_stage"] == LeadStage.DROPPED
    assert stats.no_email_skipped == 1


def test_unmatched_apify_result_goes_to_dropped():
    p = _pending()
    p.apify_result = _result(matched=False, match_reason="rejected_network")
    mock_upsert, _ = _finalize(p)
    _, kwargs = mock_upsert.call_args
    assert kwargs["target_stage"] == LeadStage.DROPPED


def test_phone_only_lead_keeps_phone_in_row():
    """Telefon dolzhen doekhat' do kolonki leads.phone — inache zvonit' nekuda."""
    p = _pending()
    p.apify_result = _result(website=None, phones=["+7 342 200-00-00"])
    mock_upsert, _ = _finalize(p)
    args, kwargs = mock_upsert.call_args
    lead = kwargs.get("lead") or args[0]
    assert lead["phones_raw"] == [{"value": "+7 342 200-00-00"}]


def test_dropped_written_once_not_twice():
    """Prokhod 1 ne pishet DROPPED — inache dvoynaya zapis' s raznymi stadiyami."""
    cr = ContactSearchResult(inn="5902000001", chosen_email=None, skip_reason="no_website")
    stats = runner.HunterStats()
    with patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=cr)), \
         patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert, \
         patch("backend.agents.hunter.runner.passes_icp",
               return_value=type("D", (), {"passed": True, "reasons": []})()), \
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "5902000001", "name": "ООО Фиера", "okved": "69.10"}):
        pending = asyncio.run(runner._process_one_phase1(
            {"data": {"inn": "5902000001"}}, client=AsyncMock(), thresholds=None,
            stats=stats, enrich=False))
    assert pending is not None
    mock_upsert.assert_not_called()


def test_phase1_finalizes_lead_with_email_immediately():
    """Short-circuit: email nashelsya besplatno -> v pending ne popadaet."""
    cr = ContactSearchResult(inn="5902000002", chosen_email="d@fiera.ru",
                             email_source="dadata", website="https://fiera.ru")
    stats = runner.HunterStats()
    with patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=cr)), \
         patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert, \
         patch("backend.agents.hunter.runner.passes_icp",
               return_value=type("D", (), {"passed": True, "reasons": []})()), \
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner.settings.site_reality_enabled", False), \
         patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "5902000002", "name": "ООО Фиера", "okved": "69.10"}):
        pending = asyncio.run(runner._process_one_phase1(
            {"data": {"inn": "5902000002"}}, client=AsyncMock(), thresholds=None,
            stats=stats, enrich=False))
    assert pending is None
    _, kwargs = mock_upsert.call_args
    assert kwargs["target_stage"] == LeadStage.DISCOVERED
