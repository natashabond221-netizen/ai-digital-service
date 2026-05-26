# Hunter UI + расширение БД — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Дать оператору запускать Hunter из Streamlit с прогрессом и историей, добавить читаемое гео и атрибуцию запуска в `leads`, защитить воронку от регресса при повторных Hunter-прогонах.

**Architecture:** FastAPI `POST /hunter/run` ставит запись в новую таблицу `hunter_jobs` и запускает `BackgroundTasks`; Hunter из CLI и из API делят общий код, callback батчит прогресс (10 лидов / 5с) в БД с обновлением `last_seen_at`. Lifespan-handler санирует зависшие `running`-job'ы при старте FastAPI. Streamlit показывает таб «Hunter» с пресетами ниш, dropdown регионов и прогрессом через нативный `@st.fragment(run_every="2s")`. UPSERT в `_upsert_lead` асимметричный — продвинутые стадии воронки и оригинальный `source_run_id` не затираются.

**Tech Stack:** FastAPI, SQLAlchemy 2.x, Alembic, PostgreSQL, Pydantic v2, Streamlit ≥1.37 (нативный `st.fragment`), `pytest`.

**Spec:** `docs/superpowers/specs/2026-05-26-hunter-ui-and-db-expansion-design.md`

---

## Task 1: Миграция БД — hunter_jobs, regions (+seed 85), новые поля в leads

**Files:**
- Create: `alembic/versions/20260526_1000_sprint13_hunter_jobs_and_geo.py`

- [ ] **Step 1: Создать файл миграции**

Создать `alembic/versions/20260526_1000_sprint13_hunter_jobs_and_geo.py` со следующим содержимым:

```python
"""sprint 13 hunter ui: hunter_jobs + regions + leads geo/source

Revision ID: 20260526_1000
Revises: 20260525_1200
Create Date: 2026-05-26 10:00:00 UTC

Sprint 13 — Hunter UI + расширение БД.

- hunter_jobs: история запусков Hunter с прогрессом и heartbeat.
- regions: справочник KLADR → name (85 субъектов РФ).
- leads.region_name, leads.city: читаемое гео.
- leads.source, leads.source_run_id: откуда пришёл лид + ссылка на запуск.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260526_1000"
down_revision: Union[str, None] = "20260525_1200"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# 85 субъектов РФ из справочника КЛАДР.
# Формат kladr_id: 2-значный код субъекта + 11 нулей.
REGIONS_SEED: list[tuple[str, str, str]] = [
    ("0100000000000", "Республика Адыгея", "ЮФО"),
    ("0200000000000", "Республика Башкортостан", "ПФО"),
    ("0300000000000", "Республика Бурятия", "ДФО"),
    ("0400000000000", "Республика Алтай", "СФО"),
    ("0500000000000", "Республика Дагестан", "СКФО"),
    ("0600000000000", "Республика Ингушетия", "СКФО"),
    ("0700000000000", "Кабардино-Балкарская Республика", "СКФО"),
    ("0800000000000", "Республика Калмыкия", "ЮФО"),
    ("0900000000000", "Карачаево-Черкесская Республика", "СКФО"),
    ("1000000000000", "Республика Карелия", "СЗФО"),
    ("1100000000000", "Республика Коми", "СЗФО"),
    ("1200000000000", "Республика Марий Эл", "ПФО"),
    ("1300000000000", "Республика Мордовия", "ПФО"),
    ("1400000000000", "Республика Саха (Якутия)", "ДФО"),
    ("1500000000000", "Республика Северная Осетия — Алания", "СКФО"),
    ("1600000000000", "Республика Татарстан", "ПФО"),
    ("1700000000000", "Республика Тыва", "СФО"),
    ("1800000000000", "Удмуртская Республика", "ПФО"),
    ("1900000000000", "Республика Хакасия", "СФО"),
    ("2000000000000", "Чеченская Республика", "СКФО"),
    ("2100000000000", "Чувашская Республика", "ПФО"),
    ("2200000000000", "Алтайский край", "СФО"),
    ("2300000000000", "Краснодарский край", "ЮФО"),
    ("2400000000000", "Красноярский край", "СФО"),
    ("2500000000000", "Приморский край", "ДФО"),
    ("2600000000000", "Ставропольский край", "СКФО"),
    ("2700000000000", "Хабаровский край", "ДФО"),
    ("2800000000000", "Амурская область", "ДФО"),
    ("2900000000000", "Архангельская область", "СЗФО"),
    ("3000000000000", "Астраханская область", "ЮФО"),
    ("3100000000000", "Белгородская область", "ЦФО"),
    ("3200000000000", "Брянская область", "ЦФО"),
    ("3300000000000", "Владимирская область", "ЦФО"),
    ("3400000000000", "Волгоградская область", "ЮФО"),
    ("3500000000000", "Вологодская область", "СЗФО"),
    ("3600000000000", "Воронежская область", "ЦФО"),
    ("3700000000000", "Ивановская область", "ЦФО"),
    ("3800000000000", "Иркутская область", "СФО"),
    ("3900000000000", "Калининградская область", "СЗФО"),
    ("4000000000000", "Калужская область", "ЦФО"),
    ("4100000000000", "Камчатский край", "ДФО"),
    ("4200000000000", "Кемеровская область", "СФО"),
    ("4300000000000", "Кировская область", "ПФО"),
    ("4400000000000", "Костромская область", "ЦФО"),
    ("4500000000000", "Курганская область", "УФО"),
    ("4600000000000", "Курская область", "ЦФО"),
    ("4700000000000", "Ленинградская область", "СЗФО"),
    ("4800000000000", "Липецкая область", "ЦФО"),
    ("4900000000000", "Магаданская область", "ДФО"),
    ("5000000000000", "Московская область", "ЦФО"),
    ("5100000000000", "Мурманская область", "СЗФО"),
    ("5200000000000", "Нижегородская область", "ПФО"),
    ("5300000000000", "Новгородская область", "СЗФО"),
    ("5400000000000", "Новосибирская область", "СФО"),
    ("5500000000000", "Омская область", "СФО"),
    ("5600000000000", "Оренбургская область", "ПФО"),
    ("5700000000000", "Орловская область", "ЦФО"),
    ("5800000000000", "Пензенская область", "ПФО"),
    ("5900000000000", "Пермский край", "ПФО"),
    ("6000000000000", "Псковская область", "СЗФО"),
    ("6100000000000", "Ростовская область", "ЮФО"),
    ("6200000000000", "Рязанская область", "ЦФО"),
    ("6300000000000", "Самарская область", "ПФО"),
    ("6400000000000", "Саратовская область", "ПФО"),
    ("6500000000000", "Сахалинская область", "ДФО"),
    ("6600000000000", "Свердловская область", "УФО"),
    ("6700000000000", "Смоленская область", "ЦФО"),
    ("6800000000000", "Тамбовская область", "ЦФО"),
    ("6900000000000", "Тверская область", "ЦФО"),
    ("7000000000000", "Томская область", "СФО"),
    ("7100000000000", "Тульская область", "ЦФО"),
    ("7200000000000", "Тюменская область", "УФО"),
    ("7300000000000", "Ульяновская область", "ПФО"),
    ("7400000000000", "Челябинская область", "УФО"),
    ("7500000000000", "Забайкальский край", "ДФО"),
    ("7600000000000", "Ярославская область", "ЦФО"),
    ("7700000000000", "Москва", "ЦФО"),
    ("7800000000000", "Санкт-Петербург", "СЗФО"),
    ("7900000000000", "Еврейская автономная область", "ДФО"),
    ("8300000000000", "Ненецкий автономный округ", "СЗФО"),
    ("8600000000000", "Ханты-Мансийский автономный округ — Югра", "УФО"),
    ("8700000000000", "Чукотский автономный округ", "ДФО"),
    ("8900000000000", "Ямало-Ненецкий автономный округ", "УФО"),
    ("9100000000000", "Республика Крым", "ЮФО"),
    ("9200000000000", "Севастополь", "ЮФО"),
]


def upgrade() -> None:
    # --- hunter_jobs ---
    op.create_table(
        "hunter_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "stats",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_msg", sa.String(length=512), nullable=True),
        sa.CheckConstraint(
            "status IN ('running','done','failed')",
            name="hunter_jobs_status_check",
        ),
    )
    op.create_index(
        "ix_hunter_jobs_running",
        "hunter_jobs",
        ["started_at"],
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index("ix_hunter_jobs_status", "hunter_jobs", ["status"])

    # --- regions ---
    op.create_table(
        "regions",
        sa.Column("kladr_id", sa.String(length=13), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("federal_district", sa.String(length=64), nullable=True),
    )
    op.bulk_insert(
        sa.table(
            "regions",
            sa.column("kladr_id", sa.String),
            sa.column("name", sa.String),
            sa.column("federal_district", sa.String),
        ),
        [
            {"kladr_id": k, "name": n, "federal_district": fd}
            for k, n, fd in REGIONS_SEED
        ],
    )

    # --- leads: новые поля ---
    op.add_column("leads", sa.Column("region_name", sa.String(length=255), nullable=True))
    op.add_column("leads", sa.Column("city", sa.String(length=255), nullable=True))
    op.add_column(
        "leads",
        sa.Column(
            "source",
            sa.String(length=32),
            server_default="manual",
            nullable=False,
        ),
    )
    op.add_column(
        "leads",
        sa.Column(
            "source_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("hunter_jobs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_leads_source_run_id", "leads", ["source_run_id"])


def downgrade() -> None:
    op.drop_index("ix_leads_source_run_id", table_name="leads")
    op.drop_column("leads", "source_run_id")
    op.drop_column("leads", "source")
    op.drop_column("leads", "city")
    op.drop_column("leads", "region_name")

    op.drop_table("regions")

    op.drop_index("ix_hunter_jobs_status", table_name="hunter_jobs")
    op.drop_index("ix_hunter_jobs_running", table_name="hunter_jobs")
    op.drop_table("hunter_jobs")
```

