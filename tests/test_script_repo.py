"""Тесты персистентности content_scripts."""


def test_content_script_model_columns():
    from backend.db.models import ContentScript
    cols = set(ContentScript.__table__.columns.keys())
    assert {"id", "mode", "topic", "script", "script_edited", "status",
            "variant_group", "lyrics_final", "track_url", "storyboard_id"} <= cols
