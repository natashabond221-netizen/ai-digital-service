from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory import stt_client


def test_whisper_used_when_available(monkeypatch):
    monkeypatch.setattr(cfg, "WHISPER_ENABLED", True)
    called = {"fb": 0}
    def fb(p):
        called["fb"] += 1
        return "fallback"
    out = stt_client.transcribe("a.mp3", whisper=lambda p: "виспер текст", fallback=fb)
    assert out == "виспер текст"
    assert called["fb"] == 0                       # фолбэк не звали


def test_fallback_to_openrouter_when_whisper_unavailable(monkeypatch):
    monkeypatch.setattr(cfg, "WHISPER_ENABLED", True)
    def broken_whisper(p):
        raise ImportError("faster_whisper not installed")
    out = stt_client.transcribe("a.mp3", whisper=broken_whisper,
                                fallback=lambda p: "опенроутер текст")
    assert out == "опенроутер текст"


def test_both_unavailable_returns_none(monkeypatch):
    monkeypatch.setattr(cfg, "WHISPER_ENABLED", True)
    def broken(p):
        raise RuntimeError("down")
    out = stt_client.transcribe("a.mp3", whisper=broken, fallback=broken)
    assert out is None


def test_whisper_disabled_uses_fallback(monkeypatch):
    monkeypatch.setattr(cfg, "WHISPER_ENABLED", False)
    called = {"whisper": 0}
    def spy_whisper(p):
        called["whisper"] += 1
        return "виспер текст"
    out = stt_client.transcribe("a.mp3", whisper=spy_whisper,
                                fallback=lambda p: "опенроутер текст")
    assert out == "опенроутер текст"
    assert called["whisper"] == 0                  # whisper НЕ вызывали — модель не тянем
