from backend.db.models import ContentHero, PromptLibrary, ContentPlan, ContentFeedback


def test_content_hero_columns():
    cols = set(ContentHero.__table__.columns.keys())
    assert {"id", "created_at", "niche", "name", "appearance",
            "voice_desc", "ref_image_path"} <= cols
    assert ContentHero.__tablename__ == "content_heroes"


def test_prompt_library_columns():
    cols = set(PromptLibrary.__table__.columns.keys())
    assert {"id", "created_at", "provider", "scene_type",
            "prompt_template", "rating", "example_result"} <= cols
    assert PromptLibrary.__tablename__ == "prompt_library"


def test_content_plan_columns():
    cols = set(ContentPlan.__table__.columns.keys())
    assert {"id", "created_at", "niche", "topic", "status", "scheduled_date"} <= cols
    assert ContentPlan.__tablename__ == "content_plan"


def test_content_feedback_columns():
    cols = set(ContentFeedback.__table__.columns.keys())
    assert {"id", "created_at", "draft_id", "niche", "topic", "views", "likes",
            "comments", "saves", "watch_time", "verdict",
            "linked_hero_id", "linked_prompt_ids"} <= cols
    assert ContentFeedback.__tablename__ == "content_feedback"


def test_content_hero_has_role_column():
    """Проверяет, что ContentHero имеет колонку role."""
    assert "role" in ContentHero.__table__.columns.keys()
