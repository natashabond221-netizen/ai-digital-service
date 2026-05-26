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
