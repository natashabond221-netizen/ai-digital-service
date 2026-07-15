"""Тесты констант конфига медиа B2a."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.agents.content.factory import media_config as mc
from backend.agents.content.factory import media_nodes as mn
from backend.agents.content.factory.media_state import GeneratorState
from backend.agents.content.factory.schemas import (
    ASSISTANT_ROLE, HeroProfile, Line, Scene, VideoBrief,
)
from backend.agents.content.factory import ffmpeg_util


def test_media_config_has_models():
    for name in ("KIE_REF_MODEL", "KIE_SCENE_FRAME_MODEL", "KIE_AVATAR_MODEL",
                 "TTS_MODEL", "SUNO_MODEL"):
        assert isinstance(getattr(mc, name), str) and getattr(mc, name)


def test_media_config_has_kling_silent_model():
    assert mc.KIE_SILENT_VIDEO_MODEL == "kling/v2-5-turbo-image-to-video-pro"
    assert isinstance(mc.KLING_NEGATIVE_PROMPT, str) and mc.KLING_NEGATIVE_PROMPT
    assert 0.0 <= mc.KLING_CFG_SCALE <= 1.0
    assert mc.DEFAULT_VIDEO_PROVIDER == "kling"


def test_video_max_wait_from_env(monkeypatch):
    monkeypatch.setenv("FACTORY_VIDEO_MAX_WAIT", "777")
    import importlib
    importlib.reload(mc)
    assert mc.VIDEO_MAX_WAIT == 777
    monkeypatch.delenv("FACTORY_VIDEO_MAX_WAIT", raising=False)
    importlib.reload(mc)
    assert mc.VIDEO_MAX_WAIT == 600


def test_tts_contract_constants():
    # доказанный контракт ElevenLabs: dialogue-модель + конкретный voice_id + язык
    assert mc.TTS_MODEL == "elevenlabs/text-to-dialogue-v3"
    assert mc.TTS_VOICE != "default" and mc.TTS_VOICE
    assert mc.TTS_LANGUAGE == "ru"


def test_suno_needs_callback():
    assert mc.SUNO_CALLBACK_URL.startswith("http")


def test_media_dir_is_path():
    from pathlib import Path
    assert isinstance(mc.MEDIA_DIR, Path)


def test_generator_state_keys():
    """TypedDict: проверяем аннотации."""
    keys = set(GeneratorState.__annotations__.keys())
    assert {"storyboard_id", "brief", "scene_voices", "ref_frames",
            "scene_frames", "scene_videos", "music_path",
            "final_video_path", "draft_id", "errors"} <= keys


def test_extract_last_frame_graceful_on_missing_file(tmp_path):
    """Graceful: отсутствие входа → None без запуска ffmpeg."""
    out = ffmpeg_util.extract_last_frame(str(tmp_path / "nope.mp4"),
                                         str(tmp_path / "frame.png"))
    assert out is None


def test_on_screen_line_returns_the_single_speaker():
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=2.0, cast_in_scene=["клиент"],
               lines=[Line(role=ASSISTANT_ROLE, text="а", on_screen=False),
                      Line(role="клиент", text="б", on_screen=True)])
    ln = mn._on_screen_line(sc)
    assert ln is not None and ln.role == "клиент"


def test_on_screen_line_none_when_all_offscreen():
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=2.0, cast_in_scene=[],
               lines=[Line(role=ASSISTANT_ROLE, text="а", on_screen=False)])
    assert mn._on_screen_line(sc) is None


def _brief(scenes):
    hero = HeroProfile(name="И", appearance="a"*25, voice_desc="низкий", role="мастер")
    return VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                      style_preset="cinematic", cast=[hero], scenes=scenes)


def _scene(index, dialogue=None):
    return Scene(index=index, visual_desc="v", motion="m", shot_type="общий",
                 duration_sec=2.0, dialogue=dialogue, cast_in_scene=["мастер"])


def _gstate(**over):
    base = dict(storyboard_id=None, niche="sto", topic="", video_provider="veo",
                subtitles_enabled=False, brief=None, scene_prompts=[],
                scene_voices=[], ref_frames={}, scene_frames=[], scene_videos=[],
                music_path=None, final_video_path=None, draft_id=None, errors=[])
    base.update(over)
    return base


def _repo_returns(monkeypatch, value):
    monkeypatch.setattr(mn, "load_approved", lambda **kw: value)


def test_load_storyboard_fills_state(monkeypatch):
    brief = _brief([_scene(0)])
    _repo_returns(monkeypatch, {
        "id": "sid-1", "niche": "sto", "topic": "ТО", "video_provider": "veo",
        "subtitles_enabled": True, "brief": brief,
        "image_provider": "kie", "video_provider_platform": "kie",
        "audio_provider": "kie", "video_model": "wan-2.6",
        "scene_prompts": [{"index": 0, "provider_prompt": "p"}]})
    out = mn.load_storyboard_node(_gstate(), session_factory=MagicMock())
    assert out["storyboard_id"] == "sid-1"
    assert out["topic"] == "ТО" and out["video_provider"] == "veo"
    assert isinstance(out["brief"], VideoBrief)


def test_load_storyboard_fatal_when_none(monkeypatch):
    _repo_returns(monkeypatch, None)
    with pytest.raises(ValueError):
        mn.load_storyboard_node(_gstate(), session_factory=MagicMock())


def test_generate_voices_only_dialogue_scenes(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет"), _scene(1, dialogue=None)])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/voice.mp3", "task-v")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    out = asyncio.run(mn.generate_voices_node(_gstate(brief=brief), client=client))
    voiced = [sc for sc in out["scene_voices"] if sc["lines"] and sc["lines"][0]["path"]]
    assert len(voiced) == 1 and voiced[0]["index"] == 0  # только сцена с dialogue → lines
    assert client.create_and_wait.call_count == 1


def test_generate_voices_graceful_on_failure(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет")])
    client = AsyncMock()
    client.create_and_wait.side_effect = RuntimeError("tts down")
    out = asyncio.run(mn.generate_voices_node(_gstate(brief=brief), client=client))
    assert out["scene_voices"][0]["lines"][0]["path"] is None
    assert any("voice" in e.lower() for e in out["errors"])


def test_ensure_ref_frames_generates_per_role(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет")])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/ref.png", "t-ref")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    out = asyncio.run(mn.ensure_ref_frames_node(
        _gstate(brief=brief), client=client, session_factory=MagicMock()))
    assert "мастер" in out["ref_frames"]
    assert client.create_and_wait.call_count == 1  # один персонаж


def test_ensure_ref_frames_graceful(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет")])
    client = AsyncMock()
    client.create_and_wait.side_effect = RuntimeError("nano down")
    out = asyncio.run(mn.ensure_ref_frames_node(
        _gstate(brief=brief), client=client, session_factory=MagicMock()))
    assert out["ref_frames"] == {}  # ничего не собрали, но не упали
    assert any("ref" in e.lower() for e in out["errors"])


def test_scene_frames_only_talking_scenes(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет"), _scene(1, dialogue=None)])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/frame.png", "t-f")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/ref.png"))
    out = asyncio.run(mn.generate_scene_frames_node(
        _gstate(brief=brief, ref_frames={"мастер": "/tmp/ref.png"}), client=client))
    framed = [f for f in out["scene_frames"] if f["path"]]
    assert len(framed) == 1 and framed[0]["index"] == 0  # только говорящая


def test_scene_frames_prompt_keeps_face(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет")])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/frame.png", "t-f")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/ref.png"))
    asyncio.run(mn.generate_scene_frames_node(
        _gstate(brief=brief, ref_frames={"мастер": "/tmp/ref.png"}), client=client))
    prompt = client.create_and_wait.call_args.kwargs["input"]["prompt"]
    assert "лицо" in prompt.lower()  # инструкция сохранить лицо обязательна
    # референс загружен как публичный URL, а не локальный путь
    assert client.create_and_wait.call_args.kwargs["input"]["image_url"] == "https://cdn/ref.png"


def _index(lst, i):
    return next(x for x in lst if x["index"] == i)


def test_videos_talking_uses_avatar(monkeypatch, tmp_path):
    # sales_reels: даже говорящая (on_screen) сцена больше не Avatar — липсинка
    # нет, всё немое видео (закадр+субтитры). Avatar остаётся только music_clip.
    brief = _brief([_scene(0, dialogue="Привет")])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/v0.mp4", "t0")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "_silent_start_frame",
                        AsyncMock(return_value="https://cdn/start0.png"))
    monkeypatch.setattr(mn.cfg, "MEDIA_DIR", tmp_path)
    st = _gstate(brief=brief, scene_frames=[{"index": 0, "path": "/tmp/f0.png"}],
                 scene_voices=[{"index": 0, "lines": [
                     {"role": "мастер", "on_screen": True, "path": "/tmp/voice0.mp3"}]}])
    out = asyncio.run(mn.generate_videos_node(st, client=client))
    v0 = _index(out["scene_videos"], 0)
    assert v0["path"] and v0["muted"] is True   # немой клип, не avatar
    call = client.create_and_wait.call_args
    assert call.kwargs["model"] == mn.cfg.KIE_SILENT_VIDEO_MODEL


def test_sales_reels_on_screen_line_still_silent(monkeypatch, tmp_path):
    # sales_reels-сцена с on_screen-репликой → НЕ Avatar, а Kling silent
    brief = _brief([_scene(0, dialogue="Привет")])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/v0.mp4", "t0")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "_silent_start_frame",
                        AsyncMock(return_value="https://cdn/start0.png"))
    monkeypatch.setattr(mn.cfg, "MEDIA_DIR", tmp_path)
    st = _gstate(brief=brief, scene_frames=[{"index": 0, "path": "/tmp/f0.png"}],
                 scene_voices=[{"index": 0, "lines": [
                     {"role": "мастер", "on_screen": True, "path": "/tmp/voice0.mp3"}]}])
    out = asyncio.run(mn.generate_videos_node(st, client=client))
    v0 = _index(out["scene_videos"], 0)
    assert v0["muted"] is True
    call = client.create_and_wait.call_args
    assert call.kwargs["model"] == mn.cfg.KIE_SILENT_VIDEO_MODEL
    assert call.kwargs["model"] != mn.cfg.KIE_AVATAR_MODEL


def test_music_clip_sung_on_screen_still_uses_avatar(monkeypatch):
    # регресс-страховка: music_clip с sung_on_screen=True по-прежнему Avatar
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="общий",
               duration_sec=2.0, dialogue="ла-ла", cast_in_scene=["мастер"],
               sung_on_screen=True)
    brief = _brief([sc])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/v0.mp4", "t0")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(side_effect=[
        "https://cdn/f0.png", "https://cdn/seg0.mp3"]))
    monkeypatch.setattr(mn, "_run_ffmpeg", MagicMock())
    st = _gstate(brief=brief, mode="music_clip", music_path="/tmp/track.mp3",
                 scene_frames=[{"index": 0, "path": "/tmp/f0.png"}])
    out = asyncio.run(mn.generate_videos_node(st, client=client))
    call = client.create_and_wait.call_args
    assert call.kwargs["model"] == mn.cfg.KIE_AVATAR_MODEL
    v0 = _index(out["scene_videos"], 0)
    assert v0["path"] is not None


def test_silent_start_frame_generates_and_uploads(monkeypatch):
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/f.png", "t-f")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/start.png"))
    url = asyncio.run(mn._silent_start_frame(client, "заезд машины", "sto", 3))
    assert url == "https://cdn/start.png"
    call = client.create_and_wait.call_args
    assert call.kwargs["model"] == mn.cfg.KIE_REF_MODEL
    assert call.kwargs["input"]["prompt"] == "заезд машины"
    assert call.kwargs["input"]["output_format"] == "png"


def test_videos_silent_uses_kling(monkeypatch):
    brief = _brief([_scene(0, dialogue=None)])
    client = AsyncMock()
    # немая сцена теперь идёт через KieClient.create_and_wait (Kling), НЕ veo
    client.create_and_wait.return_value = ("http://x/v0.mp4", "kling-t0")
    monkeypatch.setattr(mn, "_silent_start_frame",
                        AsyncMock(return_value="https://cdn/start0.png"))
    monkeypatch.setattr(mn, "_download", AsyncMock())
    st = _gstate(brief=brief, video_provider="kling",
                 scene_prompts=[{"index": 0, "provider_prompt": "P", "is_continuity": False}])
    out = asyncio.run(mn.generate_videos_node(st, client=client))
    v0 = _index(out["scene_videos"], 0)
    assert v0["muted"] is True                       # немая → muted
    assert v0["task_id"] == "kling-t0"               # Kling отдаёт реальный task_id
    call = client.create_and_wait.call_args
    assert call.kwargs["model"] == mn.cfg.KIE_SILENT_VIDEO_MODEL
    assert call.kwargs["input"]["image_url"] == "https://cdn/start0.png"
    assert "tail_image_url" not in call.kwargs["input"]   # нет continuity
    assert call.kwargs["input"]["duration"] == "5"


def test_videos_graceful_on_failure(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет")])
    client = AsyncMock()
    client.create_and_wait.side_effect = RuntimeError("kie 500")
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/x"))
    st = _gstate(brief=brief, scene_frames=[{"index": 0, "path": "/tmp/f0.png"}],
                 scene_voices=[{"index": 0, "lines": [
                     {"role": "мастер", "on_screen": True, "path": "/tmp/voice0.mp3"}]}])
    out = asyncio.run(mn.generate_videos_node(st, client=client))
    v0 = _index(out["scene_videos"], 0)
    assert v0["path"] is None and v0["status"] == "failed"
    assert any("video" in e.lower() for e in out["errors"])


def test_videos_continuity_uses_tail_image(monkeypatch):
    # обе сцены немые → continuity: last-frame сцены 0 идёт как tail_image_url сцены 1
    brief = _brief([_scene(0, dialogue=None), _scene(1, dialogue=None)])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/v.mp4", "kt")
    monkeypatch.setattr(mn, "_silent_start_frame",
                        AsyncMock(return_value="https://cdn/start.png"))
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/tail.png"))
    monkeypatch.setattr(mn, "extract_last_frame", lambda video, dest: "/tmp/last.png")
    st = _gstate(brief=brief, video_provider="kling", scene_prompts=[
        {"index": 0, "provider_prompt": "P0", "is_continuity": False},
        {"index": 1, "provider_prompt": "P1", "is_continuity": True}])
    out = asyncio.run(mn.generate_videos_node(st, client=client))
    # сцена 1 (continuity) должна получить tail_image_url = uploaded last-frame
    inputs = [c.kwargs["input"] for c in client.create_and_wait.call_args_list]
    assert any(i.get("tail_image_url") == "https://cdn/tail.png" for i in inputs)


def test_videos_no_continuity_across_class_boundary(monkeypatch):
    # music_clip: поющая в кадре (0, avatar) → немая continuity (1): last-frame
    # НЕ берётся из avatar-лица (sales_reels больше не знает avatar-сцен вовсе).
    sc0 = Scene(index=0, visual_desc="v", motion="m", shot_type="общий",
                duration_sec=2.0, dialogue="ла-ла", cast_in_scene=["мастер"],
                sung_on_screen=True)
    sc1 = _scene(1, dialogue=None)
    brief = _brief([sc0, sc1])
    client = AsyncMock()
    # сцена 0 (avatar) и сцена 1 (Kling) — обе через create_and_wait
    client.create_and_wait.return_value = ("http://x/v.mp4", "t")
    monkeypatch.setattr(mn, "_silent_start_frame",
                        AsyncMock(return_value="https://cdn/start.png"))
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/x"))
    monkeypatch.setattr(mn, "_run_ffmpeg", MagicMock())
    called = {}
    monkeypatch.setattr(mn, "extract_last_frame",
                        lambda v, d: called.setdefault("hit", True))
    st = _gstate(brief=brief, mode="music_clip", music_path="/tmp/track.mp3",
                 video_provider="kling",
                 scene_frames=[{"index": 0, "path": "/tmp/f0.png"}],
                 scene_prompts=[
                     {"index": 0, "provider_prompt": "P0", "is_continuity": False},
                     {"index": 1, "provider_prompt": "P1", "is_continuity": True}])
    out = asyncio.run(mn.generate_videos_node(st, client=client))
    v0 = _index(out["scene_videos"], 0)
    assert v0["path"] and v0["status"] == "ok"  # avatar-сцена реально сгенерилась
    assert "hit" not in called  # avatar-сцена сбросила prev_silent_path


def test_music_graceful(monkeypatch):
    brief = _brief([_scene(0)])
    monkeypatch.setattr(mn, "generate_music_suno",
                        AsyncMock(side_effect=RuntimeError("suno down")))
    out = asyncio.run(mn.generate_music_node(_gstate(brief=brief)))
    assert out["music_path"] is None
    assert any("music" in e.lower() for e in out["errors"])


def test_music_success(monkeypatch):
    brief = _brief([_scene(0)])
    monkeypatch.setattr(mn, "generate_music_suno",
                        AsyncMock(return_value="http://x/music.mp3"))
    monkeypatch.setattr(mn, "_download", AsyncMock())
    out = asyncio.run(mn.generate_music_node(_gstate(brief=brief)))
    assert out["music_path"]


def test_voice_cast_groups_and_fallback():
    # каждая группа — непустой список voice_id (строки)
    for group in ("female_young", "female_adult", "male_young", "male_adult",
                  "female_child", "male_child"):
        ids = mc.VOICE_CAST[group]
        assert isinstance(ids, list) and ids and all(isinstance(v, str) and v for v in ids)
    # fallback — конкретное имя-голос из каталога ElevenLabs v3 (не hex-id, не легаси
    # EkK5). Намеренно нейтральный/андрогинный и ВНЕ групп каста, чтобы не «красить»
    # неопределённый пол ни мужским, ни женским тембром.
    assert isinstance(mc.VOICE_FALLBACK, str) and mc.VOICE_FALLBACK
    assert mc.VOICE_FALLBACK != mc.TTS_VOICE


def test_voices_use_speaker_voice_id(monkeypatch):
    # два разных говорящих в соседних сценах → два разных voice (Дефект 3)
    fem = HeroProfile(name="Аня", appearance="a"*25, voice_desc="v", role="клиент",
                      gender="female", age="young", voice_id="FEM1")
    male = HeroProfile(name="Иван", appearance="b"*25, voice_desc="v", role="мастер",
                       gender="male", age="adult", voice_id="MALE1")
    s0 = Scene(index=0, visual_desc="v", motion="m", shot_type="общий",
               duration_sec=2.0, dialogue="Здравствуйте", cast_in_scene=["мастер"])
    s1 = Scene(index=1, visual_desc="v", motion="m", shot_type="общий",
               duration_sec=2.0, dialogue="Добрый день", cast_in_scene=["клиент"])
    brief = VideoBrief(niche="sto", topic="ТО", hero=male, world="W",
                       style_preset="cinematic", cast=[male, fem], scenes=[s0, s1])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/v.mp3", "t")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    asyncio.run(mn.generate_voices_node(_gstate(brief=brief, niche="sto"), client=client))
    used = [c.kwargs["input"]["dialogue"][0]["voice"]
            for c in client.create_and_wait.call_args_list]
    assert used == ["MALE1", "FEM1"]  # голос по говорящему каждой сцены


def test_voices_fallback_when_no_voice_id(monkeypatch):
    hero = HeroProfile(name="X", appearance="a"*25, voice_desc="v", role="мастер")  # voice_id=""
    s0 = Scene(index=0, visual_desc="v", motion="m", shot_type="общий",
               duration_sec=2.0, dialogue="Тест", cast_in_scene=["мастер"])
    brief = VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                       style_preset="cinematic", cast=[hero], scenes=[s0])
    client = AsyncMock(); client.create_and_wait.return_value = ("http://x/v.mp3", "t")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    asyncio.run(mn.generate_voices_node(_gstate(brief=brief, niche="sto"), client=client))
    voice = client.create_and_wait.call_args.kwargs["input"]["dialogue"][0]["voice"]
    assert voice == mc.VOICE_FALLBACK


def test_assistant_voice_id_is_catalog_name():
    # бренд-голос ассистента — ИМЯ из выверенного каталога, НЕ hex-id (иначе 422)
    all_names = {n for names in mc.VOICE_CAST.values() for n in names}
    all_names.add(mc.VOICE_FALLBACK)
    assert mc.ASSISTANT_VOICE_ID in all_names


class _FakeTTS:
    """Фейковый KieClient: запоминает voice каждого вызова, отдаёт фиктивный url."""
    def __init__(self):
        self.calls = []

    async def create_and_wait(self, *, model, input, max_wait, poll_interval):
        voice = input["dialogue"][0]["voice"]
        self.calls.append(voice)
        return (f"http://x/{voice}.mp3", "task")


def _brief_one_scene(lines, cast):
    hero = cast[0]
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=2.0, cast_in_scene=[h.role for h in cast if h.role != ASSISTANT_ROLE],
               lines=lines)
    return VideoBrief(niche="auto", topic="t", hero=hero, world="w",
                      style_preset="cinematic", cast=cast, scenes=[sc])


def _state(brief):
    return {"brief": brief, "niche": "auto", "errors": [],
            "scene_voices": [], "audio_retry_indices": []}


def test_voice_picked_by_speaker_not_first_in_cast(monkeypatch):
    # в кадре двое; говорит мастер (второй). Голос — мастера, НЕ девушки (первой)
    async def _no_download(url, dest):
        return None
    monkeypatch.setattr(mn, "_download", _no_download)
    girl = HeroProfile(name="Аня", appearance="x" * 30, voice_desc="v", role="девушка", voice_id="Sarah")
    master = HeroProfile(name="Пётр", appearance="x" * 30, voice_desc="v", role="мастер", voice_id="Adam")
    lines = [Line(role="мастер", text="Готово", on_screen=True)]
    brief = _brief_one_scene(lines, [girl, master])
    brief.scenes[0].cast_in_scene = ["девушка", "мастер"]
    client = _FakeTTS()
    out = asyncio.run(mn.generate_voices_node(_state(brief), client=client))
    assert client.calls == ["Adam"]  # голос мастера, не Sarah
    scene = out["scene_voices"][0]
    assert scene["index"] == 0
    assert scene["lines"][0]["role"] == "мастер"
    assert scene["lines"][0]["path"] is not None


def test_assistant_line_uses_brand_voice(monkeypatch):
    async def _no_download(url, dest):
        return None
    monkeypatch.setattr(mn, "_download", _no_download)
    client = _FakeTTS()
    client_person = HeroProfile(name="Аня", appearance="x" * 30, voice_desc="v", role="клиент", voice_id="Sarah")
    lines = [Line(role=ASSISTANT_ROLE, text="Записал", on_screen=False),
             Line(role="клиент", text="Спасибо", on_screen=True)]
    brief = _brief_one_scene(lines, [client_person])
    out = asyncio.run(mn.generate_voices_node(_state(brief), client=client))
    assert client.calls == [mc.ASSISTANT_VOICE_ID, "Sarah"]
    lns = out["scene_voices"][0]["lines"]
    assert lns[0]["on_screen"] is False and lns[0]["role"] == ASSISTANT_ROLE
    assert lns[1]["on_screen"] is True


def test_scene_frame_picked_by_speaker_not_first_in_cast(monkeypatch):
    # в кадре двое: [девушка, мастер]; говорит мастер. Reference-кадр — мастера,
    # НЕ девушки (первой в cast_in_scene) — иначе Kling Avatar анимирует не то
    # лицо под голос/липсинк говорящего (ревью Task 6).
    girl = HeroProfile(name="Аня", appearance="x" * 30, voice_desc="v", role="девушка")
    master = HeroProfile(name="Пётр", appearance="x" * 30, voice_desc="v", role="мастер")
    lines = [Line(role="мастер", text="Готово", on_screen=True)]
    brief = _brief_one_scene(lines, [girl, master])
    brief.scenes[0].cast_in_scene = ["девушка", "мастер"]
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/frame.png", "t-f")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/ref.png"))
    ref_frames = {"девушка": "passport_g.png", "мастер": "passport_m.png"}
    asyncio.run(mn.generate_scene_frames_node(
        _gstate(brief=brief, ref_frames=ref_frames), client=client))
    uploaded_ref = mn.upload_file.call_args.args[0]
    assert uploaded_ref == "passport_m.png"  # референс мастера, не девушки


def test_narrator_line_uses_narrator_voice(monkeypatch):
    from backend.agents.content.factory.schemas import NARRATOR_ROLE
    async def fake_dl(url, dest):
        return None
    monkeypatch.setattr(mn, "_download", fake_dl)
    hero = HeroProfile(name="X", appearance="a"*30, voice_desc="d", role="мастер", voice_id="Adam")
    sc = Scene(index=0, visual_desc="боль", motion="наезд", shot_type="средний",
               duration_sec=5.0, lines=[Line(role=NARRATOR_ROLE, text="Заявки теряются каждый день")],
               cast_in_scene=[])
    brief = VideoBrief(world="w", style_preset="cinematic", scenes=[sc], hero=hero, cast=[hero],
                       niche="sales_reels", topic="t")
    captured = {}
    class FakeClient:
        async def create_and_wait(self, *, model, input, max_wait, poll_interval):
            captured["voice"] = input["dialogue"][0]["voice"]
            return "http://x/v.mp3", {}
    state = {"brief": brief, "niche": "sales_reels", "errors": [], "scene_voices": [], "audio_retry_indices": []}
    asyncio.run(mn.generate_voices_node(state, client=FakeClient()))
    assert captured["voice"] == mc.NARRATOR_VOICE_ID
