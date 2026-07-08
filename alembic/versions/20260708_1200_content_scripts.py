"""content_scripts table (screenwriter human-gate)

Revision ID: 20260708_1200
Revises: 20260706_1200
Create Date: 2026-07-08

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "20260708_1200"
down_revision = "20260706_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "content_scripts",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("topic", sa.Text, nullable=False),
        sa.Column("script", JSONB, nullable=False),
        sa.Column("script_edited", JSONB),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("variant_group", UUID(as_uuid=True), nullable=False),
        sa.Column("lyrics_final", sa.Text),
        sa.Column("track_url", sa.Text),
        sa.Column("storyboard_id", UUID(as_uuid=True)),
    )
    op.create_index("ix_content_scripts_variant_group", "content_scripts",
                    ["variant_group"])


def downgrade() -> None:
    op.drop_index("ix_content_scripts_variant_group", "content_scripts")
    op.drop_table("content_scripts")
