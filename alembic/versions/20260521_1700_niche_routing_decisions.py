"""sprint 10 niche routing: niche_routing_decisions table

Revision ID: 20260521_1700
Revises: 20260520_0900
Create Date: 2026-05-21 17:00:00 UTC

Sprint 10 — Niche Routing v10. Журнал решений routing'а для дообучения
правил (какие ОКВЭДы вылезают за таблицу, какие keyword'ы срабатывают).
См. docs/superpowers/specs/2026-05-21-niche-routing-v10-design.md.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "20260521_1700"
down_revision: Union[str, None] = "20260520_0900"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "niche_routing_decisions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("inn", sa.String(length=20), nullable=False),
        sa.Column("okved_main", sa.String(length=20), nullable=True),
        sa.Column("company_name", sa.Text(), nullable=True),
        sa.Column("chosen_package", sa.String(length=50), nullable=False),
        sa.Column("routing_path", sa.String(length=50), nullable=False),
        sa.Column("keyword_matched", sa.String(length=50), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_niche_routing_decisions_inn",
        "niche_routing_decisions",
        ["inn"],
    )
    op.create_index(
        "ix_niche_routing_decisions_routing_path",
        "niche_routing_decisions",
        ["routing_path"],
    )
    op.create_index(
        "ix_niche_routing_decisions_created_at",
        "niche_routing_decisions",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_niche_routing_decisions_created_at",
        table_name="niche_routing_decisions",
    )
    op.drop_index(
        "ix_niche_routing_decisions_routing_path",
        table_name="niche_routing_decisions",
    )
    op.drop_index(
        "ix_niche_routing_decisions_inn",
        table_name="niche_routing_decisions",
    )
    op.drop_table("niche_routing_decisions")
