"""Подсчёт итога produce из финального GeneratorState."""
from backend.agents.content.factory.produce_job import summarize_produce


def _gstate(videos, final_path, sb="sb-1"):
    return {"scene_videos": videos, "final_video_path": final_path,
            "storyboard_id": sb}


def test_all_ok_is_done():
    videos = [{"index": 0, "path": "a.mp4", "status": "ok"},
              {"index": 1, "path": "b.mp4", "status": "ok"}]
    out = summarize_produce(_gstate(videos, "final.mp4"))
    assert out["status"] == "done"
    assert out["stats"]["scenes_ok"] == 2
    assert out["stats"]["scenes_failed"] == []
    assert out["final_video_path"] == "final.mp4"


def test_some_failed_is_partial():
    videos = [{"index": 0, "path": "a.mp4", "status": "ok"},
              {"index": 1, "path": None, "status": "failed"},
              {"index": 2, "path": "c.mp4", "status": "ok"}]
    out = summarize_produce(_gstate(videos, "final.mp4"))
    assert out["status"] == "done_partial"
    assert out["stats"]["scenes_total"] == 3
    assert out["stats"]["scenes_ok"] == 2
    assert out["stats"]["scenes_failed"] == [1]


def test_no_final_video_is_failed():
    videos = [{"index": 0, "path": None, "status": "failed"}]
    out = summarize_produce(_gstate(videos, None))
    assert out["status"] == "failed"
    assert out["final_video_path"] is None
