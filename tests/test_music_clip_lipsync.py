"""Тесты music_clip: сегментация трека, sung_on_screen в Scene, ветка видео."""
from backend.agents.content.factory.assembler import build_segment_cmd


def test_segment_cmd_has_ss_and_t():
    cmd = build_segment_cmd("track.mp3", 4.0, 2.5, "seg.mp3")
    joined = " ".join(map(str, cmd))
    assert "-ss" in cmd and "4.0" in joined
    assert "-t" in cmd and "2.5" in joined
    assert cmd[-1] == "seg.mp3"


def test_scene_has_sung_on_screen_default_false():
    from backend.agents.content.factory.schemas import Scene
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=2.0)
    assert sc.sung_on_screen is False


def test_scene_accepts_sung_on_screen():
    from backend.agents.content.factory.schemas import Scene
    sc = Scene(index=0, visual_desc="певица на крыше", motion="m", shot_type="крупный",
               duration_sec=2.0, dialogue="Солнце над городом", sung_on_screen=True)
    assert sc.sung_on_screen is True


def test_music_clip_singing_scene_uses_avatar_with_segment(monkeypatch, tmp_path):
    """music_clip: поющая сцена → Kling Avatar; немая → text-to-video."""
    import asyncio
    from backend.agents.content.factory import media_nodes as mn
    from backend.agents.content.factory import media_config as cfg
    from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief

    monkeypatch.setattr(cfg, "MEDIA_DIR", tmp_path)

    calls = {"avatar": 0, "kling": 0, "segments": []}

    class _Client:
        async def create_and_wait(self, *, model, input, **kw):
            if model == cfg.KIE_AVATAR_MODEL:
                calls["avatar"] += 1
            elif model == cfg.KIE_SILENT_VIDEO_MODEL:
                calls["kling"] += 1
            return ("http://cdn/x.mp4", "task-1")

    async def _fake_start_frame(client, prompt, niche, index, **_kw):
        return "https://cdn/start.png"

    async def _fake_download(url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x")

    async def _fake_upload(path):
        return f"http://cdn/up/{path}"

    def _fake_run_segment(cmd):
        calls["segments"].append(cmd)

    monkeypatch.setattr(mn, "_silent_start_frame", _fake_start_frame)
    monkeypatch.setattr(mn, "_download", _fake_download)
    monkeypatch.setattr(mn, "upload_file", _fake_upload)
    monkeypatch.setattr(mn, "_run_ffmpeg", _fake_run_segment, raising=False)

    hero = HeroProfile(name="Ева", appearance="певица в белом платье, длинные волосы, 25 лет",
                       voice_desc="звонкий", role="певица")
    brief = VideoBrief(
        niche="clip", topic="лето", hero=hero, world="крыша на закате",
        style_preset="cinematic", cast=[hero],
        scenes=[
            Scene(index=0, visual_desc="певица поёт", motion="статика", shot_type="крупный",
                  duration_sec=2.5, dialogue="Солнце над городом", cast_in_scene=["певица"],
                  sung_on_screen=True),
            Scene(index=1, visual_desc="город сверху", motion="пролёт", shot_type="общий",
                  duration_sec=2.5, sung_on_screen=False),
        ])
    state = {
        "storyboard_id": "sb", "niche": "clip", "topic": "лето",
        "video_provider": "veo", "subtitles_enabled": False, "aspect_ratio": "9:16",
        "mode": "music_clip", "brief": brief, "scene_prompts": [],
        "scene_voices": [], "ref_frames": {"певица": str(tmp_path / "ref.png")},
        "scene_frames": [{"index": 0, "path": str(tmp_path / "f0.png")},
                         {"index": 1, "path": None}],
        "scene_videos": [], "music_path": str(tmp_path / "track.mp3"),
        "final_video_path": None, "draft_id": None, "errors": [],
    }
    (tmp_path / "track.mp3").write_bytes(b"track")
    out = asyncio.run(mn.generate_videos_node(state, client=_Client()))
    # поющая сцена (0) → Kling avatar; немая (1) → Kling image→video
    assert calls["avatar"] == 1
    assert calls["kling"] == 1
    # для поющей сцены вырезан сегмент трека
    assert len(calls["segments"]) == 1
    assert out["scene_videos"][0]["path"]
    # music_clip: ВСЕ сцены muted (звук финала = цельный трек)
    assert all(v["muted"] for v in out["scene_videos"])


def test_music_overlay_cmd_full_volume_no_ducking():
    """music_clip: трек кладётся целиком на полной громкости, без ducking."""
    from backend.agents.content.factory.assembler import build_music_overlay_cmd
    cmd = build_music_overlay_cmd("video.mp4", "track.mp3", 20.0, "out.mp4")
    joined = " ".join(cmd)
    assert "sidechaincompress" not in joined  # нет ducking
    assert "track.mp3" in joined
    assert cmd[-1] == "out.mp4"
