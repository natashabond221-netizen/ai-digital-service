"""Sprint 14 — Contact-Enrichment в Hunter.

Часть A: новые поля/методы HunterStats.
Часть B: сигнатура _upsert_lead (target_stage + contact_search_blob).
Часть C: врезка contact_finder в _process_one (DROP / quarantine).
Часть D: DB-level — JSONB-мёрж enrichment в _upsert_lead не затирает чужие ключи.

В проекте нет pytest-asyncio: async вызываем через asyncio.run в sync-тестах.
"""
import asyncio
import inspect
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.agents.hunter import runner
from backend.agents.hunter.icp_filter import FilterDecision
from backend.agents.hunter.runner import HunterStats, _upsert_lead
from backend.agents.hunter.contact_finder import ContactSearchResult
from backend.agents.hunter.email_classifier import EmailClass
from backend.db.models import Lead, LeadStage
from backend.db.session import Base
from tests.conftest import register_sqlite_json_merge


# ---------------------------------------------------------------- Часть A

def test_hunter_stats_has_contact_fields():
    s = HunterStats()
    assert s.no_email_skipped == 0
    assert s.low_contact_quality == 0
    assert isinstance(s.no_email_reasons, dict)
    assert isinstance(s.email_sources, dict)
    assert s.perplexity_calls == 0


def test_hunter_stats_add_no_email_reason():
    s = HunterStats()
    s.add_no_email_reason("no_website")
    s.add_no_email_reason("no_website")
    assert s.no_email_reasons["no_website"] == 2


def test_hunter_stats_add_email_source():
    s = HunterStats()
    s.add_email_source("2gis")
    assert s.email_sources["2gis"] == 1


# ---------------------------------------------------------------- Часть B

def test_upsert_lead_accepts_target_stage_and_blob():
    sig = inspect.signature(runner._upsert_lead)
    assert "target_stage" in sig.parameters
    assert "contact_search_blob" in sig.parameters


# ---------------------------------------------------------------- Часть C

def test_process_one_saves_lead_without_email_as_dropped():
    """Sprint 14 vybrasyval lid bez email vovse (`assert_not_called`).

    Spec 2026-08-04 (reshenie Mikhaila 9.4) eto invertiruet: lid sokhranyaetsya
    v stadii DROPPED, chtoby ego mozhno bylo pereobrabotat' pozzhe, kogda
    kontakty naydutsya. Schetchiki poter' pri etom rabotayut po-prezhnemu.
    """
    cr = ContactSearchResult(inn="6600000099", chosen_email=None, skip_reason="no_website")
    stats = runner.HunterStats()
    with patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=cr)), \
         patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert, \
         patch("backend.agents.hunter.runner.passes_icp") as mock_icp, \
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "6600000099", "name": "OOO Test", "okved": "31.0"}):
        mock_icp.return_value = type("D", (), {"passed": True, "reasons": []})()
        asyncio.run(runner._process_one({"data": {"inn": "6600000099"}},
                                        client=AsyncMock(), thresholds=None, stats=stats,
                                        enrich=False))
    _, kwargs = mock_upsert.call_args
    assert kwargs.get("target_stage") == LeadStage.DROPPED
    assert stats.no_email_skipped == 1
    assert stats.no_email_reasons.get("no_website") == 1


def test_process_one_low_quality_goes_to_quarantine():
    cr = ContactSearchResult(inn="6600000098", chosen_email="info@x.ru",
                             chosen_class=EmailClass.ROLE_COLD, is_low_quality=True,
                             email_source="2gis", website="https://x.ru")
    stats = runner.HunterStats()
    with patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=cr)), \
         patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert, \
         patch("backend.agents.hunter.runner.passes_icp") as mock_icp, \
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "6600000098", "name": "OOO Iks", "okved": "31.0"}):
        mock_icp.return_value = type("D", (), {"passed": True, "reasons": []})()
        asyncio.run(runner._process_one({"data": {"inn": "6600000098"}},
                                        client=AsyncMock(), thresholds=None, stats=stats,
                                        enrich=False))
    _, kwargs = mock_upsert.call_args
    assert kwargs.get("target_stage") == LeadStage.LOW_CONTACT_QUALITY
    assert stats.low_contact_quality == 1


# ---------------------------------------------------------------- Часть D

@pytest.fixture()
def engine_with_schema(monkeypatch):
    """In-memory SQLite с JSONB-мёрж-шимом (как в test_unisender_webhook).

    StaticPool — единое соединение на жизнь engine, чтобы :memory: переживала
    несколько SessionLocal(). register_sqlite_json_merge переписывает `||`
    (Postgres JSONB merge) на _json_merge() — иначе SQLite сделает строковую
    конкатенацию и enrichment-мёрж не отработает.
    """
    from backend.db import session as session_module

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    Session_ = session_module.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    return engine, Session_


def test_upsert_enrichment_merge_preserves_foreign_keys(engine_with_schema):
    """JSONB-мёрж enrichment добавляет contact_search, не затирая чужие ключи."""
    engine, Session_ = engine_with_schema
    with Session_() as db:
        db.add(Lead(
            inn="6600000077",
            name="ООО Тест",
            stage=LeadStage.DISCOVERED,
            is_potential_reseller=False,
            features={},
            enrichment={"akar": {"x": 1}},
            source="hunter:dadata",
            source_run_id=None,
        ))
        db.commit()

    blob = {
        "chosen_email_class": "personal",
        "chosen_email_score": 100,
        "email_source": "2gis",
        "sources_tried": ["dadata", "2gis"],
        "sources_results": {},
    }
    _upsert_lead(
        lead={"inn": "6600000077", "name": "ООО Тест"},
        decision=FilterDecision(passed=True, reasons=[]),
        features={"okved_high_priority": True},
        contact_search_blob=blob,
    )

    with Session_() as db:
        lead = db.get(Lead, "6600000077")
        assert lead.enrichment.get("akar") == {"x": 1}, "старый ключ enrichment затёрся"
        assert lead.enrichment.get("contact_search") == blob, "contact_search не добавлен"
