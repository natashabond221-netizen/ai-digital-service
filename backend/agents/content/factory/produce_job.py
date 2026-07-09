"""Фоновый produce-job контент-фабрики: подсчёт итога + работник.

summarize_produce — чистая: финальный GeneratorState → статус/статистика.
run_produce_job — работник для BackgroundTasks (Task 4).
"""
from __future__ import annotations


def summarize_produce(gstate: dict) -> dict:
    """Считает итог produce из финального GeneratorState.

    Args:
        gstate: результат generator_run_full (scene_videos, final_video_path,
            storyboard_id).

    Returns:
        dict {status, stats:{scenes_total,scenes_ok,scenes_failed,storyboard_id},
        final_video_path}. status: failed (нет mp4) | done (все сцены ok) |
        done_partial (mp4 есть, часть сцен пуста).
    """
    videos = gstate.get("scene_videos") or []
    total = len(videos)
    failed = sorted(v["index"] for v in videos
                    if not v.get("path") or v.get("status") == "failed")
    ok = total - len(failed)
    final_path = gstate.get("final_video_path")
    stats = {
        "scenes_total": total, "scenes_ok": ok,
        "scenes_failed": failed, "storyboard_id": gstate.get("storyboard_id"),
    }
    if not final_path:
        status = "failed"
    elif failed:
        status = "done_partial"
    else:
        status = "done"
    return {"status": status, "stats": stats, "final_video_path": final_path}
