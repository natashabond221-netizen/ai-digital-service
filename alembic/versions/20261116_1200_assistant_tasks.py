"""assistant_tasks, assistant_steps — команды Михаила ассистенту и их шаги

Revision ID: 20261116_1200
Revises: 20261114_1200

Ассистент, этап 2 (голосовой диспетчер): журнал Input → Reasoning → Tool Call → Output.
Спека: docs/superpowers/specs/2026-11-13-assistant-design.md §5.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261116_1200"
down_revision = "20261114_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Таблицы задач и шагов ассистента."""
    op.create_table(
        "assistant_tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("intent", sa.String(32)),
        sa.Column("params", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("plan", postgresql.JSONB()),
        sa.Column("plan_message_id", sa.BigInteger()),
        sa.Column("status", sa.String(20), nullable=False, server_default="new"),
        sa.Column("reply", sa.Text()),
        sa.Column("cost_usd", sa.Float()),
    )
    op.create_index("ix_assistant_tasks_status", "assistant_tasks", ["status"])
    op.create_table(
        "assistant_steps",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("task_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("assistant_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("node", sa.String(32), nullable=False),
        sa.Column("input", postgresql.JSONB()),
        sa.Column("reasoning", sa.Text()),
        sa.Column("tool_call", postgresql.JSONB()),
        sa.Column("output", postgresql.JSONB()),
        sa.Column("error", sa.Text()),
        sa.Column("ms", sa.Integer()),
        sa.Column("cost_usd", sa.Float()),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_assistant_steps_task_id", "assistant_steps", ["task_id"])


def downgrade() -> None:
    """Убирает журнал ассистента (данных клиентов в нём нет — команды и ответы Михаила)."""
    op.drop_index("ix_assistant_steps_task_id", table_name="assistant_steps")
    op.drop_table("assistant_steps")
    op.drop_index("ix_assistant_tasks_status", table_name="assistant_tasks")
    op.drop_table("assistant_tasks")