- [ ] **Step 2: Применить миграцию локально**

Run: `alembic upgrade head`
Expected: `INFO  [alembic.runtime.migration] Running upgrade 20260525_1200 -> 20260526_1000`

- [ ] **Step 3: Проверить, что лиды живы и поля появились**

Run: `psql $DATABASE_URL -c "\d leads"` (или эквивалент в Streamlit-окружении)
Expected: видны новые столбцы `region_name`, `city`, `source` (default `'manual'`), `source_run_id`.
Run: `psql $DATABASE_URL -c "SELECT count(*) FROM regions"`
Expected: `85`.
Run: `psql $DATABASE_URL -c "SELECT count(*) FROM leads WHERE source='manual'"`
Expected: совпадает с общим числом существующих лидов (default подхватился).

- [ ] **Step 4: Проверить downgrade**

Run: `alembic downgrade -1 && alembic upgrade head`
Expected: оба шага успешны, без ошибок.

- [ ] **Step 5: Commit**

```bash
git add alembic/versions/20260526_1000_sprint13_hunter_jobs_and_geo.py
git commit -m "feat(sprint13): миграция hunter_jobs + regions + leads geo/source"
```

---

## Task 2: ORM-модели HunterJob, Region; новые поля в Lead

**Files:**
- Modify: `backend/db/models.py`

- [ ] **Step 1: Добавить новые поля в Lead**

В `backend/db/models.py` в классе `Lead` после `region_kladr` (около строки 94) добавить:

```python
    region_name: Mapped[str | None] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(255))
```

После `is_potential_reseller` (около строки 146) добавить:

```python
    # --- Source attribution ---
    # 'hunter:dadata' / 'akar' / 'permtpp' / 'manual'
    source: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="manual"
    )
    # FK на hunter_jobs.id; SET NULL при удалении job.
    source_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("hunter_jobs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
```

- [ ] **Step 2: Добавить классы HunterJob и Region**

В конец `backend/db/models.py` добавить:

```python
class HunterJob(Base):
    """Один запуск Hunter — параметры, статистика, heartbeat.

    Лиды, найденные в этом запуске, ссылаются через
    `leads.source_run_id`. При удалении job — `source_run_id` SET NULL,
    сами лиды остаются.

    `last_seen_at` обновляется на каждом flush прогресса
    (см. `backend.agents.hunter.jobs.make_flush_callback`). Используется
    sanation на старте FastAPI: если `running` job не дёргался
    более 2 минут — он считается мёртвым.
    """
    __tablename__ = "hunter_jobs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    # 'running' / 'done' / 'failed'

    params: Mapped[dict] = mapped_column(JSONB, nullable=False)
    # {okveds:[...], region_kladr:"...", count_per_okved:int, enrich:bool}

    stats: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # {fetched, accepted, rejected_by_icp, errors, enriched,
    #  already_contacted_skipped, rejection_reasons:{bucket:count}}

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_msg: Mapped[str | None] = mapped_column(String(512), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('running','done','failed')",
            name="hunter_jobs_status_check",
        ),
    )

    def __repr__(self) -> str:
        return f"<HunterJob {self.id} status={self.status}>"


class Region(Base):
    """Справочник субъектов РФ для dropdown в Hunter UI."""
    __tablename__ = "regions"

    kladr_id: Mapped[str] = mapped_column(String(13), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    federal_district: Mapped[str | None] = mapped_column(String(64))
```

- [ ] **Step 3: Запустить существующие тесты — ничего не должно сломаться**

Run: `pytest tests/ -x -q`
Expected: все существующие тесты проходят, никаких новых падений.

- [ ] **Step 4: Commit**

```bash
git add backend/db/models.py
git commit -m "feat(sprint13): ORM HunterJob + Region + новые поля в Lead"
```

---

## Task 3: Тест на асимметричный UPSERT (защита воронки)

**Files:**
- Create: `tests/test_hunter_upsert_safety.py`

- [ ] **Step 1: Написать failing-тест**

Создать `tests/test_hunter_upsert_safety.py`:

```python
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
            phone="+7 342 999-99-99",   # уже заполнен Researcher'ом
            email="director@test.ru",   # уже заполнен Researcher'ом
            source="hunter:dadata",
            source_run_id=None,
        ))
        db.commit()

    _upsert_lead(
        lead=_dadata_lead_payload(),  # тут другой phone/email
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
```

- [ ] **Step 2: Запустить тест — он должен упасть**

Run: `pytest tests/test_hunter_upsert_safety.py -v`
Expected: тесты падают с `TypeError: _upsert_lead() got an unexpected keyword argument 'job_id'` или `AssertionError: stage не должен откатиться...`.

- [ ] **Step 3: Commit failing-теста**

```bash
git add tests/test_hunter_upsert_safety.py
git commit -m "test(sprint13): failing-тесты на селективный UPSERT в Hunter"
```

---

## Task 4: Реализация селективного UPSERT в _upsert_lead + парсинг region_name/city

**Files:**
- Modify: `backend/agents/hunter/runner.py`

- [ ] **Step 1: Расширить _extract_lead_from_dadata парсингом гео**

В `backend/agents/hunter/runner.py` в функции `_extract_lead_from_dadata` (около строки 61-103) изменить блок про адрес. Найти:

```python
    address_obj = data.get("address") or {}
```

После него добавить:

```python
    address_data = address_obj.get("data") or {}
    region_name = address_data.get("region_with_type") or address_data.get("region")
    city = (
        address_data.get("city_with_type")
        or address_data.get("city")
        or address_data.get("settlement_with_type")
        or address_data.get("settlement")
    )
    region_kladr = address_data.get("region_kladr_id")
```

И в return-словаре после `"address": ...,` добавить:

```python
        "region_kladr": region_kladr,
        "region_name": region_name,
        "city": city,
```

- [ ] **Step 2: Изменить сигнатуру _upsert_lead — принимать job_id**

В `backend/agents/hunter/runner.py` найти определение `_upsert_lead` (строка 267) и заменить сигнатуру:

```python
def _upsert_lead(
    lead: dict[str, Any],
    decision: FilterDecision,
    features: dict[str, bool] | None,
    job_id: uuid.UUID | None = None,
) -> None:
```

Не забудь импорт `uuid` сверху файла:

```python
import uuid
```

- [ ] **Step 3: Заменить тело _upsert_lead селективным UPSERT**

