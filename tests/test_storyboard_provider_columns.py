from backend.db.models import Storyboard


def test_storyboard_has_provider_columns():
    cols = Storyboard.__table__.c
    assert cols["image_provider"].server_default.arg == "kie"
    assert cols["video_provider_platform"].server_default.arg == "kie"
    assert cols["audio_provider"].server_default.arg == "kie"
    assert cols["video_model"].server_default.arg == "wan-2.6"
    # не путать с существующим video_provider (KIE-внутренний)
    assert "video_provider" in cols
