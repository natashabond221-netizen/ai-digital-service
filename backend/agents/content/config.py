"""Константы агента-контентщика: модели KIE, таймауты, пути, рубрики/ниши."""
from __future__ import annotations

from pathlib import Path

KIE_BASE_URL = "https://api.kie.ai"
KIE_IMAGE_MODEL = "google/nano-banana"
KIE_VIDEO_MODEL = "bytedance/seedance-2"

VIDEO_POLL_INTERVAL = 5
VIDEO_MAX_WAIT = 180
IMAGE_POLL_INTERVAL = 3
IMAGE_MAX_WAIT = 60

# Абсолютный путь от корня проекта (cron/Docker стартуют с другим cwd).
# parents[3]: content → agents → backend → корень.
MEDIA_DIR = Path(__file__).resolve().parents[3] / "media" / "content_drafts"

# Порядок ротации (см. rotation.next_pair). НЕ менять без миграции смысла.
RUBRICS = ["agent_in_action", "before_after", "how_it_works", "meta_case", "niche_pain"]
NICHES = ["sto", "wholesale", "furniture", "legal", "seller", "accountant"]
