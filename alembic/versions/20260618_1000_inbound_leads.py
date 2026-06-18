"""inbound_leads table + inbound_status enum (showcase site, branch B).

Revision ID: 20260618_1000
Revises: 20260529_1100
Create Date: 2026-06-18 10:00:00 UTC
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260618_1000"
down_revision: Union[str, None] = "20260529_1100"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INBOUND_STATUSES = ("new", "qualified", "spam")


def upgrade() -> None:
    inbound_status = postgresql.ENUM(
        *INBOUND_STATUSES, name="inbound_status", create_type=False
    )
    inbound_status.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "inbound_leads",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("phone", sa.String(length=64), nullable=True),
        sa.Column("name", sa.String(length=512), nullable=True),
        sa.Column("niche_type", sa.String(length=32), nullable=True),
        sa.Column(
            "roi_answers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("computed_roi_rub", sa.BigInteger(), nullable=True),
        sa.Column(
            "utm",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", inbound_status, server_default="new", nullable=False),
        sa.Column("qualified_lead_inn", sa.String(length=12), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_activity_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_inbound_leads_email", "inbound_leads", ["email"])
    op.create_index("ix_inbound_leads_status", "inbound_leads", ["status"])
    op.create_index(
        "ix_inbound_leads_qualified_lead_inn", "inbound_leads", ["qualified_lead_inn"]
    )


def downgrade() -> None:
    op.drop_index("ix_inbound_leads_qualified_lead_inn", table_name="inbound_leads")
    op.drop_index("ix_inbound_leads_status", table_name="inbound_leads")
    op.drop_index("ix_inbound_leads_email", table_name="inbound_leads")
    op.drop_table("inbound_leads")
    op.execute("DROP TYPE IF EXISTS inbound_status")
