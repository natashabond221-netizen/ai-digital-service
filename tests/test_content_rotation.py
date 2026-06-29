from pathlib import Path
from backend.agents.content import config
from backend.agents.content.rotation import next_pair


def test_config_lists_lengths():
    assert len(config.RUBRICS) == 5
    assert len(config.NICHES) == 6
    assert config.MEDIA_DIR.is_absolute()
    assert config.KIE_VIDEO_MODEL == "bytedance/seedance-2"
    assert config.KIE_IMAGE_MODEL == "google/nano-banana"


def test_step_zero_is_start_pair():
    assert next_pair(0) == ("agent_in_action", "sto")


def test_step_advances_both_axes_independently():
    assert next_pair(1) == ("before_after", "wholesale")
    # рубрик 5, ниш 6 — на шаге 5 рубрика обнуляется, ниша нет
    assert next_pair(5) == ("agent_in_action", "accountant")


def test_pairs_unique_for_30_steps():
    seen = {next_pair(i) for i in range(30)}
    assert len(seen) == 30  # НОК(5,6)=30, пары не повторяются
