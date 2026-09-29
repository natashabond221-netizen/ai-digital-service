"""contest_programs: блоки конкурсов для ведущих

Revision ID: 20260928_1200
Revises: 20260921_1200
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260928_1200"
down_revision = "20260921_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Заводит хранение блоков конкурсов, собранных ведущему под вечер.

    Почему результат хранится, а не отдаётся и забывается: ведущий готовит
    праздник не в один присест — собирает программу за неделю, показывает
    заказчику, правит за день до вечера и открывает с телефона в зале.
    Программа, живущая во вкладке браузера, теряется на первом закрытии.

    `brief` лежит рядом с результатом: по нему видно, из чего собран блок,
    и похожий вечер можно пересобрать без повторного заполнения. ⚠ В брифе
    имена и факты о живых людях — персональные данные, под тот же срок
    хранения, что остальные материалы Studio.

    `errors` — претензии валидатора, которые модель не выправила за три
    попытки. Пустой список = блок чистый. Хранится, чтобы разобрать жалобу
    «конкурсы так себе», не поднимая логи.

    `subscriber_id` nullable: NULL — вход по общему коду, у такого гостя
    личной квоты нет, его держит глобальный суточный потолок. SET NULL при
    удалении подписчика — история его программ не должна уезжать вместе с
    подпиской.
    """
    op.create_table(
        "contest_programs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("event", sa.String(32), nullable=False),
        sa.Column("brief", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'{}'::jsonb")),
        sa.Column("program", postgresql.JSONB(), nullable=True),
        sa.Column("errors", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'[]'::jsonb")),
        sa.Column("subscriber_id", postgresql.UUID(as_uuid=True),
                  nullable=True),
    )
    op.create_foreign_key("fk_contest_programs_subscriber",
                          "contest_programs", "subscribers",
                          ["subscriber_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_contest_programs_subscriber_id", "contest_programs",
                    ["subscriber_id"])
    # Суточный потолок считается запросом по created_at — без индекса он
    # пойдёт полным сканом на каждую генерацию.
    op.create_index("ix_contest_programs_created_at", "contest_programs",
                    ["created_at"])


def downgrade() -> None:
    """Снимает таблицу блоков конкурсов.

    ⚠ Откат уничтожает собранные программы вместе с брифами. Перед откатом
    на проде выгрузить таблицу: ведущий, потерявший программу за день до
    свадьбы, потерян как клиент.
    """
    op.drop_constraint("fk_contest_programs_subscriber", "contest_programs",
                       type_="foreignkey")
    op.drop_index("ix_contest_programs_created_at",
                  table_name="contest_programs")
    op.drop_index("ix_contest_programs_subscriber_id",
                  table_name="contest_programs")
    op.drop_table("contest_programs")
