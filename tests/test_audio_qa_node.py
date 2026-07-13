import asyncio
from unittest.mock import AsyncMock
from backend.agents.content.factory import media_nodes as mn
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.schemas import (
    ASSISTANT_ROLE, HeroProfile, Line, Scene, VideoBrief,
)


def _brief(scenes):
    hero = HeroProfile(name="Мастер", role="мастер", gender="male", age="adult",
                       appearance="a", voice_desc="d", voice_id="Adam")
    return VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                      style_preset="cinematic", cast=[hero], scenes=scenes)


def _scene(index, dialogue=None):
    lines = [Line(role="мастер", text=dialogue, on_screen=True)] if dialogue else []
    return Scene(index=index, visual_desc="v", motion="m", shot_type="общий",
                 duration_sec=2.0, lines=lines, cast_in_scene=["мастер"])


def _voice(index, path):
    return {"index": index, "lines": [{"role": "мастер", "on_screen": True, "path": path}]}


def _state(brief, scene_voices, budget=3, scores=None, attempts=None):
    return {
        "storyboard_id": "sb", "niche": "test", "topic": "", "video_provider": "veo",
        "subtitles_enabled": False, "aspect_ratio": "9:16", "mode": "sales_reels",
        "brief": brief, "scene_prompts": [], "scene_voices": scene_voices,
        "ref_frames": {}, "scene_frames": [], "scene_videos": [], "music_path": None,
        "final_video_path": None, "draft_id": None, "errors": [],
        "scene_scores": [], "qa_retry_budget": 4, "retry_indices": [], "scene_attempts": {},
        "audio_scores": scores or [], "audio_qa_budget": budget,
        "audio_retry_indices": [], "audio_scene_attempts": attempts or {},
    }


def _judge(verdict, score=0.5):
    def j(audio_path, expected_text, **kw):
        return {"score": score, "verdict": verdict, "transcript": "x"}
    return j


def test_mismatch_marks_scene_for_retry():
    brief = _brief([_scene(0, dialogue="Привет мир")])
    state = _state(brief, [_voice(0, "voice_0.mp3")])
    out = asyncio.run(mn.audio_qa_node(state, judge=_judge("reject", 0.2)))
    assert 0 in out["audio_retry_indices"]
    assert out["audio_qa_budget"] == 2
    assert out["audio_scene_attempts"][0] == 1
    assert mn._route_after_audio_qa({**state, **out}) == "generate_voices"


def test_match_passes():
    brief = _brief([_scene(0, dialogue="Привет мир")])
    state = _state(brief, [_voice(0, "voice_0.mp3")])
    out = asyncio.run(mn.audio_qa_node(state, judge=_judge("ok", 0.9)))
    assert out["audio_retry_indices"] == []
    assert mn._route_after_audio_qa({**state, **out}) == "ensure_ref_frames"


def test_stt_unavailable_passthrough():
    # judge вернул ok со score=порог (STT None внутри judge_voice) → не блокируем
    brief = _brief([_scene(0, dialogue="Привет мир")])
    state = _state(brief, [_voice(0, "voice_0.mp3")])
    out = asyncio.run(mn.audio_qa_node(state, judge=_judge("ok", 0.6)))
    assert out["audio_retry_indices"] == []


def test_budget_exhausted_accepts_with_audit():
    brief = _brief([_scene(0, dialogue="Привет мир")])
    state = _state(brief, [_voice(0, "voice_0.mp3")], budget=0)
    out = asyncio.run(mn.audio_qa_node(state, judge=_judge("reject", 0.1)))
    assert out["audio_retry_indices"] == []                  # бюджета нет
    assert any("audio_qa[0.0]" in e for e in out["errors"])    # аудит-запись


def test_max_attempts_per_scene():
    brief = _brief([_scene(0, dialogue="Привет мир")])
    state = _state(brief, [_voice(0, "voice_0.mp3")],
                   budget=3, attempts={0: 1})   # уже была 1 попытка (макс 2)
    out = asyncio.run(mn.audio_qa_node(state, judge=_judge("reject", 0.1)))
    assert out["audio_retry_indices"] == []                  # 1+1 == MAX → не ретраим
    assert any("audio_qa[0.0]" in e for e in out["errors"])


