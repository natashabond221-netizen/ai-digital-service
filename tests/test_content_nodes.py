from backend.db.models import ContentDraft


def test_content_draft_model_fields():
    cols = set(ContentDraft.__table__.columns.keys())
    assert {"id", "rubric", "niche", "post_text", "image_path",
            "video_path", "video_status", "status", "errors",
            "kie_task_ids", "created_at"} <= cols
    assert ContentDraft.__tablename__ == "content_drafts"
