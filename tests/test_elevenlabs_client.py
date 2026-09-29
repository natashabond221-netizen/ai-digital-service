"""Тесты клиента ElevenLabs TTS — озвучка роликов клонированным голосом."""
from __future__ import annotations

import httpx
import pytest

from backend.services.elevenlabs_client import (
    ElevenLabsClient,
    ElevenLabsError,
)


def _client(handler, **kw) -> ElevenLabsClient:
    """Клиент с подменённым транспортом."""
    c = ElevenLabsClient(api_key="test-key", voice_id="voice-123", **kw)
    c._transport = httpx.MockTransport(handler)
    return c


def test_synthesize_returns_audio_bytes(tmp_path):
    """Успешный ответ — бинарный mp3, а не JSON."""
    def handler(request):
        return httpx.Response(200, content=b"ID3\x04fake-mp3-bytes")

    dest = tmp_path / "voice.mp3"
    path = _client(handler).synthesize("Привет", str(dest))
    assert path == str(dest)
    assert dest.read_bytes().startswith(b"ID3")


def test_synthesize_uses_xi_api_key_header(tmp_path):
    """Ключ уходит в xi-api-key, НЕ в Authorization: Bearer."""
    seen: dict = {}

    def handler(request):
        seen["headers"] = dict(request.headers)
        return httpx.Response(200, content=b"ID3")

    _client(handler).synthesize("текст", str(tmp_path / "v.mp3"))
    assert seen["headers"].get("xi-api-key") == "test-key"
    assert "authorization" not in seen["headers"]


def test_synthesize_puts_voice_id_in_path(tmp_path):
    """voice_id — часть URL, не поле тела."""
    seen: dict = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, content=b"ID3")

    _client(handler).synthesize("текст", str(tmp_path / "v.mp3"))
    assert seen["url"].endswith("/v1/text-to-speech/voice-123")


def test_synthesize_sends_text_and_model(tmp_path):
    """Тело запроса несёт text и model_id."""
    import json

    seen: dict = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=b"ID3")

    _client(handler).synthesize("Песня про вашего человека", str(tmp_path / "v.mp3"))
    assert seen["body"]["text"] == "Песня про вашего человека"
    assert seen["body"]["model_id"] == "eleven_multilingual_v2"


def test_synthesize_passes_voice_settings(tmp_path):
    """Настройки голоса передаются, когда заданы."""
    import json

    seen: dict = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=b"ID3")

    c = _client(handler, stability=0.4, similarity_boost=0.8)
    c.synthesize("текст", str(tmp_path / "v.mp3"))
    assert seen["body"]["voice_settings"]["stability"] == 0.4
    assert seen["body"]["voice_settings"]["similarity_boost"] == 0.8


def test_401_raises_with_clear_message(tmp_path):
    """Неверный ключ — понятная ошибка, а не голый HTTP-статус."""
    def handler(request):
        return httpx.Response(401, json={"detail": "invalid api key"})

    with pytest.raises(ElevenLabsError, match="ключ"):
        _client(handler).synthesize("текст", str(tmp_path / "v.mp3"))


def test_422_raises_with_server_detail(tmp_path):
    """Невалидный запрос — в сообщении текст от сервера."""
    def handler(request):
        return httpx.Response(422, json={"detail": [{"msg": "voice not found"}]})

    with pytest.raises(ElevenLabsError, match="voice not found"):
        _client(handler).synthesize("текст", str(tmp_path / "v.mp3"))


def test_429_raises_quota_message(tmp_path):
    """Кончилась квота символов — называем это прямо."""
    def handler(request):
        return httpx.Response(429, json={"detail": "quota exceeded"})

    with pytest.raises(ElevenLabsError, match="[Кк]вота"):
        _client(handler).synthesize("текст", str(tmp_path / "v.mp3"))


def test_network_error_wrapped(tmp_path):
    """Сетевой сбой заворачивается в ElevenLabsError — система не падает."""
    def handler(request):
        raise httpx.ConnectError("no route")

    with pytest.raises(ElevenLabsError):
        _client(handler).synthesize("текст", str(tmp_path / "v.mp3"))


def test_empty_text_rejected_without_request(tmp_path):
    """Пустой текст не отправляем: это гарантированная 422 и трата квоты."""
    called = {"n": 0}

    def handler(request):
        called["n"] += 1
        return httpx.Response(200, content=b"ID3")

    with pytest.raises(ValueError, match="[Пп]устой"):
        _client(handler).synthesize("   ", str(tmp_path / "v.mp3"))
    assert called["n"] == 0


def test_from_env_reads_both_keys(monkeypatch):
    """Фабрика из окружения: ключ и voice_id."""
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k1")
    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "v1")
    c = ElevenLabsClient.from_env()
    assert c.api_key == "k1"
    assert c.voice_id == "v1"


def test_from_env_without_key_raises(monkeypatch):
    """Без ключа — понятная ошибка на старте, а не 401 в середине прогона."""
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "v1")
    with pytest.raises(ElevenLabsError, match="ELEVENLABS_API_KEY"):
        ElevenLabsClient.from_env()


def test_from_env_without_voice_raises(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k1")
    monkeypatch.delenv("ELEVENLABS_VOICE_ID", raising=False)
    with pytest.raises(ElevenLabsError, match="ELEVENLABS_VOICE_ID"):
        ElevenLabsClient.from_env()


def test_401_missing_permission_says_about_rights(tmp_path):
    """401 из-за прав — не то же, что неверный ключ: причина разная, лечение тоже."""
    def handler(request):
        return httpx.Response(401, json={"detail": {
            "status": "missing_permissions",
            "message": "The API key you used is missing the permission "
                       "text_to_speech to execute this operation."}})

    with pytest.raises(ElevenLabsError, match="[Пп]рав"):
        _client(handler).synthesize("текст", str(tmp_path / "v.mp3"))
