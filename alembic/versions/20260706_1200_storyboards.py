"""storyboards table (content factory B2 bridge)

Revision ID: 20260706_1200
Revises: 20260702_1200
Create Date: 2026-07-06

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "20260706_1200"
down_revision = "20260702_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "storyboards",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("niche", sa.String(64), nullable=False),
        sa.Column("topic", sa.Text, nullable=False),
        sa.Column("plan_id", UUID(as_uuid=True)),
        sa.Column("video_provider", sa.String(64), nullable=False),
        sa.Column("subtitles_enabled", sa.Boolean, nullable=False,
                  server_default="false"),
        sa.Column("brief", JSONB, nullable=False),
        sa.Column("scene_prompts", JSONB, nullable=False),
        sa.Column("status", sa.String(16), nullable=False,
                  server_default="draft"),
        sa.Column("draft_id", UUID(as_uuid=True)),
    )


def downgrade() -> None:
    op.drop_table("storyboards")
