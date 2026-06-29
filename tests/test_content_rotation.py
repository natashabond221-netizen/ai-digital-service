from pathlib import Path
from backend.agents.content import config


def test_config_lists_lengths():
    assert len(config.RUBRICS) == 5
    assert len(config.NICHES) == 6
    assert config.MEDIA_DIR.is_absolute()
    assert config.KIE_VIDEO_MODEL == "bytedance/seedance-2"
    assert config.KIE_IMAGE_MODEL == "google/nano-banana"
