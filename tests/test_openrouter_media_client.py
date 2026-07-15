import asyncio
import base64
from pathlib import Path

import httpx
import pytest

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory import openrouter_media_client as orc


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


def _png_data_url() -> str:
    raw = b"\x89PNG\r\n\x1a\nFAKE"
    return "data:image/png;base64," + base64.b64encode(raw).decode()


def test_image_returns_url_and_id(tmp_path, monkeypatch):
    async def scenario():
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/chat/completions")
            body = request.read().decode()
            assert "image" in body  # modalities
            return httpx.Response(200, json={
                "id": "gen-1",
                "choices": [{"message": {"images": [
                    {"image_url": {"url": _png_data_url()}}]}}],
            })
        monkeypatch.setattr(orc.settings, "openrouter_api_key", "test-key")
        orc._transport_for_test = httpx.MockTransport(handler)
        monkeypatch.setattr(orc.cfg, "MEDIA_DIR", tmp_path)
        try:
            client = orc.OpenRouterMediaClient()
            url, task_id = await client.create_and_wait(
                model=orc.cfg.OPENROUTER_REF_MODEL,
                input={"_media": "image", "prompt": "p", "aspect_ratio": "9:16",
                       "dest": str(tmp_path / "ref.png")},
                max_wait=60, poll_interval=2)
            assert task_id == "gen-1"
            assert url == str(tmp_path / "ref.png")
            assert (tmp_path / "ref.png").read_bytes().startswith(b"\x89PNG")
        finally:
            orc._transport_for_test = None

    asyncio.run(scenario())


def _sse(chunks: list[str], done: bool) -> bytes:
    lines = []
    for ch in chunks:
        lines.append('data: {"choices":[{"delta":{"audio":{"data":"%s"}}}]}' % ch)
    if done:
        lines.append("data: [DONE]")
    return ("\n\n".join(lines) + "\n\n").encode()


def test_voice_ok(tmp_path, monkeypatch):
    async def scenario():
        pcm_b64 = base64.b64encode(b"\x00\x01" * 8).decode()

        def handler(request):
            return httpx.Response(200, content=_sse([pcm_b64, pcm_b64], done=True),
                                  headers={"content-type": "text/event-stream"})
        monkeypatch.setattr(orc.settings, "openrouter_api_key", "test-key")
        orc._transport_for_test = httpx.MockTransport(handler)
        monkeypatch.setattr(orc, "_pcm_to_mp3",
                            lambda pcm, dest: Path(dest).write_bytes(b"ID3mp3"))
        try:
            client = orc.OpenRouterMediaClient()
            url, tid = await client.create_and_wait(
                model=orc.cfg.OPENROUTER_AUDIO_MODEL,
                input={"_media": "voice", "text": "привет", "voice": "onyx",
                       "dest": str(tmp_path / "v.mp3")},
                max_wait=90, poll_interval=2)
            assert (tmp_path / "v.mp3").read_bytes() == b"ID3mp3"
        finally:
            orc._transport_for_test = None

    asyncio.run(scenario())


def test_voice_sends_tts_system_instruction(tmp_path, monkeypatch):
    """gpt-audio — chat-модель: без system-инструкции ОТВЕЧАЕТ на текст, а не озвучивает.

    Регресс боевого ролика 2026-07-15: голос наговорил минуты отсебятины вместо реплики.
    Запрос обязан нести system-message «прочитай дословно, не отвечай» + текст в рамке.
    """
    import json as _json
    captured = {}

    async def scenario():
        pcm_b64 = base64.b64encode(b"\x00\x01" * 8).decode()

        def handler(request):
            captured["body"] = _json.loads(request.content)
            return httpx.Response(200, content=_sse([pcm_b64], done=True),
                                  headers={"content-type": "text/event-stream"})
        monkeypatch.setattr(orc.settings, "openrouter_api_key", "test-key")
        orc._transport_for_test = httpx.MockTransport(handler)
        monkeypatch.setattr(orc, "_pcm_to_mp3",
                            lambda pcm, dest: Path(dest).write_bytes(b"ID3mp3"))
        try:
            client = orc.OpenRouterMediaClient()
            await client.create_and_wait(
                model=orc.cfg.OPENROUTER_AUDIO_MODEL,
                input={"_media": "voice", "text": "Заявки теряются каждый день",
                       "voice": "onyx", "dest": str(tmp_path / "v.mp3")},
                max_wait=90, poll_interval=2)
        finally:
            orc._transport_for_test = None

    asyncio.run(scenario())
    msgs = captured["body"]["messages"]
    roles = [m["role"] for m in msgs]
    assert "system" in roles, f"нет system-инструкции TTS: {roles}"
    system_txt = next(m["content"] for m in msgs if m["role"] == "system").lower()
    # инструкция запрещает отвечать/диалог и требует дословности
    assert "дословно" in system_txt or "слово в слово" in system_txt
    assert "не отвечай" in system_txt or "не веди диалог" in system_txt
    # исходный текст реплики присутствует (в user-сообщении)
    user_txt = " ".join(m["content"] for m in msgs if m["role"] == "user")
    assert "Заявки теряются каждый день" in user_txt


