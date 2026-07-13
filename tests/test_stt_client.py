from backend.agents.content.factory import stt_client


def test_whisper_used_when_available():
    called = {"fb": 0}
    def fb(p):
        called["fb"] += 1
        return "fallback"
    out = stt_client.transcribe("a.mp3", whisper=lambda p: "виспер текст", fallback=fb)
    assert out == "виспер текст"
    assert called["fb"] == 0                       # фолбэк не звали


def test_fallback_to_openrouter_when_whisper_unavailable():
    def broken_whisper(p):
        raise ImportError("faster_whisper not installed")
    out = stt_client.transcribe("a.mp3", whisper=broken_whisper,
                                fallback=lambda p: "опенроутер текст")
    assert out == "опенроутер текст"


def test_both_unavailable_returns_none():
    def broken(p):
        raise RuntimeError("down")
    out = stt_client.transcribe("a.mp3", whisper=broken, fallback=broken)
    assert out is None
