from backend.db.models import Storyboard


def test_storyboard_columns():
    cols = set(Storyboard.__table__.columns.keys())
    assert {"id", "created_at", "niche", "topic", "plan_id", "video_provider",
            "subtitles_enabled", "brief", "scene_prompts", "status",
            "draft_id"} <= cols
    assert Storyboard.__tablename__ == "storyboards"
