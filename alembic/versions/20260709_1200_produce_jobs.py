"""produce_jobs table

Revision ID: 20260709_1200
Revises: 20260708_1200
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, JSONB

revision = "20260709_1200"
down_revision = "20260708_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "produce_jobs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False, index=True),
        sa.Column("script_id", UUID(as_uuid=True),
                  sa.ForeignKey("content_scripts.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("stats", JSONB, nullable=False, server_default="{}"),
        sa.Column("started_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_msg", sa.String(512), nullable=True),
        sa.Column("final_video_path", sa.String(512), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'done', 'done_partial', 'failed')",
            name="ck_produce_jobs_status",
        ),
    )


def downgrade() -> None:
    op.drop_table("produce_jobs")
