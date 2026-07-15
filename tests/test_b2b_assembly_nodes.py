from unittest.mock import MagicMock

import pytest
from backend.agents.content.factory import assembly_nodes as an
from backend.agents.content.factory.schemas import HeroProfile, Line, Scene, VideoBrief


def _brief(scenes):
    hero = HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер")
    return VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                      style_preset="cinematic", cast=[hero], scenes=scenes)


def _scene(index, dialogue=None, sfx=None, subtitle=""):
    return Scene(index=index, visual_desc="v", motion="m", shot_type="общий",
                 duration_sec=3.0, dialogue=dialogue, sfx=sfx,
                 subtitle_ru=subtitle, cast_in_scene=["мастер"])


def _gstate(**over):
    base = dict(storyboard_id="sid", niche="sto", topic="ТО", video_provider="veo",
                subtitles_enabled=False, brief=None, scene_prompts=[],
                scene_voices=[], ref_frames={}, scene_frames=[], scene_videos=[],
                music_path=None, final_video_path=None, draft_id=None, errors=[])
    base.update(over)
    return base


def test_assemble_builds_final(monkeypatch):
    cmds = []
    brief = _brief([_scene(0, dialogue=None), _scene(1, dialogue=None)])
    st = _gstate(brief=brief, scene_videos=[
        {"index": 0, "path": "/m/s0.mp4", "task_id": "t0", "status": "ok", "muted": True},
        {"index": 1, "path": "/m/s1.mp4", "task_id": "t1", "status": "ok", "muted": True}],
        music_path="/m/music.mp3")
    out = an.assemble_node(st, run=lambda c: cmds.append(c),
                           probe=lambda p: 3.0)
    assert out["final_video_path"]              # финал собран
    assert len(cmds) >= 3                        # ≥ 2 norm + concat (+music)


def test_assemble_fatal_without_any_video():
    st = _gstate(brief=_brief([_scene(0)]), scene_videos=[
        {"index": 0, "path": None, "status": "failed", "muted": True}])
    with pytest.raises(Exception):
        an.assemble_node(st, run=lambda c: None, probe=lambda p: 3.0)


def test_assemble_skips_failed_scene(monkeypatch):
    cmds = []
    brief = _brief([_scene(0), _scene(1)])
    st = _gstate(brief=brief, scene_videos=[
        {"index": 0, "path": "/m/s0.mp4", "status": "ok", "muted": True},
        {"index": 1, "path": None, "status": "failed", "muted": True}])
    out = an.assemble_node(st, run=lambda c: cmds.append(c), probe=lambda p: 3.0)
    assert out["final_video_path"]
    assert any("scene" in e.lower() or "1" in e for e in out["errors"])  # деградация записана


def test_qa_brightness_flags_black(monkeypatch):
    st = _gstate(final_video_path="/m/final.mp4")
    # YAVG ~0 по всей длине → брак
    out = an.qa_brightness_node(st, probe_yavg=lambda p: [0.1, 0.2, 0.1])
    assert any("ярк" in e.lower() or "black" in e.lower() or "brightness" in e.lower()
               for e in out["errors"])


def test_qa_brightness_ok_when_bright(monkeypatch):
    st = _gstate(final_video_path="/m/final.mp4")
    out = an.qa_brightness_node(st, probe_yavg=lambda p: [120.0, 130.0, 110.0])
    assert out.get("errors", []) == st["errors"]  # без новых ошибок


def _factory():
    def _f():
        s = MagicMock()
        cm = MagicMock()
        cm.__enter__.return_value = s
        cm.__exit__.return_value = None
        return cm
    return _f


def test_persist_prompts_writes_survived(monkeypatch):
    brief = _brief([_scene(0), _scene(1)])
    st = _gstate(brief=brief, video_provider="veo",
                 scene_prompts=[{"index": 0, "provider_prompt": "P0"},
                                {"index": 1, "provider_prompt": "P1"}],
                 scene_videos=[
                     {"index": 0, "path": "/m/s0.mp4", "status": "ok", "muted": True},
                     {"index": 1, "path": None, "status": "failed", "muted": True}])
    added = []
    def _fac():
        s = MagicMock(); s.add = lambda o: added.append(o)
        cm = MagicMock(); cm.__enter__.return_value = s; cm.__exit__.return_value = None
        return cm
    out = an.persist_prompts_node(st, session_factory=_fac)
    assert len(added) == 1      # только снятая сцена 0