def test_voice_truncated_stream_raises(tmp_path, monkeypatch):
    async def scenario():
        pcm_b64 = base64.b64encode(b"\x00\x01").decode()

        def handler(request):
            return httpx.Response(200, content=_sse([pcm_b64], done=False),
                                  headers={"content-type": "text/event-stream"})
        monkeypatch.setattr(orc.settings, "openrouter_api_key", "test-key")
        orc._transport_for_test = httpx.MockTransport(handler)
        try:
            client = orc.OpenRouterMediaClient()
            raised = False
            try:
                await client.create_and_wait(
                    model=orc.cfg.OPENROUTER_AUDIO_MODEL,
                    input={"_media": "voice", "text": "t", "voice": "onyx",
                           "dest": str(tmp_path / "v.mp3")},
                    max_wait=90, poll_interval=2)
            except orc.OpenRouterMediaError:
                raised = True
            assert raised, "оборванный SSE-поток должен поднять OpenRouterMediaError"
        finally:
            orc._transport_for_test = None

    asyncio.run(scenario())


def test_video_polls_and_downloads_with_bearer(tmp_path, monkeypatch):
    async def scenario():
        state = {"polls": 0}

        def handler(request):
            p = request.url.path
            if request.method == "POST" and p.endswith("/videos"):
                return httpx.Response(202, json={"id": "vid-1"})
            if request.method == "GET" and p.endswith("/videos/vid-1"):
                state["polls"] += 1
                status = "completed" if state["polls"] >= 2 else "pending"
                return httpx.Response(200, json={"id": "vid-1", "status": status})
            if p.endswith("/videos/vid-1/content"):
                assert request.headers.get("authorization", "").startswith("Bearer")
                return httpx.Response(200, content=b"\x00\x00mp4bytes")
            return httpx.Response(404)
        monkeypatch.setattr(orc.settings, "openrouter_api_key", "test-key")
        orc._transport_for_test = httpx.MockTransport(handler)
        try:
            client = orc.OpenRouterMediaClient()
            url, tid = await client.create_and_wait(
                model="ignored",
                input={"_media": "video", "model_key": "seedance-1-5-pro",
                       "prompt": "p", "image_url": "https://x/y.png",
                       "duration": 5, "aspect_ratio": "9:16",
                       "dest": str(tmp_path / "s.mp4")},
                max_wait=30, poll_interval=0)
            assert tid == "vid-1"
            assert url == str(tmp_path / "s.mp4")
            assert (tmp_path / "s.mp4").read_bytes() == b"\x00\x00mp4bytes"
        finally:
            orc._transport_for_test = None

    asyncio.run(scenario())


def test_voice_retries_on_http_error_then_succeeds(tmp_path, monkeypatch):
    """Эпизодический 400 на первой попытке → ретрай → успех (немой сцены нет)."""
    monkeypatch.setattr(orc.settings, "openrouter_api_key", "test-key")
    monkeypatch.setattr(orc.cfg, "OPENROUTER_VOICE_RETRY_DELAY", 0)
    monkeypatch.setattr(orc, "_pcm_to_mp3", lambda pcm, dest: Path(dest).write_bytes(b"ID3mp3"))
    pcm_b64 = base64.b64encode(b"\x00\x01" * 8).decode()
    state = {"n": 0}

    def handler(request):
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(400, json={"error": "transient"})
        return httpx.Response(200, content=_sse([pcm_b64], done=True),
                              headers={"content-type": "text/event-stream"})
    orc._transport_for_test = httpx.MockTransport(handler)
    try:
        client = orc.OpenRouterMediaClient()
        url, _ = asyncio.run(client.create_and_wait(
            model=orc.cfg.OPENROUTER_AUDIO_MODEL,
            input={"_media": "voice", "text": "t", "voice": "onyx",
                   "dest": str(tmp_path / "v.mp3")},
            max_wait=90, poll_interval=2))
        assert state["n"] == 2, "должна быть 2-я попытка после 400"
        assert (tmp_path / "v.mp3").read_bytes() == b"ID3mp3"
    finally:
        orc._transport_for_test = None


def test_voice_raises_after_all_retries_exhausted(tmp_path, monkeypatch):
    """Все попытки 400 → OpenRouterMediaError (не тихий пропуск)."""
    monkeypatch.setattr(orc.settings, "openrouter_api_key", "test-key")
    monkeypatch.setattr(orc.cfg, "OPENROUTER_VOICE_RETRY_DELAY", 0)
    monkeypatch.setattr(orc.cfg, "OPENROUTER_VOICE_ATTEMPTS", 2)

    def handler(request):
        return httpx.Response(400, json={"error": "down"})
    orc._transport_for_test = httpx.MockTransport(handler)
    try:
        client = orc.OpenRouterMediaClient()
        with pytest.raises(orc.OpenRouterMediaError):
            asyncio.run(client.create_and_wait(
                model=orc.cfg.OPENROUTER_AUDIO_MODEL,
                input={"_media": "voice", "text": "t", "voice": "onyx",
                       "dest": str(tmp_path / "v.mp3")},
                max_wait=90, poll_interval=2))
    finally:
        orc._transport_for_test = None
