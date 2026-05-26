"""sprint 12 reengagement: email_events table + outreach_attempts.is_reengagement

Revision ID: 20260525_1200
Revises: 20260525_0500
Create Date: 2026-05-25 12:00:00 UTC

Sprint 12 — Re-engagement Agent.

Webhook /webhooks/unisender-event сохраняет события UniSender Go
(delivered/opened/clicked/bounced/spam_complaint и т.д.) в email_events
с идемпотентностью по event_id (PK). is_reengagement на outreach_attempts
помечает дожимы для аналитики (главная идемпотентность — через
enrichment.reengagement_log).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260525_1200"
down_revision: Union[str, None] = "20260525_0500"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "email_events",
        sa.Column("event_id", sa.String(length=64), primary_key=True),
        sa.Column(
            "inn",
            sa.String(length=12),
            sa.ForeignKey("leads.inn", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider_message_id", sa.String(length=64), nullable=True),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event_type IN ("
            "'delivered','opened','clicked','bounced',"
            "'unsubscribed','spam_complaint','soft_bounced','hard_bounced'"
            ")",
            name="email_events_event_type_check",
        ),
    )
    op.create_index(
        "ix_email_events_inn_event_at",
        "email_events",
        ["inn", sa.text("event_at DESC")],
    )
    op.create_index(
        "ix_email_events_type_at",
        "email_events",
        ["event_type", sa.text("event_at DESC")],
    )

    op.add_column(
        "outreach_attempts",
        sa.Column(
            "is_reengagement",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_outreach_attempts_lead_reengagement",
        "outreach_attempts",
        ["lead_inn", "is_reengagement"],
        postgresql_where=sa.text("is_reengagement = true"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_outreach_attempts_lead_reengagement",
        table_name="outreach_attempts",
    )
    op.drop_column("outreach_attempts", "is_reengagement")

    op.drop_index("ix_email_events_type_at", table_name="email_events")
    op.drop_index("ix_email_events_inn_event_at", table_name="email_events")
    op.drop_table("email_events")
