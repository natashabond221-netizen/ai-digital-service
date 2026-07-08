"""Тесты сквозной ориентации (Фаза D)."""
from backend.agents.content.factory.assembler import build_norm_cmd, norm_target


def test_norm_target_vertical():
    assert "720:1280" in norm_target("9:16")


def test_norm_target_horizontal():
    assert "1280:720" in norm_target("16:9")


def test_norm_target_square():
    assert "1080:1080" in norm_target("1:1")


def test_build_norm_cmd_uses_aspect():
    cmd = build_norm_cmd("in.mp4", "out.mp4", muted=False, aspect_ratio="16:9")
    assert any("1280:720" in a for a in cmd)
