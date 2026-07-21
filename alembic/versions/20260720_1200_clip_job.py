"""clip_jobs

Revision ID: 20260720_1200
Revises: 20260717_1700
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "20260720_1200"
down_revision = "20260717_1700"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "clip_jobs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False, index=True),
        sa.Column("draft_id", UUID(as_uuid=True),
                  sa.ForeignKey("song_drafts.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("stage", sa.String(32)),
        sa.Column("started_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_msg", sa.String(512)),
        sa.Column("clip_path", sa.String(512)),
        sa.Column("contact", sa.String(255)),
        sa.Column("contact_kind", sa.String(16)),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("photo_path", sa.String(512)),
        sa.Column("scenes_total", sa.Integer, nullable=False,
                  server_default="0"),
        sa.Column("scenes_done", sa.Integer, nullable=False,
                  server_default="0"),
    )


def downgrade() -> None:
    op.drop_table("clip_jobs")
