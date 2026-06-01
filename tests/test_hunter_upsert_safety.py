"""Sprint 13 — селективный UPSERT в Hunter._upsert_lead.

Правила (см. spec docs/superpowers/specs/2026-05-26-hunter-ui-and-db-expansion-design.md):

1. stage перезаписываем только из {DISCOVERED, REJECTED_BY_ICP}.
2. source_run_id перезаписываем только если stage=DISCOVERED AND last_outreach_at IS NULL.
3. phone/email/fio_director — только если новое непустое и старое NULL.
4. last_outreach_at, enrichment, created_at, source — никогда.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.agents.hunter.icp_filter import FilterDecision
from backend.agents.hunter.runner import _upsert_lead
from backend.db.models import HunterJob, Lead, LeadStage
from backend.db.session import Base


@pytest.fixture()
def engine_with_schema(monkeypatch):
    """In-memory SQLite с применёнными моделями + SessionLocal override."""
    from backend.db import session as session_module

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session_ = session_module.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    return engine, Session_


def _hunter_job_row(db: Session) -> uuid.UUID:
    job = HunterJob(
        id=uuid.uuid4(),
        status="done",
        params={"okveds": ["69.10"], "region_kladr": "5900000000000", "count_per_okved": 10, "enrich": True},
        stats={},
    )
    db.add(job)
    db.commit()
    return job.id


def _dadata_lead_payload(inn: str = "5904370029") -> dict:
    """Минимальный lead-dict как из _extract_lead_from_dadata."""
    return {
        "inn": inn,
        "name": "ООО Тест",
        "name_full": "Общество с ограниченной ответственностью «Тест»",
        "ogrn": None,
        "kpp": None,
        "okved": "69.10",
        "okveds_extra": [],
        "branch_type": None,
        "opf_short": "ООО",
        "state_status": "ACTIVE",
        "registration_date_iso": None,
        "region_kladr": "5900000000000",
        "region_name": "Пермский край",
        "city": "Пермь",
        "address": "г. Пермь, ул. Ленина, 1",
        "phones_raw": [{"value": "+7 342 111-11-11"}],
        "emails_raw": [{"value": "info@test.ru"}],
        "revenue_rub": 10_000_000,
        "employees": 5,
        "fio_director": "Иванов Иван Иванович",
    }


def _passed_decision() -> FilterDecision:
    return FilterDecision(passed=True, reasons=[])


def test_upsert_does_not_overwrite_advanced_stage(engine_with_schema):
    """Лид со stage=REPLIED_HOT после повторного Hunter-прогона
    сохраняет stage и оригинальный source_run_id."""
    engine, Session_ = engine_with_schema
    with Session_() as db:
        original_job_id = _hunter_job_row(db)
        new_job_id = _hunter_job_row(db)
        # Лид в продвинутой стадии.
        lead_row = Lead(
            inn="5904370029",
            name="ООО Тест (старое имя)",
            stage=LeadStage.REPLIED_HOT,
            is_potential_reseller=False,
            features={},
            enrichment={"reengagement_log": [{"sent_at": "2026-05-19"}]},
            source="hunter:dadata",
            source_run_id=original_job_id,
            last_outreach_at=datetime(2026, 5, 19, tzinfo=timezone.utc),
        )
        db.add(lead_row)
        db.commit()

    # Повторный прогон.
    _upsert_lead(
        lead=_dadata_lead_payload(),
        decision=_passed_decision(),
        features={"okved_high_priority": True},
        job_id=new_job_id,
    )

    with Session_() as db:
        lead = db.get(Lead, "5904370029")
        assert lead.stage == LeadStage.REPLIED_HOT, "stage не должен откатиться в DISCOVERED"
        assert lead.source_run_id == original_job_id, "source_run_id первого запуска должен сохраниться"
        assert lead.source == "hunter:dadata"
        assert lead.last_outreach_at is not None, "last_outreach_at не должен затереться"
        assert lead.enrichment.get("reengagement_log"), "enrichment не должен затереться"
        # Имя и контакты обновились (свежие данные DaData полезны).
        assert lead.name == "ООО Тест"


def test_upsert_promotes_rejected_to_discovered(engine_with_schema):
    """Если ICP теперь пропускает компанию, ранее отвергнутую — поднимаем stage."""
    engine, Session_ = engine_with_schema
    with Session_() as db:
        new_job_id = _hunter_job_row(db)
        db.add(Lead(
            inn="5904370029",
            name="ООО Тест",
            stage=LeadStage.REJECTED_BY_ICP,
            is_potential_reseller=False,
            features={},
            enrichment={},
            source="hunter:dadata",
            source_run_id=None,
        ))
        db.commit()

    _upsert_lead(
        lead=_dadata_lead_payload(),
        decision=_passed_decision(),
        features={"okved_high_priority": True},
        job_id=new_job_id,
    )

    with Session_() as db:
        lead = db.get(Lead, "5904370029")
        assert lead.stage == LeadStage.DISCOVERED
        assert lead.source_run_id == new_job_id


def test_upsert_attaches_source_run_id_only_for_fresh_discovered(engine_with_schema):
    """source_run_id перезаписываем только если stage=DISCOVERED AND last_outreach_at IS NULL."""
    engine, Session_ = engine_with_schema
    with Session_() as db:
        original_job_id = _hunter_job_row(db)
        new_job_id = _hunter_job_row(db)
        # DISCOVERED, но уже было outreach — это «в работе».
        db.add(Lead(
            inn="5904370029",
            name="ООО Тест",
            stage=LeadStage.DISCOVERED,
            is_potential_reseller=False,
            features={},
            enrichment={},
            source="hunter:dadata",
            source_run_id=original_job_id,
            last_outreach_at=datetime(2026, 5, 19, tzinfo=timezone.utc),
        ))
        db.commit()

    _upsert_lead(
        lead=_dadata_lead_payload(),
        decision=_passed_decision(),
        features={},
        job_id=new_job_id,
    )

    with Session_() as db:
        lead = db.get(Lead, "5904370029")
        assert lead.source_run_id == original_job_id, "source_run_id должен остаться оригинальным"


def test_upsert_does_not_overwrite_contacts_when_already_filled(engine_with_schema):
    """Если phone/email уже заполнены — DaData их не затирает."""
    engine, Session_ = engine_with_schema
    with Session_() as db:
        new_job_id = _hunter_job_row(db)
        db.add(Lead(
            inn="5904370029",
            name="ООО Тест",
            stage=LeadStage.DISCOVERED,
            is_potential_reseller=False,
            features={},
            enrichment={},
            phone="+7 342 999-99-99",
            email="director@test.ru",
            source="hunter:dadata",
            source_run_id=None,
        ))
        db.commit()

    _upsert_lead(
        lead=_dadata_lead_payload(),
        decision=_passed_decision(),
        features={},
        job_id=new_job_id,
    )

    with Session_() as db:
        lead = db.get(Lead, "5904370029")
        assert lead.phone == "+7 342 999-99-99"
        assert lead.email == "director@test.ru"


def test_upsert_fills_contacts_when_were_null(engine_with_schema):
    """Если phone/email были NULL — DaData заполняет."""
    engine, Session_ = engine_with_schema
    with Session_() as db:
        new_job_id = _hunter_job_row(db)
        db.add(Lead(
            inn="5904370029",
            name="ООО Тест",
            stage=LeadStage.DISCOVERED,
            is_potential_reseller=False,
            features={},
            enrichment={},
            phone=None,
            email=None,
            source="manual",
            source_run_id=None,
        ))
        db.commit()

    _upsert_lead(
        lead=_dadata_lead_payload(),
        decision=_passed_decision(),
        features={},
        job_id=new_job_id,
    )

    with Session_() as db:
        lead = db.get(Lead, "5904370029")
        assert lead.phone == "+7 342 111-11-11"
        assert lead.email == "info@test.ru"
        # source остаётся 'manual' (не трогаем при upsert).
        assert lead.source == "manual"


def test_upsert_fills_website_when_was_null(engine_with_schema):
    """Sprint 15.1 — website пишется в БД, если был NULL.

    Техдолг Sprint 14: _upsert_lead игнорировал lead['website'].
    """
    engine, Session_ = engine_with_schema
    with Session_() as db:
        new_job_id = _hunter_job_row(db)
        db.add(Lead(
            inn="5904370029",
            name="ООО Тест",
            stage=LeadStage.DISCOVERED,
            is_potential_reseller=False,
            features={},
            enrichment={},
            website=None,
            source="manual",
            source_run_id=None,
        ))
        db.commit()

    payload = _dadata_lead_payload()
    payload["website"] = "https://fiera.ru"
    _upsert_lead(
        lead=payload,
        decision=_passed_decision(),
        features={},
        job_id=new_job_id,
    )

    with Session_() as db:
        lead = db.get(Lead, "5904370029")
        assert lead.website == "https://fiera.ru"


def test_upsert_does_not_overwrite_website_when_already_filled(engine_with_schema):
    """Если website уже заполнен — повторный прогон (в т.ч. email-fallback) не затирает."""
    engine, Session_ = engine_with_schema
    with Session_() as db:
        new_job_id = _hunter_job_row(db)
        db.add(Lead(
            inn="5904370029",
            name="ООО Тест",
            stage=LeadStage.DISCOVERED,
            is_potential_reseller=False,
            features={},
            enrichment={},
            website="https://real-site.ru",
            source="hunter:dadata",
            source_run_id=None,
        ))
        db.commit()

    payload = _dadata_lead_payload()
    payload["website"] = "https://fiera.ru"  # например, выведено из домена email
    _upsert_lead(
        lead=payload,
        decision=_passed_decision(),
        features={},
        job_id=new_job_id,
    )

    with Session_() as db:
        lead = db.get(Lead, "5904370029")
        assert lead.website == "https://real-site.ru", "настоящий сайт не должен затираться"
