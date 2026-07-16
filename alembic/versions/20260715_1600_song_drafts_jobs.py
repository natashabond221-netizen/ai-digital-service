"""song_drafts + song_jobs: таблицы дашборда песни Studio."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260715_1600"
down_revision = "20260714_1510"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "song_drafts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("event", sa.String(length=64), nullable=False),
        sa.Column("genre", sa.String(length=32), nullable=False),
        sa.Column("theme", sa.Text(), nullable=True),
        sa.Column("theme_audio_path", sa.Text(), nullable=True),
        sa.Column("heroes", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'[]'::jsonb")),
        sa.Column("guests", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'[]'::jsonb")),
        sa.Column("lyrics", sa.Text(), nullable=True),
        sa.Column("track_path", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False,
                  server_default="draft"),
    )

    op.create_table(
        "song_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("draft_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("song_drafts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("stage", sa.String(length=32), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_msg", sa.String(length=512), nullable=True),
        sa.Column("track_path", sa.String(length=512), nullable=True),
    )
    op.create_index("ix_song_jobs_status", "song_jobs", ["status"])


def downgrade() -> None:
    op.drop_index("ix_song_jobs_status", table_name="song_jobs")
    op.drop_table("song_jobs")
    op.drop_table("song_drafts")