def test_persist_draft_creates_and_marks(monkeypatch):
    marks = {}
    monkeypatch.setattr(an, "mark_produced",
                        lambda **kw: marks.update(kw))
    brief = _brief([_scene(0)])
    st = _gstate(brief=brief, storyboard_id="sid-1", final_video_path="/m/final.mp4",
                 scene_videos=[{"index": 0, "path": "/m/s0.mp4", "task_id": "t0",
                                "status": "ok", "muted": True}])
    out = an.persist_draft_node(st, session_factory=_factory())
    assert out["draft_id"]
    assert marks["storyboard_id"] == "sid-1"
    assert marks["draft_id"] == out["draft_id"]


def test_persist_draft_video_status_failed_when_no_final(monkeypatch):
    monkeypatch.setattr(an, "mark_produced", lambda **kw: None)
    st = _gstate(brief=_brief([_scene(0)]), storyboard_id="sid",
                 final_video_path=None,
                 scene_videos=[{"index": 0, "path": None, "status": "failed", "muted": True}])
    out = an.persist_draft_node(st, session_factory=_factory())
    assert out["draft_id"]      # черновик создаётся даже при провале (на ревью)


def test_voiceover_events_collects_offscreen_lines():
    # scene_voices: сцена 0 с закадровой репликой и on_screen-репликой
    scene_voices = [{"index": 0, "lines": [
        {"role": "assistant", "on_screen": False, "path": "vo0.mp3"},
        {"role": "клиент", "on_screen": True, "path": "v0_1.mp3"},
    ]}]
    survived = [{"index": 0, "path": "scene0.mp4"}]
    scene_starts = [0.0]
    events = an._voiceover_events(scene_voices, survived, scene_starts, probe=lambda p: 1.5)
    # ПОВОРОТ: липсинка нет, обе реплики идут в закадр, встык по порядку
    assert events == [("vo0.mp3", 0.0), ("v0_1.mp3", 1.5)]


def test_line_events_sequential_offset_no_overlap():
    # 2 реплики в сцене 0: длительности 2.0 и 3.0; сцена стартует в 0.0
    scene_voices = [{"index": 0, "lines": [
        {"role": "hero", "on_screen": True, "path": "/a.mp3"},
        {"role": "assistant", "on_screen": False, "path": "/b.mp3"},
    ]}]
    survived = [{"index": 0, "path": "/v0.mp4"}]
    durs = {"/a.mp3": 2.0, "/b.mp3": 3.0}
    evs = an._line_events(scene_voices, survived, [0.0], probe=lambda p: durs[p])
    # обе реплики попадают (on_screen НЕ фильтруется), идут встык
    assert [(e["path"], e["start"], e["end"]) for e in evs] == [
        ("/a.mp3", 0.0, 2.0), ("/b.mp3", 2.0, 5.0)]


def test_line_events_monolog_regression():
    # одиночная реплика: start = начало сцены, как раньше
    scene_voices = [{"index": 1, "lines": [
        {"role": "hero", "on_screen": True, "path": "/m.mp3"}]}]
    survived = [{"index": 1, "path": "/v1.mp4"}]
    evs = an._line_events(scene_voices, survived, [4.0], probe=lambda p: 1.5)
    assert [(e["path"], e["start"]) for e in evs] == [("/m.mp3", 4.0)]


def test_line_events_long_lines_no_cross_scene_overlap():
    # РЕГРЕСС smoke #3: реплика (14с) длиннее своей сцены (5с) → голос сцены 1
    # НЕ должен стартовать на её scene_start (5с), пока сцена 0 не договорила (14с).
    scene_voices = [
        {"index": 0, "lines": [{"role": "a", "on_screen": False, "path": "/v0.mp3"}]},
        {"index": 1, "lines": [{"role": "a", "on_screen": False, "path": "/v1.mp3"}]},
        {"index": 2, "lines": [{"role": "a", "on_screen": False, "path": "/v2.mp3"}]},
    ]
    survived = [{"index": 0, "path": "/s0.mp4"},
                {"index": 1, "path": "/s1.mp4"},
                {"index": 2, "path": "/s2.mp4"}]
    durs = {"/v0.mp3": 14.0, "/v1.mp3": 14.0, "/v2.mp3": 8.0}
    scene_starts = [0.0, 5.0, 10.0]   # сцены по ~5с, а реплики по 14с
    evs = an._line_events(scene_voices, survived, scene_starts, probe=lambda p: durs[p])
    starts = [e["start"] for e in evs]
    # встык: 0 → 14 → 28 (а НЕ 0, 5, 10 — иначе наложение)
    assert starts == [0.0, 14.0, 28.0]
    # проверка отсутствия наложения: каждая начинается не раньше конца предыдущей
    for prev, nxt in zip(evs, evs[1:]):
        assert nxt["start"] >= prev["end"]


