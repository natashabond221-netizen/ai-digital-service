"""sprint 11 link-shortener: short_links + link_clicks

Revision ID: 20260525_0500
Revises: 20260521_1700
Create Date: 2026-05-25 05:00:00 UTC

Sprint 11 — Link-Shortener. Заменяем длинные HMAC-подписанные Tilda-URL
короткими /r/{slug}, чтобы повысить click-rate. См. spec в чате
2026-05-25 (Sprint 10.1 → Sprint 11 transition).

Таблицы:
- short_links: slug PK → target_url. Создаётся при выпуске pitch'а.
- link_clicks: журнал реальных кликов (не email-preview ботов).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "20260525_0500"
down_revision: Union[str, None] = "20260521_1700"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "short_links",
        sa.Column("slug", sa.String(length=16), primary_key=True),
        sa.Column("inn", sa.String(length=12), nullable=False),
        sa.Column("target_url", sa.Text(), nullable=False),
        sa.Column("pain_mapper_version", sa.String(length=16), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_short_links_inn", "short_links", ["inn"])
    op.create_index("ix_short_links_created_at", "short_links", ["created_at"])

    op.create_table(
        "link_clicks",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.func.gen_random_uuid(),
        ),
        sa.Column("slug", sa.String(length=16), nullable=False),
        sa.Column("inn", sa.String(length=12), nullable=False),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column(
            "clicked_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_link_clicks_slug", "link_clicks", ["slug"])
    op.create_index("ix_link_clicks_inn", "link_clicks", ["inn"])
    op.create_index("ix_link_clicks_clicked_at", "link_clicks", ["clicked_at"])


def downgrade() -> None:
    op.drop_index("ix_link_clicks_clicked_at", table_name="link_clicks")
    op.drop_index("ix_link_clicks_inn", table_name="link_clicks")
    op.drop_index("ix_link_clicks_slug", table_name="link_clicks")
    op.drop_table("link_clicks")

    op.drop_index("ix_short_links_created_at", table_name="short_links")
    op.drop_index("ix_short_links_inn", table_name="short_links")
    op.drop_table("short_links")
