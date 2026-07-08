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


def test_assemble_node_passes_aspect_to_norm(tmp_path, monkeypatch):
    """assemble_node прокидывает state['aspect_ratio'] в build_norm_cmd."""
    from backend.agents.content.factory import assembly_nodes as an
    from backend.agents.content.factory import media_config as cfg

    monkeypatch.setattr(cfg, "MEDIA_DIR", tmp_path)
    seen = {"cmds": []}

    def fake_run(cmd):
        seen["cmds"].append(cmd)

    def fake_probe(path):
        return 2.0

    state = {
        "niche": "sto", "topic": "t", "scene_videos": [{"index": 0, "path": "s0.mp4"}],
        "scene_voices": [], "music_path": None, "brief": None,
        "subtitles_enabled": False, "errors": [], "final_video_path": None,
        "aspect_ratio": "1:1",
    }
    try:
        an.assemble_node(state, run=fake_run, probe=fake_probe)
    except Exception:
        pass  # монтаж дальше нормализации нам не важен — проверяем первый вызов
    norm_cmds = [c for c in seen["cmds"] if any("1080:1080" in str(a) for a in c)]
    assert norm_cmds, "aspect 1:1 не прокинут в нормализацию"
