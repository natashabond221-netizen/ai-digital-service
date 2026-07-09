"""Таймауты медиа-генерации читаются из env с поднятыми дефолтами."""
import importlib
import os


def _reload():
    import backend.agents.content.factory.media_config as m
    return importlib.reload(m)


def test_defaults_raised():
    for var in ("FACTORY_REF_MAX_WAIT", "FACTORY_FRAME_MAX_WAIT",
                "FACTORY_VIDEO_MAX_WAIT"):
        os.environ.pop(var, None)
    cfg = _reload()
    assert cfg.REF_MAX_WAIT == 180
    assert cfg.FRAME_MAX_WAIT == 180
    assert cfg.VIDEO_MAX_WAIT == 600


def test_env_override():
    os.environ["FACTORY_VIDEO_MAX_WAIT"] = "900"
    cfg = _reload()
    assert cfg.VIDEO_MAX_WAIT == 900
    os.environ.pop("FACTORY_VIDEO_MAX_WAIT", None)
    _reload()
