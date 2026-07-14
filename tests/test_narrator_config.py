from pathlib import Path
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.schemas import NARRATOR_ROLE


def test_narrator_role_constant():
    assert NARRATOR_ROLE == "narrator"


def test_narrator_voice_id_is_name_not_hex():
    # имя из каталога ElevenLabs v3 (hex → 422); непустое, без дефисов hex-id
    assert cfg.NARRATOR_VOICE_ID
    assert "-" not in cfg.NARRATOR_VOICE_ID


def test_outro_config_present():
    assert isinstance(cfg.OUTRO_ENABLED, bool)
    assert isinstance(cfg.OUTRO_EMBLEM_PATH, Path)
    assert cfg.OUTRO_DURATION_SEC > 0
    # эмблема лежит в media/brand/ (вне media/factory)
    assert cfg.OUTRO_EMBLEM_PATH.name == "outro_emblem.png"
