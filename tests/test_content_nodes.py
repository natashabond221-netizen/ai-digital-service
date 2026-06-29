from backend.db.models import ContentDraft


def test_content_draft_model_fields():
    cols = set(ContentDraft.__table__.columns.keys())
    assert {"id", "rubric", "niche", "post_text", "image_path",
            "video_path", "video_status", "status", "errors",
            "kie_task_ids", "created_at"} <= cols
    assert ContentDraft.__tablename__ == "content_drafts"


from backend.agents.content.prompts import build_post_prompt, RUBRIC_BRIEF, SYSTEM_PROMPT


def test_build_post_prompt_mentions_rubric_and_niche():
    p = build_post_prompt("niche_pain", "seller")
    assert "seller" in p or "селлер" in p.lower()
    assert RUBRIC_BRIEF["niche_pain"] in p
    assert isinstance(SYSTEM_PROMPT, str) and len(SYSTEM_PROMPT) > 0


def test_build_post_prompt_all_pairs_no_keyerror():
    from backend.agents.content.config import RUBRICS, NICHES
    for r in RUBRICS:
        for n in NICHES:
            assert build_post_prompt(r, n)  # не бросает KeyError
