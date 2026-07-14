from backend.agents.content.factory import media_config as cfg


def test_openrouter_voice_constants_exist():
    # те же ключи пол+возраст, что у KIE-каталога
    assert set(cfg.OPENROUTER_VOICE_CAST.keys()) == set(cfg.VOICE_CAST.keys())
    for pool in cfg.OPENROUTER_VOICE_CAST.values():
        assert pool and all(isinstance(v, str) for v in pool)
    assert cfg.OPENROUTER_VOICE_FALLBACK == "alloy"
    assert cfg.OPENROUTER_ASSISTANT_VOICE_ID == "onyx"


def test_openrouter_model_constants_exist():
    assert cfg.OPENROUTER_AUDIO_MODEL == "openai/gpt-audio-mini"
    assert cfg.OPENROUTER_VIDEO_MODELS["wan-2.6"] == "alibaba/wan-2.6"
    assert cfg.OPENROUTER_VIDEO_MODELS["seedance-1-5-pro"] == "bytedance/seedance-1-5-pro"
    assert cfg.OPENROUTER_REF_MODEL == "google/gemini-3.1-flash-lite-image"