def test_voiceover_events_uses_line_events():
    scene_voices = [{"index": 0, "lines": [
        {"role": "a", "on_screen": True, "path": "/x.mp3"},
        {"role": "b", "on_screen": False, "path": "/y.mp3"}]}]
    survived = [{"index": 0, "path": "/v.mp4"}]
    evs = an._voiceover_events(scene_voices, survived, [0.0], probe=lambda p: 1.0)
    assert evs == [("/x.mp3", 0.0), ("/y.mp3", 1.0)]


def test_assemble_node_voiceover_sequential(monkeypatch, tmp_path):
    """assemble_node передаёт probe в _voiceover_events → offset последователен."""
    # 1 сцена, 2 реплики по 1с → второй голос сдвинут на 1с (не 0)
    cmds = []
    brief = _brief([_scene(0, dialogue=None)])
    a_path = str(tmp_path / "a.mp3")
    b_path = str(tmp_path / "b.mp3")
    v_path = str(tmp_path / "v.mp4")
    scene_voices = [{"index": 0, "lines": [
        {"role": "a", "on_screen": True, "path": a_path},
        {"role": "b", "on_screen": False, "path": b_path}]}]

    st = _gstate(brief=brief, scene_voices=scene_voices,
                 scene_videos=[{"index": 0, "path": v_path, "status": "ok", "muted": True}])

    # Контракт: assemble_node должен передавать probe в _voiceover_events
    # Проверяем, что _voiceover_events получит кастомный probe (не дефолт)
    captured_probe = []
    orig_voe = an._voiceover_events
    def capturing_voe(sv, survived, ss, probe=an._probe_duration):
        captured_probe.append(probe)
        # Используем stub, чтобы не вызывать ffprobe
        return orig_voe(sv, survived, ss, lambda p: 1.0)
    monkeypatch.setattr(an, "_voiceover_events", capturing_voe)

    # Передаём кастомный probe в assemble_node
    custom_probe = lambda p: 2.5
    an.assemble_node(st, run=lambda c: cmds.append(c), probe=custom_probe)

    # Проверяем, что _voiceover_events был вызван с переданным probe (не дефолтом)
    assert captured_probe, "_voiceover_events не был вызван"
    assert captured_probe[0] is custom_probe, \
        f"assemble_node должен передавать свой probe в _voiceover_events, " \
        f"получили {captured_probe[0]}"


def test_subtitle_scenes_per_line():
    # 2 реплики озвучены → 2 субтитра, тайминг = тайминг голоса (не длина сцены)
    sc = Scene(index=0, visual_desc="x", motion="m", shot_type="общий",
               duration_sec=5.0, cast_in_scene=["hero"], lines=[
                   Line(role="hero", text="Привет", on_screen=True),
                   Line(role="assistant", text="Записал вас", on_screen=False)])
    brief = _brief([sc])
    state = {"brief": brief, "scene_voices": [{"index": 0, "lines": [
        {"role": "hero", "on_screen": True, "path": "/a.mp3"},
        {"role": "assistant", "on_screen": False, "path": "/b.mp3"}]}]}
    survived = [{"index": 0, "path": "/v.mp4"}]
    out = an._subtitle_scenes(state, survived, [0.0], [5.0], probe=lambda p: 2.0)
    assert out == [
        {"start": 0.0, "end": 2.0, "text": "Привет"},
        {"start": 2.0, "end": 4.0, "text": "Записал вас"}]


def test_subtitle_scenes_legacy_subtitle_ru():
    # старый storyboard без озвученных lines, но с subtitle_ru → одна подпись на сцену
    sc = Scene(index=0, visual_desc="x", motion="m", shot_type="общий",
               duration_sec=5.0, subtitle_ru="Итог сцены", cast_in_scene=[], lines=[])
    brief = _brief([sc])
    state = {"brief": brief, "scene_voices": [{"index": 0, "lines": []}]}
    survived = [{"index": 0, "path": "/v.mp4"}]
    out = an._subtitle_scenes(state, survived, [0.0], [5.0], probe=lambda p: 2.0)
    assert out == [{"start": 0.0, "end": 5.0, "text": "Итог сцены"}]


def test_subtitle_scenes_text_matches_voiced_line_not_positional_index():
    # РАССИНХРОН: в сцене 2 реплики, у ПЕРВОЙ path=None (не озвучена — пропущена
    # _line_events), у ВТОРОЙ путь есть. Событие одно — и оно должно нести текст
    # ВТОРОЙ реплики, а не sc.lines[0] (который был бы "Первая" при наивном
    # позиционном сопоставлении по sc.lines).
    sc = Scene(index=0, visual_desc="x", motion="m", shot_type="общий",
               duration_sec=5.0, cast_in_scene=["hero"], lines=[
                   Line(role="hero", text="Первая", on_screen=True),
                   Line(role="assistant", text="Вторая", on_screen=False)])
    brief = _brief([sc])
    state = {"brief": brief, "scene_voices": [{"index": 0, "lines": [
        {"role": "hero", "on_screen": True, "path": None},
        {"role": "assistant", "on_screen": False, "path": "/b.mp3"}]}]}
    survived = [{"index": 0, "path": "/v.mp4"}]
    out = an._subtitle_scenes(state, survived, [0.0], [5.0], probe=lambda p: 2.0)
    assert out == [{"start": 0.0, "end": 2.0, "text": "Вторая"}]