В `backend/agents/hunter/runner.py` заменить тело функции `_upsert_lead` целиком (с `def _upsert_lead` до конца функции, был кусок с `pg_insert(Lead).values(...)` и `on_conflict_do_update(set_={...})`):

```python
def _upsert_lead(
    lead: dict[str, Any],
    decision: FilterDecision,
    features: dict[str, bool] | None,
    job_id: uuid.UUID | None = None,
) -> None:
    """Идемпотентный upsert по inn с защитой воронки.

    См. spec «Защита от регресса воронки» —
    docs/superpowers/specs/2026-05-26-hunter-ui-and-db-expansion-design.md
    """
    target_stage = LeadStage.DISCOVERED if decision.passed else LeadStage.REJECTED_BY_ICP

    reg_iso = lead.get("registration_date_iso")
    reg_dt = datetime.fromisoformat(reg_iso) if reg_iso else None

    insert_payload = {
        "inn": lead["inn"],
        "name": lead.get("name") or "",
        "name_full": lead.get("name_full"),
        "ogrn": lead.get("ogrn"),
        "kpp": lead.get("kpp"),
        "opf_short": lead.get("opf_short"),
        "okved_main": lead.get("okved"),
        "okveds_extra": lead.get("okveds_extra"),
        "revenue_rub": lead.get("revenue_rub"),
        "employees": lead.get("employees"),
        "region_kladr": lead.get("region_kladr"),
        "region_name": lead.get("region_name"),
        "city": lead.get("city"),
        "address": lead.get("address"),
        "phone": _first_phone(lead),
        "email": _first_email(lead),
        "state_status": lead.get("state_status"),
        "registration_date": reg_dt,
        "fio_director": lead.get("fio_director"),
        "features": features or {},
        "weights_version": WEIGHTS_VERSION,
        "stage": target_stage,
        "is_potential_reseller": _is_potential_reseller(lead.get("okved")),
        "source": "hunter:dadata",
        "source_run_id": job_id,
    }

    stmt = pg_insert(Lead).values(**insert_payload)

    # --- Селективные правила обновления (см. spec) ---
    # 1. Всегда обновляем «свежие» поля DaData.
    always_update = {
        "name": stmt.excluded.name,
        "name_full": stmt.excluded.name_full,
        "ogrn": stmt.excluded.ogrn,
        "kpp": stmt.excluded.kpp,
        "opf_short": stmt.excluded.opf_short,
        "okved_main": stmt.excluded.okved_main,
        "okveds_extra": stmt.excluded.okveds_extra,
        "revenue_rub": stmt.excluded.revenue_rub,
        "employees": stmt.excluded.employees,
        "region_kladr": stmt.excluded.region_kladr,
        "region_name": stmt.excluded.region_name,
        "city": stmt.excluded.city,
        "address": stmt.excluded.address,
        "state_status": stmt.excluded.state_status,
        "registration_date": stmt.excluded.registration_date,
        "features": stmt.excluded.features,
        "weights_version": stmt.excluded.weights_version,
        "is_potential_reseller": stmt.excluded.is_potential_reseller,
    }

    # 2. phone/email/fio_director — только если старое было NULL.
    only_if_null = {
        "phone": func.coalesce(Lead.phone, stmt.excluded.phone),
        "email": func.coalesce(Lead.email, stmt.excluded.email),
        "fio_director": func.coalesce(Lead.fio_director, stmt.excluded.fio_director),
    }

    # 3. stage — только из {DISCOVERED, REJECTED_BY_ICP}.
    advanced_stages = ", ".join(
        f"'{s.value}'"
        for s in LeadStage
        if s not in (LeadStage.DISCOVERED, LeadStage.REJECTED_BY_ICP)
    )
    stage_update = {
        "stage": text(
            f"CASE WHEN leads.stage IN ({advanced_stages}) "
            f"THEN leads.stage ELSE EXCLUDED.stage END"
        )
    }

    # 4. source_run_id — только если stage=DISCOVERED AND last_outreach_at IS NULL.
    source_run_id_update = {
        "source_run_id": text(
            "CASE WHEN leads.stage = 'discovered' AND leads.last_outreach_at IS NULL "
            "THEN EXCLUDED.source_run_id ELSE leads.source_run_id END"
        )
    }

    # 5. last_outreach_at, enrichment, created_at, source — НЕ обновляем.

    update_set = {
        **always_update,
        **only_if_null,
        **stage_update,
        **source_run_id_update,
    }

    stmt = stmt.on_conflict_do_update(
        index_elements=["inn"],
        set_=update_set,
    )

    with SessionLocal() as session:
        session.execute(stmt)
        session.commit()
```

Добавить недостающий импорт в начале файла (если ещё нет):

```python
from sqlalchemy import func, text
```

- [ ] **Step 4: Запустить тест UPSERT — должен пройти**

Run: `pytest tests/test_hunter_upsert_safety.py -v`
Expected: все 5 тестов проходят.

- [ ] **Step 5: Запустить полный набор — ничего не сломалось**

Run: `pytest tests/ -x -q`
Expected: все тесты проходят.

- [ ] **Step 6: Commit**

```bash
git add backend/agents/hunter/runner.py
git commit -m "feat(sprint13): селективный UPSERT в Hunter + парсинг region_name/city"
```

---

## Task 5: HunterStats.already_contacted_skipped + детект «уже в работе» в _process_one

**Files:**
- Modify: `backend/agents/hunter/runner.py`
- Create: `tests/test_hunter_already_contacted.py`

- [ ] **Step 1: Написать failing-тест на счётчик**

Создать `tests/test_hunter_already_contacted.py`:

```python
"""HunterStats.already_contacted_skipped инкрементится для лидов в работе.

«В работе» = stage != DISCOVERED OR last_outreach_at IS NOT NULL.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine

from backend.agents.hunter.runner import HunterStats, _check_already_contacted
from backend.db.models import Lead, LeadStage
from backend.db.session import Base


@pytest.fixture()
def session_factory(monkeypatch):
    from backend.db import session as session_module

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session_ = session_module.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    return Session_


def _insert(session_factory, **kwargs) -> None:
    with session_factory() as db:
        db.add(Lead(
            inn=kwargs["inn"],
            name="N",
            stage=kwargs.get("stage", LeadStage.DISCOVERED),
            is_potential_reseller=False,
            features={},
            enrichment={},
            last_outreach_at=kwargs.get("last_outreach_at"),
            source="hunter:dadata",
        ))
        db.commit()


def test_already_contacted_for_advanced_stage(session_factory):
    _insert(session_factory, inn="1111111111", stage=LeadStage.REPLIED_HOT)
    assert _check_already_contacted("1111111111") is True


def test_already_contacted_when_outreach_sent(session_factory):
    _insert(
        session_factory,
        inn="2222222222",
        stage=LeadStage.DISCOVERED,
        last_outreach_at=datetime(2026, 5, 19, tzinfo=timezone.utc),
    )
    assert _check_already_contacted("2222222222") is True


def test_not_contacted_when_fresh(session_factory):
    _insert(session_factory, inn="3333333333", stage=LeadStage.DISCOVERED)
    assert _check_already_contacted("3333333333") is False


def test_not_contacted_when_missing(session_factory):
    assert _check_already_contacted("9999999999") is False


def test_hunter_stats_has_already_contacted_field():
    s = HunterStats()
    assert s.already_contacted_skipped == 0
    s.already_contacted_skipped += 1
    assert s.already_contacted_skipped == 1
```

- [ ] **Step 2: Запустить — тесты падают**

Run: `pytest tests/test_hunter_already_contacted.py -v`
Expected: `ImportError: cannot import name '_check_already_contacted'` и/или `AttributeError: 'HunterStats' object has no attribute 'already_contacted_skipped'`.

- [ ] **Step 3: Добавить поле в HunterStats**

В `backend/agents/hunter/runner.py` в `@dataclass class HunterStats` добавить:

```python
    already_contacted_skipped: int = 0
```

(Полностью dataclass становится:)

```python
@dataclass
class HunterStats:
    fetched: int = 0
    rejected_by_icp: int = 0
    accepted: int = 0
    enriched: int = 0
    errors: int = 0
    already_contacted_skipped: int = 0
    rejection_reasons: dict[str, int] = field(default_factory=dict)

    def add_rejection(self, reason: str) -> None:
        self.rejection_reasons[reason] = self.rejection_reasons.get(reason, 0) + 1
```

