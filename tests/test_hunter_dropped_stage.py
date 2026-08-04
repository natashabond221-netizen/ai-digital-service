"""Task 4 / 4bis spec §6, §6bis — stadii DROPPED i PHONE_ONLY.

Blocker B1 audita: `dropped` popadal v advanced_stages `_upsert_lead`, i lid
nikogda ne vykhodil iz etoy stadii — dazhe kogda Apify nakhodil emu kontakty.
Fitcha blokirovala sama sebya. To zhe verno dlya novoy `phone_only`.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine

from backend.agents.hunter.icp_filter import FilterDecision
from backend.agents.hunter.runner import _check_already_contacted, _upsert_lead
from backend.db.models import HunterJob, Lead, LeadStage
from backend.db.session import Base


@pytest.fixture()
def engine_with_schema(monkeypatch):
    from backend.db import session as session_module

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session_ = session_module.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    return engine, Session_


def _payload(inn: str = "5904370029") -> dict:
    return {"inn": inn, "name": "ООО Тест", "okved": "69.10", "emails_raw": [], "phones_raw": []}


def _passed() -> FilterDecision:
    return FilterDecision(passed=True, reasons=[])


def _seed(Session_, inn: str, stage: LeadStage) -> None:
    with Session_() as db:
        db.add(Lead(inn=inn, name="ООО Тест", stage=stage, is_potential_reseller=False,
                    features={}, enrichment={}, source="hunter:dadata", source_run_id=None))
        db.commit()


# ---------------------------------------------------------------- B1: ne zastrevaet

def test_upsert_lifts_dropped_to_discovered(engine_with_schema):
    """Lid v `dropped` dolzhen podnyat'sya, kogda kontakty nashlis'."""
    _, Session_ = engine_with_schema
    _seed(Session_, "5904370029", LeadStage.DROPPED)

    _upsert_lead(lead=_payload(), decision=_passed(), features={"okved_high_priority": True})

    with Session_() as db:
        assert db.get(Lead, "5904370029").stage == LeadStage.DISCOVERED


def test_upsert_lifts_phone_only_to_discovered(engine_with_schema):
    """PHONE_ONLY — takoy zhe rabochiy karantin, ne tupik."""
    _, Session_ = engine_with_schema
    _seed(Session_, "5904370030", LeadStage.PHONE_ONLY)

    _upsert_lead(lead=_payload("5904370030"), decision=_passed(),
                 features={"okved_high_priority": True})

    with Session_() as db:
        assert db.get(Lead, "5904370030").stage == LeadStage.DISCOVERED


def test_upsert_still_protects_advanced_stages(engine_with_schema):
    """Regressiya: pravka ne dolzhna otkryt' otkat prodvinutykh stadiy."""
    _, Session_ = engine_with_schema
    _seed(Session_, "5904370031", LeadStage.SENT)

    _upsert_lead(lead=_payload("5904370031"), decision=_passed(),
                 features={"okved_high_priority": True})

    with Session_() as db:
        assert db.get(Lead, "5904370031").stage == LeadStage.SENT


def test_upsert_writes_phone_only_stage(engine_with_schema):
    _, Session_ = engine_with_schema
    _upsert_lead(lead=_payload("5904370032"), decision=_passed(), features={},
                 target_stage=LeadStage.PHONE_ONLY)
    with Session_() as db:
        assert db.get(Lead, "5904370032").stage == LeadStage.PHONE_ONLY


# ---------------------------------------------------------------- M6: schetchik ne vryot

def test_already_contacted_false_for_dropped(engine_with_schema):
    """`dropped` — s lidom nikto ne rabotal, v «Uzhe v rabote» emu ne mesto."""
    _, Session_ = engine_with_schema
    _seed(Session_, "5904370033", LeadStage.DROPPED)
    assert _check_already_contacted("5904370033") is False


def test_already_contacted_false_for_phone_only(engine_with_schema):
    _, Session_ = engine_with_schema
    _seed(Session_, "5904370034", LeadStage.PHONE_ONLY)
    assert _check_already_contacted("5904370034") is False


def test_already_contacted_true_for_pitched(engine_with_schema):
    _, Session_ = engine_with_schema
    _seed(Session_, "5904370035", LeadStage.PITCHED)
    assert _check_already_contacted("5904370035") is True


def test_already_contacted_true_when_outreach_sent(engine_with_schema):
    """Dazhe v DROPPED: esli outreach byl — lid v rabote."""
    from datetime import datetime, timezone
    _, Session_ = engine_with_schema
    with Session_() as db:
        db.add(Lead(inn="5904370036", name="ООО Тест", stage=LeadStage.DROPPED,
                    is_potential_reseller=False, features={}, enrichment={},
                    source="hunter:dadata",
                    last_outreach_at=datetime.now(timezone.utc)))
        db.commit()
    assert _check_already_contacted("5904370036") is True


# ---------------------------------------------------------------- enum

def test_lead_stage_has_phone_only():
    assert LeadStage.PHONE_ONLY.value == "phone_only"
