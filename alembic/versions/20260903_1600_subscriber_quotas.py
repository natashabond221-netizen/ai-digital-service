"""subscribers: персональные коды доступа с личной месячной квотой

Revision ID: 20260903_1600
Revises: 20260903_1200
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "20260903_1600"
down_revision = "20260903_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Заводит подписчиков и связывает с ними клипы и песни.

    До этой правки лимит клипов был ОДИН НА ВЕСЬ СЕРВИС (`CLIP_DAILY_LIMIT`,
    пять в сутки): любой пришедший тратил чужую квоту, и один тамада в
    субботу оставлял остальных без генераций. Тарифы из
    `docs/product/CLAUDE_CODE_HANDOFF.md` (раздел 5) без учёта на человека
    неисполнимы.

    Полноценной авторизации в проекте нет, и строить её ради квот
    преждевременно: доступ по обещанию лендинга активируется вручную.
    Поэтому личностью служит персональный код доступа — одна строка
    `subscribers` = один подписчик = одна квота. Когда авторизация
    появится, таблица станет её основой: добавятся поля входа, а связи
    останутся.

    `subscriber_id` в обеих таблицах nullable: записи, созданные до этой
    правки, ничьи, и приписать их задним числом некому. NULL — законное
    состояние (вход по общему коду), у таких генераций квоты нет, их
    держит глобальный суточный потолок.

    `ondelete="SET NULL"`, а не CASCADE: удаление подписчика не должно
    уносить историю его клипов — файлы и записи переживают подписку.
    """
    op.create_table(
        "subscribers",
        sa.Column("id", UUID(as_uuid=True),
                  primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("invite_code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False, server_default=""),
        sa.Column("tariff", sa.String(16), nullable=False,
                  server_default="start"),
        sa.Column("clips_limit", sa.Integer(), nullable=False,
                  server_default="0"),
        sa.Column("songs_limit", sa.Integer(), nullable=False,
                  server_default="0"),
        sa.Column("activated_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False,
                  server_default=sa.text("true")),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
    )
    # Уникальность кода — на уровне БД: два подписчика с одним кодом
    # означали бы общий кошелёк, а проверкой в коде это не закрывается.
    op.create_index("uq_subscribers_invite_code", "subscribers",
                    ["invite_code"], unique=True)

    for table in ("clip_jobs", "song_drafts"):
        op.add_column(table,
                      sa.Column("subscriber_id",
                                UUID(as_uuid=True),
                                nullable=True))
        op.create_index(f"ix_{table}_subscriber_id", table, ["subscriber_id"])
        op.create_foreign_key(f"fk_{table}_subscriber", table, "subscribers",
                              ["subscriber_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    """Снимает связи и таблицу подписчиков."""
    for table in ("clip_jobs", "song_drafts"):
        op.drop_constraint(f"fk_{table}_subscriber", table, type_="foreignkey")
        op.drop_index(f"ix_{table}_subscriber_id", table_name=table)
        op.drop_column(table, "subscriber_id")
    op.drop_index("uq_subscribers_invite_code", table_name="subscribers")
    op.drop_table("subscribers")
