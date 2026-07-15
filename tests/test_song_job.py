# tests/test_song_job.py
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.agents.content.factory import media_clients as mc


def test_generate_song_suno_custom_mode_body():
    """generate_song_suno шлёт customMode=True, instrumental=False, lyrics/style/title."""
    captured = {}

    class _Resp:
        def raise_for_status(self): pass
        def json(self):
            return {"data": {"taskId": "t1"}}

    class _RecResp:
        def raise_for_status(self): pass
        def json(self):
            return {"data": {"status": "SUCCESS",
                             "response": {"sunoData": [{"audioUrl": "http://x/a.mp3"}]}}}

    class _Client:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, json=None):
            captured["body"] = json
            return _Resp()
        async def get(self, url, params=None):
            return _RecResp()

    with patch.object(mc, "_client", lambda: _Client()):
        url = asyncio.run(mc.generate_song_suno(
            lyrics="[verse] привет", style="pop, energetic", title="ДР",
            callback_url="http://cb", model="V4", max_wait=5, poll_interval=0))
    assert url == "http://x/a.mp3"
    assert captured["body"]["customMode"] is True
    assert captured["body"]["instrumental"] is False
    assert captured["body"]["prompt"] == "[verse] привет"
    assert captured["body"]["style"] == "pop, energetic"
    assert captured["body"]["title"] == "ДР"
