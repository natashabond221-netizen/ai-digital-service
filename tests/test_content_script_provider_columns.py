from backend.db.models import ContentScript


def test_content_script_has_provider_columns():
    cols = ContentScript.__table__.c
    assert cols["image_provider"].server_default.arg == "kie"
    assert cols["video_provider_platform"].server_default.arg == "kie"
    assert cols["audio_provider"].server_default.arg == "kie"
    assert cols["video_model"].server_default.arg == "wan-2.6"
