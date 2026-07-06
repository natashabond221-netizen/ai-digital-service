"""Тесты констант конфига медиа B2a."""
from backend.agents.content.factory import media_config as mc


def test_media_config_has_models():
    for name in ("KIE_REF_MODEL", "KIE_SCENE_FRAME_MODEL", "KIE_AVATAR_MODEL",
                 "TTS_MODEL", "SUNO_MODEL"):
        assert isinstance(getattr(mc, name), str) and getattr(mc, name)


def test_tts_contract_constants():
    # доказанный контракт ElevenLabs: dialogue-модель + конкретный voice_id + язык
    assert mc.TTS_MODEL == "elevenlabs/text-to-dialogue-v3"
    assert mc.TTS_VOICE != "default" and mc.TTS_VOICE
    assert mc.TTS_LANGUAGE == "ru"


def test_suno_needs_callback():
    assert mc.SUNO_CALLBACK_URL.startswith("http")


def test_media_dir_is_path():
    from pathlib import Path
    assert isinstance(mc.MEDIA_DIR, Path)
