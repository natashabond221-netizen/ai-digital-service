import asyncio
import httpx
import pytest
from backend.agents.content.factory import media_clients as mc


def _mock_transport(handler):
    return httpx.MockTransport(handler)


def test_upload_returns_download_url(tmp_path, monkeypatch):
    f = tmp_path / "a.png"
    f.write_bytes(b"x")

    def handler(request):
        assert "file-stream-upload" in str(request.url)
        return httpx.Response(200, json={"data": {"downloadUrl": "https://cdn/x.png"}})

    monkeypatch.setattr(mc, "_transport_for_test", _mock_transport(handler))
    url = asyncio.run(mc.upload_file(str(f)))
    assert url == "https://cdn/x.png"


def test_suno_polls_until_audio(monkeypatch):
    calls = {"n": 0}

    def handler(request):
        if request.url.path.endswith("/generate") and request.method == "POST":
            return httpx.Response(200, json={"data": {"taskId": "T1"}})
        calls["n"] += 1
        if calls["n"] < 2:
            return httpx.Response(200, json={"data": {"status": "PENDING"}})
        return httpx.Response(200, json={"data": {"response": {
            "sunoData": [{"audioUrl": "https://cdn/music.mp3"}]}, "status": "SUCCESS"}})

    monkeypatch.setattr(mc, "_transport_for_test", _mock_transport(handler))
    url = asyncio.run(mc.generate_music_suno(
        "epic", callback_url="https://noop", model="V4",
        max_wait=10, poll_interval=0))
    assert url == "https://cdn/music.mp3"


def test_suno_raises_on_fail(monkeypatch):
    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, json={"data": {"taskId": "T1"}})
        return httpx.Response(200, json={"data": {"status": "FAILED"}})

    monkeypatch.setattr(mc, "_transport_for_test", _mock_transport(handler))
    with pytest.raises(mc.MediaClientError):
        asyncio.run(mc.generate_music_suno(
            "x", callback_url="https://noop", model="V4",
            max_wait=10, poll_interval=0))
