"""users, login_tokens, sessions: доступ после оплаты

Revision ID: 20260918_1200
Revises: 20260915_1200
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "20260918_1200"
down_revision = "20260915_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Заводит личность, одноразовые ссылки входа и сессии.

    До этой правки цепочка «пришёл → заплатил → творит» была разорвана:
    платёж писался в `payments`, но подписчика с квотой никто не создавал,
    и человек, заплативший деньги, доступа не получал.

    Регистрации с паролем здесь нет намеренно. Вход в продукт платный,
    аккаунт рождается из оплаты, а вход делается одноразовой ссылкой из
    письма — поэтому ни `password_hash`, ни подтверждения адреса, ни
    восстановления пароля в схеме не появляется. Спека:
    docs/superpowers/specs/2026-09-18-access-after-payment-design.md

    Токены (входа и сессии) хранятся ХЕШЕМ, а не как есть: утечка дампа
    иначе означала бы вход в любой кабинет.

    Три отдельных согласия вместо одной галочки — требование 152-ФЗ с
    01.09.2025: согласие на обработку ПД нельзя брать заодно с офертой.
    Хранится момент времени, а не флаг: доказывать придётся «когда».
    """
    op.create_table(
        "users",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("name", sa.String(128), nullable=False, server_default=""),
        sa.Column("subscriber_id", UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("consent_oferta_at", sa.DateTime(timezone=True),
                  nullable=True),
        sa.Column("consent_pd_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consent_cross_border_at", sa.DateTime(timezone=True),
                  nullable=True),
        sa.Column("consent_ip", sa.String(45), nullable=False,
                  server_default=""),
        sa.Column("consent_docs_version", sa.String(32), nullable=False,
                  server_default=""),
    )
    # Уникальность адреса — на уровне БД: два аккаунта на одну почту
    # означали бы две оплаченные квоты у одного человека и его вопрос,
    # куда делись прошлые песни.
    op.create_index("uq_users_email", "users", ["email"], unique=True)
    op.create_index("ix_users_subscriber_id", "users", ["subscriber_id"])
    # SET NULL, а не CASCADE: подписка кончилась — человек остался.
    op.create_foreign_key("fk_users_subscriber", "users", "subscribers",
                          ["subscriber_id"], ["id"], ondelete="SET NULL")

    for table in ("login_tokens", "sessions"):
        op.create_table(
            table,
            sa.Column("id", UUID(as_uuid=True), primary_key=True,
                      server_default=sa.text("gen_random_uuid()")),
            sa.Column("token_hash", sa.String(64), nullable=False),
            sa.Column("user_id", UUID(as_uuid=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True),
                      nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True),
                      server_default=sa.func.now(), nullable=False),
        )
        op.create_index(f"uq_{table}_token_hash", table, ["token_hash"],
                        unique=True)
        op.create_index(f"ix_{table}_user_id", table, ["user_id"])
        # CASCADE: человека удалили — его ключи входа не должны пережить
        # его и пустить кого-то внутрь.
        op.create_foreign_key(f"fk_{table}_user", table, "users",
                              ["user_id"], ["id"], ondelete="CASCADE")

    # Одноразовость ссылки: гасится переходом. Защита от пересылки в чат.
    op.add_column("login_tokens",
                  sa.Column("used_at", sa.DateTime(timezone=True),
                            nullable=True))
    op.add_column("sessions",
                  sa.Column("last_seen_at", sa.DateTime(timezone=True),
                            server_default=sa.func.now(), nullable=False))


def downgrade() -> None:
    """Снимает сессии, ссылки и людей."""
    for table in ("sessions", "login_tokens"):
        op.drop_constraint(f"fk_{table}_user", table, type_="foreignkey")
        op.drop_index(f"ix_{table}_user_id", table_name=table)
        op.drop_index(f"uq_{table}_token_hash", table_name=table)
        op.drop_table(table)
    op.drop_constraint("fk_users_subscriber", "users", type_="foreignkey")
    op.drop_index("ix_users_subscriber_id", table_name="users")
    op.drop_index("uq_users_email", table_name="users")
    op.drop_table("users")
