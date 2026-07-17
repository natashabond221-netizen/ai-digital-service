"""song_drafts: поля вокала, feeling, второй трек, название."""
import sqlalchemy as sa
from alembic import op

revision = "20260717_1700"
down_revision = "20260715_1600"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for col, type_ in [
        ("track_path_2", sa.Text()),
        ("title", sa.String(length=80)),
        ("vocal_gender", sa.String(length=8)),
        ("vocal_timbre", sa.String(length=16)),
        ("mood", sa.Text()),
        ("about", sa.Text()),
        ("special", sa.Text()),
    ]:
        op.add_column("song_drafts", sa.Column(col, type_, nullable=True))


def downgrade() -> None:
    for col in ["special", "about", "mood", "vocal_timbre",
                "vocal_gender", "title", "track_path_2"]:
        op.drop_column("song_drafts", col)