def test_disabled_passthrough(monkeypatch):
    monkeypatch.setattr(mn.cfg, "AUDIO_QA_ENABLED", False)
    brief = _brief([_scene(0, dialogue="Привет мир")])
    state = _state(brief, [_voice(0, "voice_0.mp3")])
    out = asyncio.run(mn.audio_qa_node(state))
    assert out.get("audio_retry_indices", []) == []
    assert mn._route_after_audio_qa({**state, **out}) == "ensure_ref_frames"


def test_scene_without_dialogue_skipped():
    called = {"n": 0}
    def j(audio_path, expected_text, **kw):
        called["n"] += 1
        return {"score": 0.1, "verdict": "reject", "transcript": "x"}
    brief = _brief([_scene(0, dialogue=None)])
    state = _state(brief, [{"index": 0, "lines": []}])
    out = asyncio.run(mn.audio_qa_node(state, judge=j))
    assert called["n"] == 0                                  # судью не звали
    assert out["audio_retry_indices"] == []


def test_missing_voice_path_skipped():
    called = {"n": 0}
    def j(audio_path, expected_text, **kw):
        called["n"] += 1
        return {"score": 0.1, "verdict": "reject", "transcript": "x"}
    brief = _brief([_scene(0, dialogue="Привет")])
    state = _state(brief, [_voice(0, None)])                  # TTS упал ранее
    out = asyncio.run(mn.audio_qa_node(state, judge=j))
    assert called["n"] == 0
    assert out["audio_retry_indices"] == []


def test_voices_retry_only_marked_indices(monkeypatch):
    brief = _brief([_scene(0, dialogue="Первая"), _scene(1, dialogue="Вторая")])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/voice.mp3", "t")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    state = _state(brief, [{"index": 0, "path": "voice_0.mp3"},
                           {"index": 1, "path": "voice_1.mp3"}])
    state["audio_retry_indices"] = [1]                 # перегенерить только сцену 1
    out = asyncio.run(mn.generate_voices_node(state, client=client))
    assert client.create_and_wait.call_count == 1      # только сцена 1
    by_idx = {v["index"]: v for v in out["scene_voices"]}
    assert by_idx[0]["path"] == "voice_0.mp3"          # сцена 0 сохранена как была


def _brief_two_line_scene():
    # ВАЖНО: HeroProfile требует voice_desc (поле без дефолта)
    client = HeroProfile(name="Аня", appearance="x" * 30, voice_desc="мягкий",
                         role="клиент", voice_id="Sarah")
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=2.0, cast_in_scene=["клиент"],
               lines=[Line(role=ASSISTANT_ROLE, text="Записал вас", on_screen=False),
                      Line(role="клиент", text="Спасибо большое", on_screen=True)])
    return VideoBrief(niche="auto", topic="t", hero=client, world="w",
                      style_preset="cinematic", cast=[client], scenes=[sc])


def test_audio_qa_per_line_one_reject_retries_scene_once():
    # ВАЖНО: pytest-asyncio НЕ установлен → вызываем узел через asyncio.run, НЕ @pytest.mark.asyncio
    # реплика 0 бракована (пустой транскрипт), реплика 1 ок → сцена в retry, budget -1
    def _judge(path, expected, *, threshold):
        if "0" in path:  # voice_0_0.mp3 — брак
            return {"score": 0.1, "verdict": "reject", "transcript": "шум"}
        return {"score": 0.95, "verdict": "ok", "transcript": expected}

    state = {
        "brief": _brief_two_line_scene(), "errors": [],
        "scene_voices": [{"index": 0, "lines": [
            {"role": ASSISTANT_ROLE, "on_screen": False, "path": "voice_0_0.mp3"},
            {"role": "клиент", "on_screen": True, "path": "voice_0_1.mp3"},
        ]}],
        "audio_scores": [], "audio_scene_attempts": {},
        "audio_qa_budget": cfg.AUDIO_QA_RETRY_BUDGET,
    }
    out = asyncio.run(mn.audio_qa_node(state, judge=_judge))
    assert out["audio_retry_indices"] == [0]                 # сцена, не реплика
    assert out["audio_qa_budget"] == cfg.AUDIO_QA_RETRY_BUDGET - 1  # один раз на сцену
    # scores несёт обе реплики
    idxs = {(s["index"], s["line_idx"]) for s in out["audio_scores"]}
    assert (0, 0) in idxs and (0, 1) in idxs
