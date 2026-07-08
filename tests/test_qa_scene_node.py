import asyncio
from backend.agents.content.factory import media_nodes


def _state(scene_videos, budget=4, scores=None, attempts=None):
    return {
        "storyboard_id": "sb", "niche": "test", "topic": "", "video_provider": "veo",
        "subtitles_enabled": False, "brief": None, "scene_prompts": [],
        "scene_voices": [], "ref_frames": {}, "scene_frames": [],
        "scene_videos": scene_videos, "music_path": None, "final_video_path": None,
        "draft_id": None, "errors": [], "scene_scores": scores or [],
        "qa_retry_budget": budget, "retry_indices": [], "scene_attempts": attempts or {},
    }


def test_qa_rejects_and_sets_retry(monkeypatch):
    async def fake_judge(frames, **kw):
        return {"score": 3, "verdict": "reject", "reasons": ["морфинг"]}
    monkeypatch.setattr(media_nodes.qa_judge, "extract_frames", lambda p, n: ["f.png"])
    monkeypatch.setattr(media_nodes.qa_judge, "frames_to_b64", lambda p: ["QUJD"])
    state = _state([{"index": 0, "path": "s0_take0.mp4", "task_id": "t",
                     "status": "ok", "muted": True}])
    out = asyncio.run(media_nodes.qa_scene_node(state, judge=fake_judge))
    assert 0 in out["retry_indices"]            # забракована → в retry
    assert out["qa_retry_budget"] == 3          # бюджет декрементнут
    assert out["scene_attempts"][0] == 1
    assert media_nodes._route_after_qa({**state, **out}) == "generate_videos"


def test_qa_ok_routes_to_music(monkeypatch):
    async def fake_judge(frames, **kw):
        return {"score": 9, "verdict": "ok", "reasons": []}
    monkeypatch.setattr(media_nodes.qa_judge, "extract_frames", lambda p, n: ["f.png"])
    monkeypatch.setattr(media_nodes.qa_judge, "frames_to_b64", lambda p: ["QUJD"])
    state = _state([{"index": 0, "path": "s0_take0.mp4", "task_id": "t",
                     "status": "ok", "muted": True}])
    out = asyncio.run(media_nodes.qa_scene_node(state, judge=fake_judge))
    assert out["retry_indices"] == []
    assert media_nodes._route_after_qa({**state, **out}) == "generate_music"


def test_qa_budget_exhausted_picks_best_take(monkeypatch):
    # бюджет 0: не отправляем в retry, берём лучший дубль по score
    async def fake_judge(frames, **kw):
        return {"score": 4, "verdict": "reject", "reasons": ["x"]}
    monkeypatch.setattr(media_nodes.qa_judge, "extract_frames", lambda p, n: ["f.png"])
    monkeypatch.setattr(media_nodes.qa_judge, "frames_to_b64", lambda p: ["QUJD"])
    state = _state(
        [{"index": 0, "path": "s0_take1.mp4", "task_id": "t", "status": "ok", "muted": True}],
        budget=0,
        scores=[{"index": 0, "take": 0, "score": 7, "verdict": "reject",
                 "reasons": [], "path": "s0_take0.mp4"}],
    )
    out = asyncio.run(media_nodes.qa_scene_node(state, judge=fake_judge))
    assert out["retry_indices"] == []                       # бюджета нет
    by_idx = {v["index"]: v for v in out["scene_videos"]}
    assert by_idx[0]["path"] == "s0_take0.mp4"              # take0(7) > take1(4)
    assert any("qa[0]" in e for e in out["errors"])         # аудит-запись


def test_qa_disabled_passthrough(monkeypatch):
    monkeypatch.setattr(media_nodes.cfg, "QA_ENABLED", False)
    state = _state([{"index": 0, "path": "s0.mp4", "task_id": "t",
                     "status": "ok", "muted": True}])
    out = asyncio.run(media_nodes.qa_scene_node(state))
    assert out.get("retry_indices", []) == []
    assert media_nodes._route_after_qa({**state, **out}) == "generate_music"


def test_qa_skips_talking_scenes(monkeypatch):
    called = {"n": 0}
    async def fake_judge(frames, **kw):
        called["n"] += 1
        return {"score": 3, "verdict": "reject", "reasons": []}
    monkeypatch.setattr(media_nodes.qa_judge, "extract_frames", lambda p, n: ["f.png"])
    monkeypatch.setattr(media_nodes.qa_judge, "frames_to_b64", lambda p: ["QUJD"])
    state = _state([{"index": 0, "path": "s0.mp4", "task_id": "t",
                     "status": "ok", "muted": False}])   # говорящая
    out = asyncio.run(media_nodes.qa_scene_node(state, judge=fake_judge))
    assert called["n"] == 0                                # судью не звали
    assert out["retry_indices"] == []