def _state_one_narrator_scene(text):
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=5.0, lines=[Line(role="narrator", text=text)], cast_in_scene=[])
    hero = HeroProfile(name="X", appearance="a"*30, voice_desc="d", role="r", voice_id="Adam")
    brief = VideoBrief(world="w", style_preset="c", scenes=[sc], hero=hero, cast=[hero],
                       niche="sales_reels", topic="t")
    scene_voices = [{"index": 0, "lines": [{"role": "narrator", "on_screen": False, "path": "/v0.mp3"}]}]
    return {"brief": brief, "scene_voices": scene_voices, "niche": "sales_reels"}


def test_subtitle_scenes_splits_into_phrases():
    # 6 слов, max 3/фраза → 2 события; голос сцены 6с → окна пропорциональны словам
    state = _state_one_narrator_scene("раз два три четыре пять шесть")
    survived = [{"index": 0, "path": "/vid0.mp4"}]
    out = an._subtitle_scenes(state, survived, [0.0], [6.0], probe=lambda p: 6.0)
    assert len(out) == 2
    assert out[0]["text"] == "раз два три"
    assert out[1]["text"] == "четыре пять шесть"
    # окна пропорциональны словам (тут поровну по 3 слова → по 3с)
    assert abs((out[0]["end"] - out[0]["start"]) - 3.0) < 0.1
    # первое окно стартует с начала голоса сцены, последнее кончается на конце голоса
    assert abs(out[0]["start"] - 0.0) < 0.01
    assert abs(out[-1]["end"] - 6.0) < 0.1


def test_subtitle_scenes_window_proportional_to_words():
    # «раз» (1 слово) vs «двадцать четыре часа семь» (4 слова, max_words=4) → окна ∝ словам
    state = _state_one_narrator_scene("раз двадцать четыре часа семь")
    survived = [{"index": 0, "path": "/vid0.mp4"}]
    # max_words по умолчанию 3: «раз двадцать четыре» + «часа семь» → 3 и 2 слова
    out = an._subtitle_scenes(state, survived, [0.0], [5.0], probe=lambda p: 5.0)
    w0 = out[0]["end"] - out[0]["start"]
    w1 = out[1]["end"] - out[1]["start"]
    # 3 слова vs 2 слова → w0/w1 ≈ 3/2
    assert w0 > w1


def test_assemble_appends_outro_scene(monkeypatch, tmp_path):
    from backend.agents.content.factory import media_config as cfg
    calls = []

    def fake_run(cmd):
        calls.append(cmd)

    def fake_probe(path):
        return 3.5 if "outro" in path else 5.0

    # эмблема существует
    emblem = tmp_path / "outro_emblem.png"
    emblem.write_bytes(b"\x89PNG")
    monkeypatch.setattr(cfg, "OUTRO_ENABLED", True)
    monkeypatch.setattr(cfg, "OUTRO_EMBLEM_PATH", emblem)
    monkeypatch.setattr(cfg, "MEDIA_DIR", tmp_path)

    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=5.0, lines=[Line(role="narrator", text="боль")], cast_in_scene=[])
    hero = HeroProfile(name="X", appearance="a"*30, voice_desc="d", role="r", voice_id="Adam")
    brief = VideoBrief(world="w", style_preset="c", scenes=[sc], hero=hero, cast=[hero],
                       niche="sales_reels", topic="t")
    state = {"brief": brief, "niche": "sales_reels", "errors": [],
             "scene_videos": [{"index": 0, "path": str(tmp_path/"v0.mp4"), "muted": True}],
             "scene_voices": [{"index": 0, "lines": [{"role": "narrator", "on_screen": False, "path": None}]}],
             "scene_prompts": [], "music_path": None, "subtitles_enabled": False,
             "aspect_ratio": "9:16", "mode": "sales_reels", "final_video_path": None}
    an.assemble_node(state, run=fake_run, probe=fake_probe)
    # среди вызовов ffmpeg есть build_outro_cmd (loop эмблемы)
    assert any("outro_emblem.png" in " ".join(c) for c in calls)
    # аутро прошло через нормализацию (build_norm_cmd) — есть norm-вызов с outro-источником
    joined_all = [" ".join(c) for c in calls]
    assert any("outro" in j and "scale=720:1280" in j for j in joined_all)
