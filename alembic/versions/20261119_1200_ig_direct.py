"""ig_dm_threads / ig_dm_drafts / ig_dm_cursor — директ Instagram, этап 2

Revision ID: 20261119_1200
Revises: 20261118_1200

Спека docs/superpowers/specs/2026-11-19-instagram-direct-design.md.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261119_1200"
down_revision = "20261118_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Переписки, черновики ответов и отметка опроса директа."""
    op.create_table(
        "ig_dm_threads",
        sa.Column("conversation_id", sa.String(255), primary_key=True),
        sa.Column("igsid", sa.String(64), nullable=False),
        sa.Column("username", sa.String(128), nullable=False, server_default=""),
        sa.Column("stage", sa.String(16), nullable=False, server_default="new"),
        sa.Column("we_wrote", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("greeted_at", sa.DateTime(timezone=True)),
        sa.Column("last_seen_id", sa.String(255)),
        sa.Column("tz", postgresql.JSONB()),
        sa.Column("call_at", sa.DateTime(timezone=True)),
        sa.Column("call_reminded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "ig_dm_drafts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("conversation_id", sa.String(255), nullable=False),
        sa.Column("last_in_id", sa.String(255), nullable=False, unique=True),
        sa.Column("last_in_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("incoming", sa.Text(), nullable=False, server_default=""),
        sa.Column("draft", sa.Text(), nullable=False, server_default=""),
        sa.Column("check", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("edited", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("error", sa.Text()),
        sa.Column("steps", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("ig_message_id", sa.String(255)),
    )
    op.create_index("ix_ig_dm_drafts_conversation_id", "ig_dm_drafts", ["conversation_id"])
    op.create_index("ix_ig_dm_drafts_status", "ig_dm_drafts", ["status"])
    op.create_table(
        "ig_dm_cursor",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("since", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    """Убирает таблицы директа."""
    op.drop_table("ig_dm_cursor")
    op.drop_index("ix_ig_dm_drafts_status", table_name="ig_dm_drafts")
    op.drop_index("ix_ig_dm_drafts_conversation_id", table_name="ig_dm_drafts")
    op.drop_table("ig_dm_drafts")
    op.drop_table("ig_dm_threads")