- [ ] **Step 4: Добавить функцию _check_already_contacted**

В `backend/agents/hunter/runner.py` после `_is_corporate_email` (около строки 195) добавить:

```python
def _check_already_contacted(inn: str) -> bool:
    """True, если по этому ИНН уже идёт работа.

    «Уже идёт работа» = stage не Discovered ИЛИ есть успешная outreach-отправка.
    Используется Hunter для UI-счётчика `already_contacted_skipped`.
    Сам лид всё равно upsert'ится — свежие контакты от DaData полезны.
    """
    from sqlalchemy import select

    with SessionLocal() as session:
        row = session.execute(
            select(Lead.stage, Lead.last_outreach_at).where(Lead.inn == inn)
        ).first()
    if row is None:
        return False
    stage, last_outreach_at = row
    return stage != LeadStage.DISCOVERED or last_outreach_at is not None
```

- [ ] **Step 5: Вызвать _check_already_contacted в _process_one**

В `backend/agents/hunter/runner.py` в `_process_one` (около строки 386), после `lead = _extract_lead_from_dadata(suggestion)` и проверки `if not lead`, до `if enrich`, добавить:

```python
    if _check_already_contacted(lead["inn"]):
        stats.already_contacted_skipped += 1
```

(Это **не** делает return — лид всё равно upsert'ится с обновлёнными контактами; просто инкрементим UI-счётчик.)

- [ ] **Step 6: Запустить тест — должен пройти**

Run: `pytest tests/test_hunter_already_contacted.py -v`
Expected: 5/5 PASS.

- [ ] **Step 7: Все тесты — зелёные**

Run: `pytest tests/ -x -q`
Expected: пасс.

- [ ] **Step 8: Commit**

```bash
git add backend/agents/hunter/runner.py tests/test_hunter_already_contacted.py
git commit -m "feat(sprint13): счётчик already_contacted_skipped + _check_already_contacted"
```

---

## Task 6: Добавить on_progress + job_id в run_hunter, проброс в _process_one

**Files:**
- Modify: `backend/agents/hunter/runner.py`

- [ ] **Step 1: Расширить сигнатуру run_hunter**

В `backend/agents/hunter/runner.py` найти `async def run_hunter(...)` (около строки 318) и заменить сигнатуру:

```python
async def run_hunter(
    okveds: list[str] | None = None,
    region_kladr: str | None = None,
    count_per_okved: int = 100,
    enrich: bool = True,
    job_id: uuid.UUID | None = None,
    on_progress: Callable[["HunterStats"], None] | None = None,
) -> HunterStats:
```

Добавить импорт сверху:

```python
from typing import Any, Callable
```

(если `Callable` ещё не импортирован.)

- [ ] **Step 2: Прокинуть в _process_one**

В `run_hunter` найти строку вызова `await _process_one(s, client, thresholds, stats, enrich=enrich)` (около строки 370) и заменить на:

```python
                    try:
                        await _process_one(
                            s, client, thresholds, stats,
                            enrich=enrich, job_id=job_id, on_progress=on_progress,
                        )
                    except Exception:
                        stats.errors += 1
                        logger.exception("Hunter: ошибка на одной компании, пропускаю")
```

- [ ] **Step 3: Расширить сигнатуру _process_one**

Заменить:

```python
async def _process_one(
    suggestion: dict[str, Any],
    client: DaDataClient,
    thresholds: IcpThresholds,
    stats: HunterStats,
    enrich: bool,
    job_id: uuid.UUID | None = None,
    on_progress: Callable[[HunterStats], None] | None = None,
) -> None:
```

В конец тела функции (после оба вызова `_upsert_lead(...)`) — заменить вызовы `_upsert_lead(lead, decision, features=None)` и `_upsert_lead(lead, decision, features=features)` на:

```python
    _upsert_lead(lead, decision, features=None, job_id=job_id)
```

и

```python
    _upsert_lead(lead, decision, features=features, job_id=job_id)
```

В самом конце функции (после обоих return-веток — то есть в конце for-цикла) дёрнуть callback. Конкретно: в конце функции после `_upsert_lead(lead, decision, features=features, job_id=job_id)` и перед закрытием функции добавить:

```python
    if on_progress is not None:
        try:
            on_progress(stats)
        except Exception:
            logger.exception("Hunter: on_progress callback failed, продолжаю")
```

(И такой же блок добавить после ветки `_upsert_lead(lead, decision, features=None, job_id=job_id)` для отвергнутых лидов.)

- [ ] **Step 4: Запустить тесты — CLI-режим не сломан**

Run: `pytest tests/ -x -q`
Expected: пасс. Существующие тесты `_upsert_lead` уже передают `job_id`, остальные функции получили дефолтные `None`.

- [ ] **Step 5: Commit**

```bash
git add backend/agents/hunter/runner.py
git commit -m "feat(sprint13): job_id + on_progress callback в run_hunter"
```

---

## Task 7: niche-presets (статика)

**Files:**
- Create: `backend/agents/hunter/niche_presets.py`

- [ ] **Step 1: Создать файл с пресетами**

Создать `backend/agents/hunter/niche_presets.py`:

```python
"""Пресеты ниш для Hunter UI.

Каждый пресет — `key`, `label`, список `okveds` и описание.
Используется в `GET /hunter/niche-presets`. Меняется редко
(добавление новой ниши = 1 PR), поэтому константа в коде, а не БД.

Привязка к niche_routing v10 — см. feedback_pain_mapper_v97_all_niches.md.
"""
from __future__ import annotations

from typing import TypedDict


class NichePreset(TypedDict):
    key: str
    label: str
    okveds: list[str]
    description: str


NICHE_PRESETS: list[NichePreset] = [
    {
        "key": "auto_service",
        "label": "Авто-Сервис (СТО)",
        "okveds": ["45.20"],
        "description": "Техническое обслуживание и ремонт автотранспортных средств",
    },
    {
        "key": "furniture",
        "label": "Мебель",
        "okveds": ["31.0", "31.01", "31.02", "31.09"],
        "description": "Производство мебели",
    },
    {
        "key": "legal",
        "label": "Юристы",
        "okveds": ["69.10"],
        "description": "Деятельность в области права",
    },
    {
        "key": "wholesale",
        "label": "Опт",
        "okveds": ["46.4", "46.6", "46.7"],
        "description": "Оптовая торговля (непродовольственная)",
    },
    {
        "key": "manufacturing",
        "label": "Производство (металл/машины)",
        "okveds": ["25", "28"],
        "description": "Производство металлоизделий и машиностроение",
    },
]


def get_preset(key: str) -> NichePreset | None:
    for p in NICHE_PRESETS:
        if p["key"] == key:
            return p
    return None
```

- [ ] **Step 2: Commit**

```bash
git add backend/agents/hunter/niche_presets.py
git commit -m "feat(sprint13): пресеты ниш для Hunter UI"
```

---

## Task 8: backend/agents/hunter/jobs.py — orchestration слой

**Files:**
- Create: `backend/agents/hunter/jobs.py`
- Create: `tests/test_hunter_jobs_flush.py`

- [ ] **Step 1: Написать failing-тест на batched flush**

Создать `tests/test_hunter_jobs_flush.py`:

```python
"""make_flush_callback батчит запись в БД: не чаще 1/5с или 1/10 лидов."""
from __future__ import annotations

import time
import uuid

import pytest
from sqlalchemy import create_engine

from backend.agents.hunter.jobs import make_flush_callback
from backend.agents.hunter.runner import HunterStats
from backend.db.models import HunterJob
from backend.db.session import Base


@pytest.fixture()
def job_in_db(monkeypatch):
    from backend.db import session as session_module

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session_ = session_module.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    job_id = uuid.uuid4()
    with Session_() as db:
        db.add(HunterJob(
            id=job_id, status="running",
            params={"okveds": ["69.10"]},
            stats={},
        ))
        db.commit()
    return job_id, Session_


def _get_stats(Session_, job_id):
    with Session_() as db:
        job = db.get(HunterJob, job_id)
        return dict(job.stats)


def test_flush_writes_after_10_items(job_in_db):
    job_id, Session_ = job_in_db
    flush = make_flush_callback(job_id, min_items=10, min_seconds=999)
    stats = HunterStats()
    for i in range(9):
        stats.fetched += 1
        flush(stats)
    # После 9 — БД ещё не должна обновиться (stats={}).
    assert _get_stats(Session_, job_id) == {}
    stats.fetched += 1  # 10-й
    flush(stats)
    written = _get_stats(Session_, job_id)
    assert written.get("fetched") == 10


def test_flush_writes_after_timeout(job_in_db, monkeypatch):
    job_id, Session_ = job_in_db
    fake_time = [1000.0]
    monkeypatch.setattr("backend.agents.hunter.jobs.time.monotonic", lambda: fake_time[0])
    flush = make_flush_callback(job_id, min_items=999, min_seconds=5)
    stats = HunterStats()
    stats.fetched = 1
    flush(stats)
    assert _get_stats(Session_, job_id) == {}, "первый вызов не пишет"
    fake_time[0] += 6  # время прошло
    stats.fetched = 2
    flush(stats)
    assert _get_stats(Session_, job_id).get("fetched") == 2


def test_flush_force_writes_immediately(job_in_db):
    job_id, Session_ = job_in_db
    flush = make_flush_callback(job_id, min_items=999, min_seconds=999)
    stats = HunterStats()
    stats.fetched = 1
    flush(stats, force=True)
    assert _get_stats(Session_, job_id).get("fetched") == 1


def test_flush_updates_last_seen_at(job_in_db):
    job_id, Session_ = job_in_db
    with Session_() as db:
        before = db.get(HunterJob, job_id).last_seen_at
    time.sleep(0.05)
    flush = make_flush_callback(job_id, min_items=1, min_seconds=0)
    stats = HunterStats()
    stats.fetched = 1
    flush(stats)
    with Session_() as db:
        after = db.get(HunterJob, job_id).last_seen_at
    assert after > before
```

- [ ] **Step 2: Запустить — тесты падают**

Run: `pytest tests/test_hunter_jobs_flush.py -v`
Expected: `ImportError: cannot import name 'make_flush_callback'`.

- [ ] **Step 3: Создать backend/agents/hunter/jobs.py**

Создать `backend/agents/hunter/jobs.py`:

```python
"""Orchestration слой Hunter — запускается из FastAPI BackgroundTasks.

Содержит:
- make_flush_callback: батчит запись прогресса в hunter_jobs.
- run_hunter_job: фоновая обёртка над run_hunter с try/except/finally.
- sanate_stale_jobs: переводит мёртвые running-job в failed (startup hook).
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from loguru import logger
from sqlalchemy import update

from backend.agents.hunter.runner import HunterStats, run_hunter
from backend.db.models import HunterJob
from backend.db.session import SessionLocal


def _stats_to_dict(stats: HunterStats) -> dict[str, Any]:
    return {
        "fetched": stats.fetched,
        "accepted": stats.accepted,
        "rejected_by_icp": stats.rejected_by_icp,
        "errors": stats.errors,
        "enriched": stats.enriched,
        "already_contacted_skipped": stats.already_contacted_skipped,
        "rejection_reasons": dict(stats.rejection_reasons),
    }


def make_flush_callback(
    job_id: uuid.UUID,
    min_items: int = 10,
    min_seconds: float = 5.0,
) -> Callable[[HunterStats], None]:
    """Возвращает callback для on_progress.

    Пишет в БД только если ≥ min_items суммарно обработано с прошлого flush'а
    ИЛИ прошло ≥ min_seconds. force=True игнорирует условия.
    """
    last_flush_time = time.monotonic()
    last_flush_count = 0

    def _flush(stats: HunterStats, *, force: bool = False) -> None:
        nonlocal last_flush_time, last_flush_count
        total_processed = stats.fetched
        items_since_last = total_processed - last_flush_count
        time_since_last = time.monotonic() - last_flush_time
        if not force and items_since_last < min_items and time_since_last < min_seconds:
            return
        try:
            with SessionLocal() as session:
                session.execute(
                    update(HunterJob)
                    .where(HunterJob.id == job_id)
                    .values(stats=_stats_to_dict(stats), last_seen_at=datetime.now(timezone.utc))
                )
                session.commit()
            last_flush_time = time.monotonic()
            last_flush_count = total_processed
        except Exception:
            logger.exception("Hunter flush: failed for job_id=%s", job_id)

    return _flush


def run_hunter_job(
    job_id: uuid.UUID,
    okveds: list[str],
    region_kladr: str,
    count_per_okved: int,
    enrich: bool,
) -> None:
    """Фоновая обёртка над run_hunter — пишет финальный статус в БД.

    Вызывается через FastAPI BackgroundTasks. Не async — внутри
    asyncio.run() для совместимости.
    """
    flush = make_flush_callback(job_id)
    error_msg: str | None = None
    final_status = "done"
    try:
        stats = asyncio.run(run_hunter(
            okveds=okveds,
            region_kladr=region_kladr,
            count_per_okved=count_per_okved,
            enrich=enrich,
            job_id=job_id,
            on_progress=flush,
        ))
        # Финальный синхронный flush.
        flush(stats, force=True)
    except Exception as e:
        logger.exception("Hunter job %s failed", job_id)
        final_status = "failed"
        error_msg = str(e)[:500]
    finally:
        with SessionLocal() as session:
            session.execute(
                update(HunterJob)
                .where(HunterJob.id == job_id)
                .values(
                    status=final_status,
                    finished_at=datetime.now(timezone.utc),
                    error_msg=error_msg,
                )
            )
            session.commit()


def sanate_stale_jobs(stale_after_minutes: int = 2) -> int:
    """Закрыть зависшие running-job'ы на старте FastAPI.

    Если last_seen_at старше N минут — считаем процесс мёртвым.
    Возвращает количество исправленных строк.
    """
    threshold = datetime.now(timezone.utc) - timedelta(minutes=stale_after_minutes)
    with SessionLocal() as session:
        result = session.execute(
            update(HunterJob)
            .where(HunterJob.status == "running")
            .where(HunterJob.last_seen_at < threshold)
            .values(
                status="failed",
                finished_at=datetime.now(timezone.utc),
                error_msg="heartbeat timeout (FastAPI restart while running)",
            )
        )
        session.commit()
        count = result.rowcount or 0
    if count:
        logger.warning("Hunter sanation: %d stale jobs marked as failed", count)
    return count
```

- [ ] **Step 4: Запустить flush-тесты — пасс**

Run: `pytest tests/test_hunter_jobs_flush.py -v`
Expected: 4/4 PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/agents/hunter/jobs.py tests/test_hunter_jobs_flush.py
git commit -m "feat(sprint13): jobs orchestration — flush callback + run_hunter_job + sanation"
```

---

## Task 9: Тест sanation + интеграция в lifespan

**Files:**
- Create: `tests/test_hunter_lifespan_sanation.py`
- Modify: `backend/main.py`

- [ ] **Step 1: Написать тест на sanation**

Создать `tests/test_hunter_lifespan_sanation.py`:

```python
"""sanate_stale_jobs: running-job со старым last_seen_at → failed."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine

from backend.agents.hunter.jobs import sanate_stale_jobs
from backend.db.models import HunterJob
from backend.db.session import Base


@pytest.fixture()
def session_factory(monkeypatch):
    from backend.db import session as session_module

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session_ = session_module.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    return Session_


def test_sanates_stale_running(session_factory):
    Session_ = session_factory
    stale_job_id = uuid.uuid4()
    fresh_job_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    with Session_() as db:
        db.add(HunterJob(
            id=stale_job_id, status="running", params={}, stats={},
            started_at=now - timedelta(minutes=10),
            last_seen_at=now - timedelta(minutes=5),
        ))
        db.add(HunterJob(
            id=fresh_job_id, status="running", params={}, stats={},
            started_at=now, last_seen_at=now,
        ))
        db.commit()

    count = sanate_stale_jobs(stale_after_minutes=2)
    assert count == 1

    with Session_() as db:
        assert db.get(HunterJob, stale_job_id).status == "failed"
        assert db.get(HunterJob, stale_job_id).error_msg.startswith("heartbeat timeout")
        assert db.get(HunterJob, fresh_job_id).status == "running"


def test_sanate_idempotent(session_factory):
    Session_ = session_factory
    count1 = sanate_stale_jobs()
    count2 = sanate_stale_jobs()
    assert count1 == 0
    assert count2 == 0
```

- [ ] **Step 2: Запустить — должны пройти**

Run: `pytest tests/test_hunter_lifespan_sanation.py -v`
Expected: 2/2 PASS.

- [ ] **Step 3: Подключить sanation в FastAPI startup**

В `backend/main.py` после `app = FastAPI(...)` и до `app.add_middleware(...)` добавить:

```python
from backend.agents.hunter.jobs import sanate_stale_jobs


@app.on_event("startup")
async def _sanate_hunter_jobs_on_startup() -> None:
    """При старте FastAPI санируем зависшие Hunter-задачи."""
    try:
        sanate_stale_jobs()
    except Exception:
        # Не блокируем старт сервиса, если БД временно недоступна.
        from loguru import logger
        logger.exception("Hunter sanation on startup failed, продолжаю")
```

- [ ] **Step 4: Запустить весь тест-набор — ничего не сломалось**

Run: `pytest tests/ -x -q`
Expected: пасс.

- [ ] **Step 5: Commit**

```bash
git add tests/test_hunter_lifespan_sanation.py backend/main.py
git commit -m "feat(sprint13): sanation зависших Hunter-job на startup FastAPI"
```

---

## Task 10: API endpoints — /hunter/run, /hunter/jobs, /hunter/regions, /hunter/niche-presets

**Files:**
- Create: `backend/api/hunter.py`
- Create: `tests/test_hunter_api.py`

- [ ] **Step 1: Написать failing-тесты API**

Создать `tests/test_hunter_api.py`:

```python
"""API /hunter/* — endpoints для UI."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from backend.db.models import HunterJob, Region
from backend.db.session import Base
from backend.main import app


@pytest.fixture()
def client(monkeypatch):
    from backend.db import session as session_module

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session_ = session_module.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    with Session_() as db:
        db.add(Region(kladr_id="5900000000000", name="Пермский край", federal_district="ПФО"))
        db.add(Region(kladr_id="7700000000000", name="Москва", federal_district="ЦФО"))
        db.commit()
    return TestClient(app), Session_


def test_get_regions_returns_seed(client):
    c, _ = client
    r = c.get("/hunter/regions")
    assert r.status_code == 200
    items = r.json()
    assert any(i["kladr_id"] == "5900000000000" for i in items)
    assert any(i["name"] == "Москва" for i in items)


def test_get_niche_presets(client):
    c, _ = client
    r = c.get("/hunter/niche-presets")
    assert r.status_code == 200
    items = r.json()
    keys = {i["key"] for i in items}
    assert {"auto_service", "furniture", "legal", "wholesale", "manufacturing"} <= keys


def test_post_run_validates_count_cap(client):
    c, _ = client
    r = c.post("/hunter/run", json={
        "okveds": ["69.10"],
        "region_kladr": "5900000000000",
        "count_per_okved": 5000,
    })
    assert r.status_code == 422


def test_post_run_validates_empty_okveds(client):
    c, _ = client
    r = c.post("/hunter/run", json={
        "okveds": [],
        "region_kladr": "5900000000000",
        "count_per_okved": 10,
    })
    assert r.status_code == 422


def test_post_run_returns_conflict_if_running_exists(client, monkeypatch):
    c, Session_ = client
    # Заглушка BackgroundTasks — чтоб не дёргать DaData.
    monkeypatch.setattr("backend.api.hunter.run_hunter_job", lambda *a, **kw: None)
    # Первый запуск.
    r1 = c.post("/hunter/run", json={
        "okveds": ["69.10"],
        "region_kladr": "5900000000000",
        "count_per_okved": 10,
    })
    assert r1.status_code == 202
    # Принудительно оставляем status='running' в БД.
    job_id = uuid.UUID(r1.json()["job_id"])
    with Session_() as db:
        job = db.get(HunterJob, job_id)
        job.status = "running"
        db.commit()
    # Второй запуск — 409.
    r2 = c.post("/hunter/run", json={
        "okveds": ["69.10"],
        "region_kladr": "5900000000000",
        "count_per_okved": 10,
    })
    assert r2.status_code == 409


def test_get_job_by_id(client, monkeypatch):
    c, Session_ = client
    monkeypatch.setattr("backend.api.hunter.run_hunter_job", lambda *a, **kw: None)
    r = c.post("/hunter/run", json={
        "okveds": ["69.10"],
        "region_kladr": "5900000000000",
        "count_per_okved": 10,
    })
    job_id = r.json()["job_id"]
    j = c.get(f"/hunter/jobs/{job_id}")
    assert j.status_code == 200
    data = j.json()
    assert data["id"] == job_id
    assert data["status"] in ("running", "done", "failed")
    assert data["params"]["okveds"] == ["69.10"]


def test_get_job_404(client):
    c, _ = client
    r = c.get(f"/hunter/jobs/{uuid.uuid4()}")
    assert r.status_code == 404


def test_list_jobs(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr("backend.api.hunter.run_hunter_job", lambda *a, **kw: None)
    c.post("/hunter/run", json={
        "okveds": ["69.10"], "region_kladr": "5900000000000", "count_per_okved": 10,
    })
    r = c.get("/hunter/jobs?limit=5")
    assert r.status_code == 200
    assert len(r.json()) >= 1
```

- [ ] **Step 2: Запустить — тесты падают**

Run: `pytest tests/test_hunter_api.py -v`
Expected: `404` на всех endpoint'ах (роутер ещё не подключён).

- [ ] **Step 3: Создать роутер backend/api/hunter.py**

Создать `backend/api/hunter.py`:

```python
"""REST API для Hunter — запуск из UI, прогресс, история, справочники."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agents.hunter.jobs import run_hunter_job
from backend.agents.hunter.niche_presets import NICHE_PRESETS
from backend.db.models import HunterJob, Region
from backend.db.session import SessionLocal

router = APIRouter(prefix="/hunter", tags=["hunter"])


# ---------- DI ----------

def get_db() -> Session:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------- Schemas ----------

class HunterRunIn(BaseModel):
    okveds: list[str] = Field(..., min_length=1)
    region_kladr: str = Field(..., min_length=13, max_length=13)
    count_per_okved: int = Field(100, ge=1, le=1000)
    enrich: bool = True


class HunterRunOut(BaseModel):
    job_id: uuid.UUID


class HunterJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str
    params: dict[str, Any]
    stats: dict[str, Any]
    started_at: datetime
    last_seen_at: datetime
    finished_at: datetime | None = None
    error_msg: str | None = None


class RegionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    kladr_id: str
    name: str
    federal_district: str | None = None


class NichePresetOut(BaseModel):
    key: str
    label: str
    okveds: list[str]
    description: str


# ---------- Endpoints ----------

@router.post("/run", response_model=HunterRunOut, status_code=202)
def run(
    payload: HunterRunIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> HunterRunOut:
    # 1. Защита от двойного запуска.
    running = db.execute(
        select(HunterJob).where(HunterJob.status == "running").limit(1)
    ).scalar_one_or_none()
    if running is not None:
        raise HTTPException(
            status_code=409,
            detail=f"Another Hunter job is already running: {running.id}",
        )

    # 2. Валидация региона.
    region = db.get(Region, payload.region_kladr)
    if region is None:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown region_kladr: {payload.region_kladr}",
        )

    # 3. Создаём job.
    job = HunterJob(
        id=uuid.uuid4(),
        status="running",
        params=payload.model_dump(),
        stats={},
    )
    db.add(job)
    db.commit()

    # 4. Стартуем BackgroundTask.
    background_tasks.add_task(
        run_hunter_job,
        job_id=job.id,
        okveds=payload.okveds,
        region_kladr=payload.region_kladr,
        count_per_okved=payload.count_per_okved,
        enrich=payload.enrich,
    )

    return HunterRunOut(job_id=job.id)


@router.get("/jobs", response_model=list[HunterJobOut])
def list_jobs(
    status: str | None = Query(None),
    limit: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[HunterJobOut]:
    stmt = select(HunterJob).order_by(HunterJob.started_at.desc())
    if status is not None:
        stmt = stmt.where(HunterJob.status == status)
    stmt = stmt.limit(limit)
    rows = db.execute(stmt).scalars().all()
    return [HunterJobOut.model_validate(r) for r in rows]


@router.get("/jobs/{job_id}", response_model=HunterJobOut)
def get_job(job_id: uuid.UUID, db: Session = Depends(get_db)) -> HunterJobOut:
    job = db.get(HunterJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return HunterJobOut.model_validate(job)


@router.get("/regions", response_model=list[RegionOut])
def list_regions(db: Session = Depends(get_db)) -> list[RegionOut]:
    rows = db.execute(select(Region).order_by(Region.name)).scalars().all()
    return [RegionOut.model_validate(r) for r in rows]


@router.get("/niche-presets", response_model=list[NichePresetOut])
def list_niche_presets() -> list[NichePresetOut]:
    return [NichePresetOut(**p) for p in NICHE_PRESETS]
```

- [ ] **Step 4: Подключить роутер в main**

В `backend/main.py` добавить импорт:

```python
from backend.api.hunter import router as hunter_router
```

И в блок `app.include_router(...)`:

```python
app.include_router(hunter_router)
```

- [ ] **Step 5: Запустить API-тесты — пасс**

Run: `pytest tests/test_hunter_api.py -v`
Expected: 8/8 PASS.

- [ ] **Step 6: Все тесты — зелёные**

Run: `pytest tests/ -x -q`
Expected: пасс.

- [ ] **Step 7: Commit**

```bash
git add backend/api/hunter.py backend/main.py tests/test_hunter_api.py
git commit -m "feat(sprint13): API /hunter/* — run/jobs/regions/niche-presets"
```

---

## Task 11: Расширить /leads — фильтр source_run_id + новые поля в LeadOut

**Files:**
- Modify: `backend/api/leads.py`

- [ ] **Step 1: Добавить поля в LeadOut**

В `backend/api/leads.py` в классе `LeadOut` (около строки 36) после `region_kladr` добавить:

```python
    region_name: str | None = None
    city: str | None = None
    source: str
    source_run_id: uuid.UUID | None = None
```

И в импортах сверху файла добавить `import uuid`.

- [ ] **Step 2: Передать поля в _serialize_lead**

В функции `_serialize_lead` (около строки 176) найти вызов `LeadOut(...)` (где `region_kladr=lead.region_kladr,`) и после него добавить:

```python
        region_name=lead.region_name,
        city=lead.city,
        source=lead.source,
        source_run_id=lead.source_run_id,
```

- [ ] **Step 3: Добавить query-param source_run_id в list_leads**

В `list_leads` (около строки 208) добавить параметр и фильтр:

```python
@router.get("", response_model=LeadsListOut)
def list_leads(
    stage: LeadStage | None = Query(None, description="Фильтр по стадии воронки"),
    okved: str | None = Query(None, description="Фильтр по префиксу ОКВЭДа (например, 73.11)"),
    min_score: int | None = Query(None, ge=0, le=200, description="Минимальный score (вычисляется на лету)"),
    is_potential_reseller: bool | None = Query(None, description="Фильтр по флагу реселлера"),
    source_run_id: uuid.UUID | None = Query(None, description="Лиды только из конкретного запуска Hunter"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> LeadsListOut:
    ...
    if source_run_id is not None:
        stmt = stmt.where(Lead.source_run_id == source_run_id)
```

(Добавить `if source_run_id` после остальных where.)

- [ ] **Step 4: Smoke-тест вручную**

Run: `pytest tests/ -x -q`
Expected: пасс (никаких регрессий, существующие тесты `test_link_shortener` и др. не трогают эти поля).

- [ ] **Step 5: Commit**

```bash
git add backend/api/leads.py
git commit -m "feat(sprint13): LeadOut + source_run_id фильтр в GET /leads"
```

---

## Task 12: Streamlit таб «Hunter»

**Files:**
- Modify: `frontend/streamlit_app.py`
- Modify: `frontend/requirements.txt`

- [ ] **Step 1: Поднять минимальную версию streamlit до 1.37**

`@st.fragment(run_every=...)` доступен с Streamlit 1.37. В `frontend/requirements.txt` заменить строку `streamlit>=1.36` на:

```
streamlit>=1.37
```

Никаких новых зависимостей не добавляем — `st.fragment` встроен в Streamlit.

- [ ] **Step 2: Добавить render_hunter в frontend/streamlit_app.py**

В `frontend/streamlit_app.py` после `render_weights_tuner` (около строки 843, перед `st.set_page_config`) добавить:

```python
@st.fragment(run_every="2s")
def render_hunter_progress(active_id: str) -> None:
    """Зона прогресса Hunter-запуска. Авто-обновляется каждые 2с
    через нативный st.fragment — без перезагрузки всей страницы.
    """
    job = _api_get(f"/hunter/jobs/{active_id}")
    if not job:
        return

    stats = job.get("stats") or {}
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Найдено", stats.get("fetched", 0))
    c2.metric("Прошли ICP", stats.get("accepted", 0))
    c3.metric("Отсеяно", stats.get("rejected_by_icp", 0))
    c4.metric("Уже в работе", stats.get("already_contacted_skipped", 0))
    c5.metric("Ошибок", stats.get("errors", 0))

    reasons = stats.get("rejection_reasons") or {}
    if reasons:
        with st.expander("Топ причин отсева"):
            for k, v in sorted(reasons.items(), key=lambda kv: kv[1], reverse=True)[:10]:
                st.write(f"- **{k}**: {v}")

    if job["status"] == "done":
        st.success("Готово")
        if st.button("Открыть в Inbox с фильтром по этому запуску"):
            st.session_state["inbox_filter_source_run_id"] = active_id
            st.session_state["hunter_active_job_id"] = None
            st.rerun(scope="app")
    elif job["status"] == "failed":
        st.error(f"Запуск упал: {job.get('error_msg') or 'unknown'}")
        if st.button("Закрыть"):
            st.session_state["hunter_active_job_id"] = None
            st.rerun(scope="app")


def render_hunter() -> None:
    """Таб «Hunter» — запуск поиска лидов из UI."""
    st.title("Hunter — поиск лидов")

    # --- Форма ---
    col_form, col_history = st.columns([2, 1])

    with col_form:
        st.subheader("Новый запуск")

        presets = _api_get("/hunter/niche-presets") or []
        preset_options = ["— выбрать пресет —"] + [p["label"] for p in presets] + ["Свой набор ОКВЭДов"]
        chosen_label = st.selectbox("Ниша", preset_options, key="hunter_preset_choice")

        if chosen_label == "— выбрать пресет —":
            okveds_input: list[str] = []
        elif chosen_label == "Свой набор ОКВЭДов":
            raw = st.text_input("ОКВЭДы через запятую", placeholder="69.10, 45.20", key="hunter_okveds_raw")
            okveds_input = [s.strip() for s in raw.split(",") if s.strip()]
        else:
            chosen_preset = next(p for p in presets if p["label"] == chosen_label)
            okveds_input = chosen_preset["okveds"]
            st.caption(f"ОКВЭДы: {', '.join(okveds_input)} · {chosen_preset['description']}")

        regions = _api_get("/hunter/regions") or []
        region_labels = [f"{r['name']} ({r['federal_district']})" for r in regions]
        region_idx = st.selectbox(
            "Регион",
            options=range(len(regions)),
            format_func=lambda i: region_labels[i] if i < len(region_labels) else "—",
            key="hunter_region_idx",
        )
        region_kladr = regions[region_idx]["kladr_id"] if regions else None

        count = st.number_input(
            "Лидов на ОКВЭД (1–1000)", min_value=1, max_value=1000, value=100, key="hunter_count"
        )
        enrich = st.checkbox("Обогащать через find-party (дороже, но даёт finance + employees)",
                             value=True, key="hunter_enrich")

        running_jobs = _api_get("/hunter/jobs", params={"status": "running", "limit": 1}) or []
        is_running = bool(running_jobs)
        if is_running:
            st.warning(f"Уже идёт запуск: `{running_jobs[0]['id'][:8]}`")
            st.session_state["hunter_active_job_id"] = running_jobs[0]["id"]

        if st.button("Запустить поиск", disabled=is_running or not okveds_input or not region_kladr):
            resp = _api_post("/hunter/run", {
                "okveds": okveds_input,
                "region_kladr": region_kladr,
                "count_per_okved": int(count),
                "enrich": enrich,
            })
            if resp and "job_id" in resp:
                st.session_state["hunter_active_job_id"] = resp["job_id"]
                st.rerun()

    # --- Зона прогресса (фрагмент авто-обновляется каждые 2с) ---
    active_id = st.session_state.get("hunter_active_job_id")
    if active_id:
        st.divider()
        st.subheader(f"Прогресс запуска `{active_id[:8]}`")
        render_hunter_progress(active_id)

    # --- История ---
    with col_history:
        st.subheader("История")
        jobs = _api_get("/hunter/jobs", params={"limit": 20}) or []
        for j in jobs:
            params = j.get("params", {})
            okveds_str = ", ".join(params.get("okveds", []))
            badge = {"running": "🟡", "done": "🟢", "failed": "🔴"}.get(j["status"], "⚪")
            st.write(f"{badge} `{j['id'][:8]}` · {okveds_str} · {j['status']}")
```

- [ ] **Step 3: Подключить таб в основной layout**

В `frontend/streamlit_app.py` найти строку (около 927):

```python
tab_inbox, tab_review, tab_weights = st.tabs(
```

Заменить на:

```python
tab_inbox, tab_review, tab_weights, tab_hunter = st.tabs(
    ["📋 Inbox", "👀 На ревью", "⚙️ Веса", "🔎 Hunter"]
)
```

(Точные эмодзи и подписи — сохрани те, что были в исходнике, если они отличаются. Главное — добавить `tab_hunter`.)

И в конец файла, после `with tab_weights: render_weights_tuner()`, добавить:

```python
with tab_hunter:
    render_hunter()
```

- [ ] **Step 4: Smoke вручную**

Run: локально запустить `streamlit run frontend/streamlit_app.py`, открыть в браузере, проверить что таб «Hunter» отображается с dropdown'ами, при пустом списке регионов / пресетов выводит понятные значения.

Expected: таб отображается, ошибок в консоли нет.

- [ ] **Step 5: Commit**

```bash
git add frontend/streamlit_app.py frontend/requirements.txt
git commit -m "feat(sprint13): Streamlit таб Hunter — форма + прогресс + история"
```

---

## Task 13: Фильтр source_run_id в Inbox (UI)

**Files:**
- Modify: `frontend/streamlit_app.py`

- [ ] **Step 1: Прокинуть фильтр в render_inbox**

В `frontend/streamlit_app.py` в `render_inbox()` найти блок построения `params` (строка 145):

```python
    params: dict[str, Any] = {"limit": 500, "min_score": min_score}
```

Сразу после него и перед последующими `if`-условиями (`if stage_filter == ...`) добавить:

```python
    active_filter = st.session_state.get("inbox_filter_source_run_id")
    if active_filter:
        with st.sidebar:
            st.info(f"Фильтр по запуску Hunter: `{active_filter[:8]}`")
            if st.button("Сбросить фильтр запуска"):
                st.session_state["inbox_filter_source_run_id"] = None
                st.rerun()
        params["source_run_id"] = active_filter
```

- [ ] **Step 2: Smoke вручную**

Запустить Hunter (заглушка/мок), дождаться done, нажать «Открыть в Inbox с фильтром». Проверить что в Inbox видны только лиды этого запуска и есть кнопка «Сбросить фильтр».

- [ ] **Step 3: Commit**

```bash
git add frontend/streamlit_app.py
git commit -m "feat(sprint13): Inbox-фильтр по source_run_id из Hunter"
```

---

## Task 14: source='akar'/'permtpp' в импортёрах (1 строка в каждом)

**Files:**
- Modify: `backend/sources/akar_importer.py`
- Modify: `backend/sources/permtpp_importer.py`

- [ ] **Step 1: akar_importer**

В `backend/sources/akar_importer.py` в `_upsert_akar_lead` (около строки 137-214) в `pg_insert(Lead).values(...)` добавить ключ:

```python
                source="akar",
```

(перед закрывающей скобкой `.values(...)`)

- [ ] **Step 2: permtpp_importer**

В `backend/sources/permtpp_importer.py` найти аналогичный upsert (если есть `pg_insert(Lead)`) и добавить:

```python
                source="permtpp",
```

- [ ] **Step 3: Запустить тесты**

Run: `pytest tests/ -x -q`
Expected: пасс.

- [ ] **Step 4: Commit**

```bash
git add backend/sources/akar_importer.py backend/sources/permtpp_importer.py
git commit -m "feat(sprint13): source attribution в АКАР/ПермTPP импортёрах"
```

---

## Task 15: E2E проверка на стенде

**Files:** —

- [ ] **Step 1: Поднять локальный backend + Streamlit**

Run: `uvicorn backend.main:app --reload --port 8001` в одном терминале.
Run: `streamlit run frontend/streamlit_app.py` в другом.

- [ ] **Step 2: Smoke happy-path**

В Streamlit:
1. Перейти в таб Hunter.
2. Выбрать пресет «Юристы».
3. Выбрать «Пермский край».
4. Count = 10, enrich = True.
5. Нажать «Запустить поиск».

Expected: появляется зона прогресса, метрики обновляются каждые 2с, по завершении статус «Готово».

- [ ] **Step 3: Smoke проверка защиты воронки**

В БД руками:
```sql
UPDATE leads SET stage='replied_hot', last_outreach_at=now()
WHERE inn = '<inn какого-нибудь существующего пермского юриста>';
```

Запустить Hunter ещё раз по «Пермский край + 69.10».

Run: `psql ... -c "SELECT inn, stage, source_run_id, last_outreach_at FROM leads WHERE inn='<тот же inn>'"`
Expected: `stage='replied_hot'` сохранилась, `source_run_id` не изменился.

- [ ] **Step 4: Smoke проверка conflict 409**

Запустить Hunter, до завершения нажать «Запустить» ещё раз (в идеале — открыть второй браузер). UI должен показать «Уже идёт запуск», кнопка отключена.

- [ ] **Step 5: Smoke проверка sanation**

Запустить Hunter, через 5 секунд `kill -9` процесс uvicorn, перезапустить. Проверить:
Run: `psql ... -c "SELECT id, status, error_msg FROM hunter_jobs ORDER BY started_at DESC LIMIT 1"`
Expected: status=failed, error_msg='heartbeat timeout (FastAPI restart while running)'.

- [ ] **Step 6: Финальный коммит чек-листа (если нужно)**

Если по ходу e2e нашлись мелкие правки — коммит:

```bash
git commit -am "fix(sprint13): мелкие фиксы по результатам e2e"
```

Если всё чисто — этого шага нет.

---

## Чек-лист готовности Sprint 13

- [ ] Миграция применилась локально и в проде; `regions` содержит 85 строк; `leads.source='manual'` для legacy-лидов.
- [ ] CLI Hunter (`python -m backend.agents.hunter.runner`) работает без регрессии.
- [ ] POST /hunter/run возвращает 202 + job_id; запись в `hunter_jobs` появляется.
- [ ] При наличии running — POST /hunter/run возвращает 409.
- [ ] Streamlit-таб «Hunter» отрисовывается, прогресс обновляется без полной перезагрузки страницы.
- [ ] Sanation при искусственном ребуте FastAPI переводит зависшие job в `failed`.
- [ ] Лид со `stage=REPLIED_HOT` после повторного Hunter-прогона сохраняет stage + оригинальный source_run_id.
- [ ] Лид со `stage=REJECTED_BY_ICP`, прошедший ICP заново, переходит в `DISCOVERED` с новым source_run_id.
- [ ] Счётчик `already_contacted_skipped` отображается как 5-я метрика в UI.
- [ ] Кнопка «Открыть в Inbox с фильтром по этому запуску» работает.
- [ ] В Inbox видно `region_name` и `city` для лидов, прошедших через новый Hunter.
- [ ] Все тесты зелёные: `pytest tests/ -q`.
