"""initial leads table

Revision ID: 20260506_1200
Revises:
Create Date: 2026-05-06 12:00:00 UTC

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260506_1200"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


LEAD_STAGES = (
    "discovered",
    "rejected_by_icp",
    "enriched",
    "qualified",
    "pitched",
    "approved",
    "sent",
    "replied_warm",
    "replied_hot",
    "demo_viewed",
    "meeting_requested",
    "won",
    "lost",
    "unsubscribed",
)


def upgrade() -> None:
    lead_stage = postgresql.ENUM(*LEAD_STAGES, name="lead_stage", create_type=False)
    lead_stage.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "leads",
        sa.Column("inn", sa.String(length=12), nullable=False),
        sa.Column("name", sa.String(length=512), nullable=False),
        sa.Column("name_full", sa.String(length=1024), nullable=True),
        sa.Column("ogrn", sa.String(length=15), nullable=True),
        sa.Column("kpp", sa.String(length=9), nullable=True),
        sa.Column("opf_short", sa.String(length=32), nullable=True),
        sa.Column("okved_main", sa.String(length=16), nullable=True),
        sa.Column("okveds_extra", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("revenue_rub", sa.BigInteger(), nullable=True),
        sa.Column("employees", sa.Integer(), nullable=True),
        sa.Column("region_kladr", sa.String(length=13), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("phone", sa.String(length=64), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("website", sa.String(length=512), nullable=True),
        sa.Column("state_status", sa.String(length=32), nullable=True),
        sa.Column("registration_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "features",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "weights_version",
            sa.String(length=16),
            server_default="v1",
            nullable=False,
        ),
        sa.Column(
            "stage",
            lead_stage,
            server_default="discovered",
            nullable=False,
        ),
        sa.Column(
            "is_potential_reseller",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("inn"),
    )
    op.create_index("ix_leads_okved_main", "leads", ["okved_main"])
    op.create_index("ix_leads_region_kladr", "leads", ["region_kladr"])
    op.create_index("ix_leads_stage", "leads", ["stage"])
    op.create_index("ix_leads_stage_okved", "leads", ["stage", "okved_main"])


def downgrade() -> None:
    op.drop_index("ix_leads_stage_okved", table_name="leads")
    op.drop_index("ix_leads_stage", table_name="leads")
    op.drop_index("ix_leads_region_kladr", table_name="leads")
    op.drop_index("ix_leads_okved_main", table_name="leads")
    op.drop_table("leads")
    sa.Enum(name="lead_stage").drop(op.get_bind(), checkfirst=True)
