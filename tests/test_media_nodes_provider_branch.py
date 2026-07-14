"""Тесты ветвления клиента KIE↔OpenRouter в 4 медиа-узлах (Task 10).

KIE-путь узлов проверяется в test_b2a_media_nodes.py (регресс). Здесь — только
OpenRouter-ветки: узел выбирает openrouter_client по флагу состояния и строит
input с _media/dest, а закадр использует OPENROUTER_ASSISTANT_VOICE_ID.
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory import media_nodes as mn
from backend.agents.content.factory.schemas import (
    ASSISTANT_ROLE, HeroProfile, Line, Scene, VideoBrief,
)


class _FakeOR:
    """Фейковый OpenRouterMediaClient: пишет пустой файл на dest, помнит input."""

    def __init__(self):
        self.calls = []

    async def create_and_wait(self, *, model, input, max_wait, poll_interval):
        self.calls.append({"model": model, "input": input})
        dest = input["dest"]
        # клиент уже сам кладёт файл на dest — эмулируем
        from pathlib import Path
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(b"fake")
        return dest, "or-id"


def _brief(scenes, cast=None):
    hero = HeroProfile(name="И", appearance="a" * 25, voice_desc="низкий", role="мастер")
    cast = cast or [hero]
    return VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                      style_preset="cinematic", cast=cast, scenes=scenes)


def _gstate(**over):
    base = dict(storyboard_id=None, niche="sto", topic="", video_provider="veo",
                subtitles_enabled=False, brief=None, scene_prompts=[],
                scene_voices=[], ref_frames={}, scene_frames=[], scene_videos=[],
                music_path=None, final_video_path=None, draft_id=None, errors=[],
                image_provider="kie", video_provider_platform="kie",
                audio_provider="kie", video_model="wan-2.6", aspect_ratio="9:16")
    base.update(over)
    return base


def test_voices_node_openrouter_assistant_voice(monkeypatch, tmp_path):
    """Закадр при audio_provider=openrouter → OPENROUTER_ASSISTANT_VOICE_ID."""
    monkeypatch.setattr(mn.cfg, "MEDIA_DIR", tmp_path)
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=2.0, cast_in_scene=[],
               lines=[Line(role=ASSISTANT_ROLE, text="Привет", on_screen=False)])
    brief = _brief([sc])
    fake = _FakeOR()
    monkeypatch.setattr(mn, "openrouter_client", fake)
    # KIE-клиент не должен зваться на OpenRouter-ветке
    kie = AsyncMock()
    out = asyncio.run(mn.generate_voices_node(
        _gstate(brief=brief, audio_provider="openrouter"), client=kie))
    assert fake.calls, "OpenRouter-клиент должен быть вызван"
    assert fake.calls[0]["input"]["voice"] == cfg.OPENROUTER_ASSISTANT_VOICE_ID
    assert fake.calls[0]["input"]["_media"] == "voice"
    assert fake.calls[0]["model"] == cfg.OPENROUTER_AUDIO_MODEL
    kie.create_and_wait.assert_not_called()
    assert out["scene_voices"][0]["lines"][0]["path"] is not None


def test_voices_node_kie_unchanged(monkeypatch, tmp_path):
    """Регресс: audio_provider=kie идёт по прежнему KIE-пути (dialogue+_download)."""
    monkeypatch.setattr(mn.cfg, "MEDIA_DIR", tmp_path)
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=2.0, cast_in_scene=[],
               lines=[Line(role=ASSISTANT_ROLE, text="Привет", on_screen=False)])
    brief = _brief([sc])
    fake = _FakeOR()
    monkeypatch.setattr(mn, "openrouter_client", fake)
    monkeypatch.setattr(mn, "_download", AsyncMock())
    kie = AsyncMock()
    kie.create_and_wait.return_value = ("http://x/v.mp3", "t")
    asyncio.run(mn.generate_voices_node(
        _gstate(brief=brief, audio_provider="kie"), client=kie))
    assert not fake.calls  # OpenRouter не звался
    kie.create_and_wait.assert_called_once()
    call = kie.create_and_wait.call_args
    assert call.kwargs["input"]["dialogue"][0]["voice"] == cfg.ASSISTANT_VOICE_ID


def test_ref_frames_node_openrouter(monkeypatch, tmp_path):
    """image_provider=openrouter → openrouter_client с _media=image по hero.appearance."""
    monkeypatch.setattr(mn.cfg, "MEDIA_DIR", tmp_path)
    brief = _brief([Scene(index=0, visual_desc="v", motion="m", shot_type="общий",
                          duration_sec=2.0, dialogue="Привет", cast_in_scene=["мастер"])])
    fake = _FakeOR()
    monkeypatch.setattr(mn, "openrouter_client", fake)
    kie = AsyncMock()
    out = asyncio.run(mn.ensure_ref_frames_node(
        _gstate(brief=brief, image_provider="openrouter"),
        client=kie, session_factory=MagicMock()))
    assert fake.calls[0]["input"]["_media"] == "image"
    assert fake.calls[0]["input"]["prompt"] == brief.cast[0].appearance
    assert fake.calls[0]["model"] == cfg.OPENROUTER_REF_MODEL
    kie.create_and_wait.assert_not_called()
    assert out["ref_frames"]["мастер"]


def test_scene_frames_node_openrouter(monkeypatch, tmp_path):
    """image_provider=openrouter → openrouter_client с _media=image (реф не передаём)."""
    monkeypatch.setattr(mn.cfg, "MEDIA_DIR", tmp_path)
    brief = _brief([Scene(index=0, visual_desc="v", motion="m", shot_type="общий",
                          duration_sec=2.0,
                          lines=[Line(role="мастер", text="Готово", on_screen=True)],
                          cast_in_scene=["мастер"])])
    fake = _FakeOR()
    monkeypatch.setattr(mn, "openrouter_client", fake)
    up = AsyncMock(return_value="https://cdn/ref.png")
    monkeypatch.setattr(mn, "upload_file", up)
    kie = AsyncMock()
    out = asyncio.run(mn.generate_scene_frames_node(
        _gstate(brief=brief, image_provider="openrouter",
                ref_frames={"мастер": "/tmp/ref.png"}), client=kie))
    assert fake.calls[0]["input"]["_media"] == "image"
    assert "image_url" not in fake.calls[0]["input"]  # v1: реф не передаём OpenRouter
    up.assert_not_called()  # реф не загружаем на OpenRouter-ветке
    kie.create_and_wait.assert_not_called()
    framed = [f for f in out["scene_frames"] if f["path"]]
    assert len(framed) == 1


def test_videos_node_openrouter_silent(monkeypatch, tmp_path):
    """video_provider_platform=openrouter (немая) → _media=video + model_key."""
    monkeypatch.setattr(mn.cfg, "MEDIA_DIR", tmp_path)
    brief = _brief([Scene(index=0, visual_desc="v", motion="m", shot_type="общий",
                          duration_sec=2.0, dialogue=None, cast_in_scene=["мастер"])])
    fake = _FakeOR()
    monkeypatch.setattr(mn, "openrouter_client", fake)
    monkeypatch.setattr(mn, "_silent_start_frame",
                        AsyncMock(return_value="https://cdn/start0.png"))
    kie = AsyncMock()
    st = _gstate(brief=brief, video_provider_platform="openrouter",
                 video_model="seedance-1-5-pro",
                 scene_prompts=[{"index": 0, "provider_prompt": "P", "is_continuity": False}])
    out = asyncio.run(mn.generate_videos_node(st, client=kie))
    assert fake.calls[0]["input"]["_media"] == "video"
    assert fake.calls[0]["input"]["model_key"] == "seedance-1-5-pro"
    assert fake.calls[0]["input"]["image_url"] == "https://cdn/start0.png"
    assert "tail_image_url" not in fake.calls[0]["input"]  # v1: хвост не передаём
    kie.create_and_wait.assert_not_called()
    v0 = next(v for v in out["scene_videos"] if v["index"] == 0)
    assert v0["path"] and v0["muted"] is True


def test_public_media_url_builds_absolute_url(monkeypatch):
    """H3-обход: локальный путь под MEDIA_DIR → абсолютный /media-URL нашего хоста."""
    from pathlib import Path
    from backend.agents.content.factory import media_nodes as mn
    monkeypatch.setattr(mn.settings, "api_base_url", "https://api.aidigitalservice.ru")
    dest = mn.cfg.MEDIA_DIR / "sales_reels" / "silent_start_0.png"
    url = mn._public_media_url(Path(dest))
    assert url == "https://api.aidigitalservice.ru/media/factory/sales_reels/silent_start_0.png"


def test_public_media_url_strips_trailing_slash(monkeypatch):
    from pathlib import Path
    from backend.agents.content.factory import media_nodes as mn
    monkeypatch.setattr(mn.settings, "api_base_url", "https://api.aidigitalservice.ru/")
    dest = mn.cfg.MEDIA_DIR / "legal" / "silent_start_2.png"
    url = mn._public_media_url(Path(dest))
    assert url == "https://api.aidigitalservice.ru/media/factory/legal/silent_start_2.png"


def test_silent_start_frame_openrouter_uses_or_client(monkeypatch, tmp_path):
    """image_provider=openrouter → старт-кадр немой сцены через OpenRouter, не KIE."""
    import asyncio
    from pathlib import Path
    from backend.agents.content.factory import media_nodes as mn

    or_calls, kie_calls = [], []

    class FakeOR:
        async def create_and_wait(self, *, model, input, max_wait, poll_interval):
            or_calls.append(input)
            Path(input["dest"]).parent.mkdir(parents=True, exist_ok=True)
            Path(input["dest"]).write_bytes(b"png")
            return input["dest"], "or-id"

    class FakeKIE:
        async def create_and_wait(self, *, model, input, max_wait, poll_interval):
            kie_calls.append(input)
            return "http://kie/x.png", "kie-id"

    async def _up(p):
        return f"http://host/{Path(p).name}"

    monkeypatch.setattr(mn, "openrouter_client", FakeOR())
    monkeypatch.setattr(mn.cfg, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(mn, "upload_file", _up)

    async def scenario():
        url = await mn._silent_start_frame(
            FakeKIE(), "заезд", "sto", 0, image_provider="openrouter")
        return url

    asyncio.run(scenario())
    assert or_calls and or_calls[0]["_media"] == "image", "должен звать OpenRouter image"
    assert not kie_calls, "KIE-клиент НЕ должен вызываться при openrouter"


def test_silent_start_frame_kie_default_uses_kie(monkeypatch, tmp_path):
    """image_provider=kie (дефолт) → старт-кадр через KIE, регресс."""
    import asyncio
    from pathlib import Path
    from backend.agents.content.factory import media_nodes as mn

    kie_calls = []

    class FakeKIE:
        async def create_and_wait(self, *, model, input, max_wait, poll_interval):
            kie_calls.append(model)
            return "http://kie/x.png", "kie-id"

    async def _dl(url, dest):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(b"png")

    async def _up(p):
        return f"http://host/{Path(p).name}"

    monkeypatch.setattr(mn.cfg, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(mn, "_download", _dl)
    monkeypatch.setattr(mn, "upload_file", _up)

    async def scenario():
        return await mn._silent_start_frame(FakeKIE(), "заезд", "sto", 1)

    asyncio.run(scenario())
    assert kie_calls == [mn.cfg.KIE_REF_MODEL], "KIE-путь по дефолту"
