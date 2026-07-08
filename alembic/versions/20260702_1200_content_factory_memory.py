"""content factory memory tables

Revision ID: 20260702_1200
Revises: 20260629_1200
Create Date: 2026-07-02

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "20260702_1200"
down_revision = "20260629_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "content_heroes",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("niche", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("appearance", sa.Text, nullable=False),
        sa.Column("voice_desc", sa.Text, nullable=False),
        sa.Column("role", sa.String(64), nullable=False, server_default=""),
        sa.Column("ref_image_path", sa.Text),
    )
    op.create_table(
        "prompt_library",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("scene_type", sa.String(64), nullable=False),
        sa.Column("prompt_template", sa.Text, nullable=False),
        sa.Column("rating", sa.Integer, nullable=False, server_default="0"),
        sa.Column("example_result", sa.Text),
    )
    op.create_table(
        "content_plan",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("niche", sa.String(64), nullable=False),
        sa.Column("topic", sa.Text, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="planned"),
        sa.Column("scheduled_date", sa.Date),
    )
    op.create_table(
        "content_feedback",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("draft_id", UUID(as_uuid=True)),
        sa.Column("niche", sa.String(64), nullable=False),
        sa.Column("topic", sa.Text, nullable=False),
        sa.Column("views", sa.Integer, nullable=False, server_default="0"),
        sa.Column("likes", sa.Integer, nullable=False, server_default="0"),
        sa.Column("comments", sa.Integer, nullable=False, server_default="0"),
        sa.Column("saves", sa.Integer, nullable=False, server_default="0"),
        sa.Column("watch_time", sa.Float, nullable=False, server_default="0"),
        sa.Column("verdict", sa.String(16)),
        sa.Column("linked_hero_id", UUID(as_uuid=True)),
        sa.Column("linked_prompt_ids", JSONB),
    )


def downgrade() -> None:
    op.drop_table("content_feedback")
    op.drop_table("content_plan")
    op.drop_table("prompt_library")
    op.drop_table("content_heroes")
