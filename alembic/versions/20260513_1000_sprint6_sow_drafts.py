"""sprint 6 sow: sow_generated stage + sow_drafts table

Revision ID: 20260513_1000
Revises: 20260512_1700
Create Date: 2026-05-13 10:00:00 UTC

Sprint 6 — SoW-Architect: автоматическая генерация технического ТЗ в PDF
для BRIEFED-лидов.

Что миграция делает:
  1. Добавляет стадию `sow_generated` в enum `lead_stage`.
  2. Создаёт таблицу `sow_drafts` — версионируемое хранилище JSON-структур
     ТЗ и путей к сгенерированным PDF. Все версии хранятся, не
     перезаписываются: оператор в Inbox должен видеть «Историю версий»
     и сравнивать что менялось после правок LLM или человека.

Поле `source` хранит происхождение версии:
  - `llm` — Claude Sonnet 4.5 сгенерил с нуля;
  - `human_edit` — менеджер поправил JSON руками без LLM (точечная правка);
  - `regenerated` — повторный прогон LLM (после изменения исходных данных).

Уникальность `(lead_inn, version_number)` — runner вычисляет
`max(version_number) + 1` при сохранении. Гонок не боимся: per-лидная
запись, конкуренции на один и тот же лид быть не должно (генерация
async через BackgroundTasks по одному).

ALTER TYPE ... ADD VALUE — в autocommit-блоке (как в Sprint 3/5).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260513_1000"
down_revision: Union[str, None] = "20260512_1700"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── 1. Новая стадия в enum ──
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE lead_stage ADD VALUE IF NOT EXISTS 'sow_generated'")

    # ── 2. Таблица версий ТЗ ──
    op.create_table(
        "sow_drafts",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("lead_inn", sa.String(length=12), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column(
            "source",
            sa.String(length=16),
            nullable=False,
            comment="llm / human_edit / regenerated",
        ),
        sa.Column(
            "draft_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="Сериализованный SowDraft (см. backend/agents/sow_architect/schema.py)",
        ),
        sa.Column(
            "prompt_version",
            sa.String(length=16),
            nullable=True,
            comment=(
                "SOW_VERSION (prompts.py) на момент генерации. "
                "Дубликат draft_json.meta.prompt_version для SQL-аналитики "
                "(«какие ТЗ на старом промпте»). Для human_edit-версий — null."
            ),
        ),
        sa.Column(
            "pdf_path",
            sa.Text(),
            nullable=True,
            comment="Относительный путь в outputs/sow/, None до рендеринга или при ошибке",
        ),
        sa.Column(
            "llm_model_used",
            sa.String(length=128),
            nullable=True,
            comment="`openrouter/anthropic/claude-sonnet-4.5` или null для human_edit",
        ),
        sa.Column(
            "computed_confidence_score",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
            comment="0..1 — оценка качества из confidence.py",
        ),
        sa.Column(
            "requires_human_review",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
            comment="True если confidence_score < settings.sow_architect_min_confidence",
        ),
        sa.Column(
            "approved_by_human",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
            comment="Менеджер нажал Approve в Inbox → SoW идёт в outreach",
        ),
        sa.Column("approved_by", sa.String(length=128), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "last_error_message",
            sa.Text(),
            nullable=True,
            comment="Если LLM упал на retry / validator не прошёл — текст ошибки",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["lead_inn"],
            ["leads.inn"],
            ondelete="CASCADE",
            name="fk_sow_drafts_lead_inn",
        ),
        sa.UniqueConstraint(
            "lead_inn", "version_number",
            name="uq_sow_drafts_lead_version",
        ),
    )

    # ── 3. Индексы ──
    op.create_index(
        "ix_sow_drafts_lead_inn",
        "sow_drafts",
        ["lead_inn"],
    )
    # Inbox: «требующие ревью версии, отсортированные по дате».
    op.create_index(
        "ix_sow_drafts_review_queue",
        "sow_drafts",
        ["requires_human_review", "approved_by_human", "created_at"],
    )
    # Аналитика: «все ТЗ на промпте vX». Небольшой индекс — низкая
    # кардинальность, но запрос ad-hoc регулярный.
    op.create_index(
        "ix_sow_drafts_prompt_version",
        "sow_drafts",
        ["prompt_version"],
    )


def downgrade() -> None:
    op.drop_index("ix_sow_drafts_prompt_version", table_name="sow_drafts")
    op.drop_index("ix_sow_drafts_review_queue", table_name="sow_drafts")
    op.drop_index("ix_sow_drafts_lead_inn", table_name="sow_drafts")
    op.drop_table("sow_drafts")
    # Откат enum-значения `sow_generated` штатно невозможен (см. Sprint 3/5).
    # Если очень нужно — пересоздавать тип целиком, что разрушит данные лидов.
