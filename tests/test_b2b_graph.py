import asyncio
from unittest.mock import AsyncMock, MagicMock
from backend.agents.content.factory import generator_graph as gg
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief


def _brief():
    hero = HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер")
    return VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                      style_preset="cinematic", cast=[hero],
                      scenes=[Scene(index=0, visual_desc="v", motion="m",
                              shot_type="общий", duration_sec=3.0, dialogue=None,
                              cast_in_scene=["мастер"])])


def test_full_graph_registers_b2b_nodes():
    g = gg._build_full_graph(client=AsyncMock(), session_factory=MagicMock())
    for node in ("assemble", "qa_brightness", "persist_prompts", "persist_draft"):
        assert node in g.nodes


def test_full_run_reaches_draft(monkeypatch):
    from backend.agents.content.factory import media_nodes as mn
    from backend.agents.content.factory import assembly_nodes as an
    monkeypatch.setattr(mn, "load_approved", lambda **kw: {
        "id": "sid-1", "niche": "sto", "topic": "ТО", "video_provider": "veo",
        "subtitles_enabled": False, "brief": _brief(),
        "scene_prompts": [{"index": 0, "provider_prompt": "P", "is_continuity": False}]})
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "_silent_start_frame", AsyncMock(return_value="https://cdn/start.png"))
    monkeypatch.setattr(mn, "generate_music_suno", AsyncMock(return_value="http://x/m.mp3"))
    # монтаж на моках: не запускаем реальный ffmpeg
    monkeypatch.setattr(an, "_run", lambda c: None)
    monkeypatch.setattr(an, "_probe_duration", lambda p: 3.0)
    monkeypatch.setattr(an, "_probe_yavg", lambda p: [120.0])
    monkeypatch.setattr(an, "mark_produced", lambda **kw: None)
    client = AsyncMock(); client.create_and_wait.return_value = ("http://x/a.mp4", "t")
    out = asyncio.run(gg.run_full(
        niche="sto", client=client, session_factory=MagicMock()))
    assert out["final_video_path"]
    assert out["draft_id"]
