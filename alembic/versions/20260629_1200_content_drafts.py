"""content_drafts table

Revision ID: 20260629_1200
Revises: 20260619_1200
Create Date: 2026-06-29

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "20260629_1200"
down_revision = "20260619_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "content_drafts",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("rubric", sa.String(64), nullable=False),
        sa.Column("niche", sa.String(64), nullable=False),
        sa.Column("post_text", sa.Text, nullable=False),
        sa.Column("image_path", sa.Text),
        sa.Column("video_path", sa.Text),
        sa.Column("video_status", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="review"),
        sa.Column("errors", JSONB),
        sa.Column("kie_task_ids", JSONB),
    )


def downgrade() -> None:
    op.drop_table("content_drafts")
