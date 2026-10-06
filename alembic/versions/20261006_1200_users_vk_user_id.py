"""users.vk_user_id — аккаунт ВКонтакте для бесплатной песни

Revision ID: 20261006_1200
Revises: 20261003_1200

Бесплатная песня с лендинга — одна на аккаунт ВК (вход через VK ID).
Уникальность на уровне базы: два параллельных входа одним аккаунтом не
заведут двух людей с двумя бесплатными песнями.
"""
import sqlalchemy as sa
from alembic import op

revision = "20261006_1200"
down_revision = "20261003_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Добавляет необязательную уникальную колонку vk_user_id."""
    op.add_column("users", sa.Column("vk_user_id", sa.BigInteger(),
                                     nullable=True))
    op.create_unique_constraint("uq_users_vk_user_id", "users",
                                ["vk_user_id"])


def downgrade() -> None:
    """Убирает колонку vk_user_id."""
    op.drop_constraint("uq_users_vk_user_id", "users", type_="unique")
    op.drop_column("users", "vk_user_id")
