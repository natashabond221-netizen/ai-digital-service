"""sprint 9 outreach safety: outreach_attempts table + ASOIK backfill

Revision ID: 20260520_0900
Revises: 20260513_1000
Create Date: 2026-05-20 09:00:00 UTC

Sprint 9 — Idempotent Send Pattern.

После triple-send-инцидента с prm@asoik.com (2026-05-20, 3 копии письма
ушли за 10 секунд из-за SQL-ошибки в SSH retry-loop) все ad-hoc
send-скрипты ОБЯЗАНЫ ходить через
`backend.services.outreach_sender.safe_send_email`. Хелпер опирается
на таблицу `outreach_attempts` с уникальной колонкой `tx_id` —
pre-flight-проверка до UniSender API защищает от дублей.

Миграция также сидит одну строку для АСОИК (5904370029) с реальным
job_id первого из 3 отправленных писем, чтобы любой будущий вызов
safe_send_email с tx_id='5904370029:v9.4:pilot-asoik-original'
сразу вернул status='sent' без API-вызова.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "20260520_0900"
down_revision: Union[str, None] = "20260513_1000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "outreach_attempts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "lead_inn",
            sa.String(length=12),
            sa.ForeignKey("leads.inn", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
        sa.Column(
            "tx_id",
            sa.String(length=128),
            nullable=False,
            unique=True,
        ),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("template_version", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("provider_job_id", sa.String(length=64), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("recipient_email", sa.String(length=255), nullable=True),
        sa.Column("subject", sa.String(length=512), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_outreach_attempts_lead_status",
        "outreach_attempts",
        ["lead_inn", "status"],
    )

    # Бакфилл: pilot АСОИК уже отправлен (3 копии из-за triple-send-
    # инцидента). Сидим ОДНУ строку с первым job_id — этого достаточно
    # чтобы заблокировать любые будущие safe_send_email с этим tx_id.
    # Остальные 2 job_id (триплет) хранятся в leads.enrichment.outreach_log
    # и leads.enrichment.incidents.
    op.execute(
        """
        INSERT INTO outreach_attempts (
            lead_inn, tx_id, channel, template_version, status,
            provider_job_id, recipient_email, subject, sent_at
        ) VALUES (
            '5904370029',
            '5904370029:v9.4:pilot-asoik-original',
            'email_unisender',
            'v9.4',
            'sent',
            '1wPc6y-000mCR-CG1b',
            'prm@asoik.com',
            'Михаил Геннадьевич, как оптимизировать учёт материалов?',
            '2026-05-20 08:17:04+00'
        )
        """
    )


def downgrade() -> None:
    op.drop_index("ix_outreach_attempts_lead_status", table_name="outreach_attempts")
    op.drop_table("outreach_attempts")
