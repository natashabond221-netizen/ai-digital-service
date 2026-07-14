"""Таймауты медиа-генерации читаются из env с поднятыми дефолтами."""
import importlib
import os


def _reload():
    import backend.agents.content.factory.media_config as m
    return importlib.reload(m)


def test_defaults_raised():
    for var in ("FACTORY_REF_MAX_WAIT", "FACTORY_FRAME_MAX_WAIT",
                "FACTORY_VIDEO_MAX_WAIT", "FACTORY_VOICE_MAX_WAIT"):
        os.environ.pop(var, None)
    cfg = _reload()
    assert cfg.REF_MAX_WAIT == 180
    assert cfg.FRAME_MAX_WAIT == 180
    assert cfg.VIDEO_MAX_WAIT == 600
    # голос: ElevenLabs text-to-dialogue-v3 идёт ~100с+, прежний хардкод 90с
    # рубил живую KIE-задачу до готовности (KieTimeoutError) → 180 с запасом.
    assert cfg.VOICE_MAX_WAIT == 180


def test_env_override():
    os.environ["FACTORY_VIDEO_MAX_WAIT"] = "900"
    os.environ["FACTORY_VOICE_MAX_WAIT"] = "240"
    cfg = _reload()
    assert cfg.VIDEO_MAX_WAIT == 900
    assert cfg.VOICE_MAX_WAIT == 240
    os.environ.pop("FACTORY_VIDEO_MAX_WAIT", None)
    os.environ.pop("FACTORY_VOICE_MAX_WAIT", None)
    _reload()


def test_audio_qa_config_defaults():
    from backend.agents.content.factory import media_config as cfg
    assert cfg.AUDIO_QA_ENABLED is True
    assert cfg.AUDIO_QA_THRESHOLD == 0.6
    assert cfg.AUDIO_QA_RETRY_BUDGET == 3
    assert cfg.AUDIO_QA_MAX_ATTEMPTS_PER_SCENE == 2
    assert cfg.WHISPER_ENABLED is False          # РФ-VPS: whisper выкл, аудио-QA на OpenRouter
    assert cfg.WHISPER_MODEL == "small"
    assert cfg.WHISPER_LANGUAGE == "ru"
    assert cfg.AUDIO_QA_STT_FALLBACK_MODEL == "google/gemini-2.5-flash"
