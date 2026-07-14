"""storyboards: 4 колонки провайдера медиа (уровень платформы)."""
import sqlalchemy as sa
from alembic import op

revision = "20260714_1510"
down_revision = "20260714_1500"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for col in ("image_provider", "video_provider_platform", "audio_provider"):
        op.add_column("storyboards",
                      sa.Column(col, sa.String(16), nullable=False, server_default="kie"))
    op.add_column("storyboards",
                  sa.Column("video_model", sa.String(32), nullable=False,
                            server_default="wan-2.6"))


def downgrade() -> None:
    for col in ("video_model", "audio_provider", "video_provider_platform", "image_provider"):
        op.drop_column("storyboards", col)
