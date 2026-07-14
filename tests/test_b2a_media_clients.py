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
        # эндпоинт требует form-поле uploadPath, иначе 400 (probe 2026-07-07)
        assert b"uploadPath" in request.content, "нет обязательного uploadPath"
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


def test_suno_waits_when_status_success_but_audiourl_empty(monkeypatch):
    """audioUrl догоняет статус (TEXT_SUCCESS→FIRST_SUCCESS): пустой URL при
    успешном статусе НЕ ошибка — поллинг продолжается до появления URL."""
    calls = {"n": 0}

    def handler(request):
        if request.url.path.endswith("/generate") and request.method == "POST":
            return httpx.Response(200, json={"data": {"taskId": "T2"}})
        calls["n"] += 1
        # TEXT_SUCCESS с пустым audioUrl (только streamAudioUrl) — раньше это
        # роняло "suno success but no audioUrl", теперь ждём.
        if calls["n"] < 3:
            return httpx.Response(200, json={"data": {"status": "TEXT_SUCCESS",
                "response": {"sunoData": [{"audioUrl": "",
                    "streamAudioUrl": "https://musicfile.kie.ai/abc"}]}}})
        return httpx.Response(200, json={"data": {"status": "FIRST_SUCCESS",
            "response": {"sunoData": [{"audioUrl": "https://cdn/final.mp3"}]}}})

    monkeypatch.setattr(mc, "_transport_for_test", _mock_transport(handler))
    url = asyncio.run(mc.generate_music_suno(
        "calm", callback_url="https://noop", model="V4",
        max_wait=10, poll_interval=0))
    assert url == "https://cdn/final.mp3"
    assert calls["n"] >= 3, "должен был подождать, а не упасть на пустом URL"


def test_veo_generate_polls_until_result(monkeypatch):
    # veo — ОТДЕЛЬНЫЙ эндпоинт /api/v1/veo/generate (НЕ jobs/createTask), результат
    # в response.resultUrls, статус в successFlag (probe 2026-07-07).
    calls = {"n": 0}

    def handler(request):
        if request.url.path.endswith("/veo/generate") and request.method == "POST":
            assert b"veo3_fast" in request.content, "нет id veo3_fast"
            return httpx.Response(200, json={"data": {"taskId": "V1"}})
        assert "record-info" in request.url.path
        calls["n"] += 1
        if calls["n"] < 2:
            return httpx.Response(200, json={"data": {"successFlag": 0, "response": None}})
        return httpx.Response(200, json={"data": {"successFlag": 1, "response": {
            "resultUrls": ["https://cdn/scene.mp4"]}}})

    monkeypatch.setattr(mc, "_transport_for_test", _mock_transport(handler))
    url = asyncio.run(mc.generate_video_veo(
        "черная Mazda заезжает", aspect_ratio="9:16",
        max_wait=10, poll_interval=0))
    assert url == "https://cdn/scene.mp4"


def test_veo_raises_on_fail(monkeypatch):
    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, json={"data": {"taskId": "V1"}})
        return httpx.Response(200, json={"data": {
            "successFlag": 2, "errorMessage": "content policy"}})

    monkeypatch.setattr(mc, "_transport_for_test", _mock_transport(handler))
    with pytest.raises(mc.MediaClientError):
        asyncio.run(mc.generate_video_veo(
            "x", aspect_ratio="9:16", max_wait=10, poll_interval=0))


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
