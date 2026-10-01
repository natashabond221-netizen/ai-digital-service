"""make_avatar_scene: task_id оплаченной сцены сохраняется ДО опроса KIE.

Сценарий из жизни: createTask прошёл (деньги списаны), во время опроса рвётся
связь. task_id должен уже лежать в файле рядом со сценой и быть напечатан.
Без сети и без платных вызовов — всё на моках.
"""
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

import scripts.make_avatar_scene as mas
from backend.services.kie_client import KieClient, KieError


def _kie_with_broken_poll(*args, **kwargs) -> KieClient:
    """KieClient, у которого createTask отвечает, а recordInfo рвёт связь."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/createTask"):
            return httpx.Response(200, json={"code": 200, "data": {"taskId": "paid-42"}})
        raise httpx.ConnectError("связь оборвалась", request=request)

    client = KieClient(*args, **kwargs)
    client._transport = httpx.MockTransport(handler)
    return client


def test_task_id_saved_before_poll_when_connection_drops(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("KIE_API_KEY", "test-key")
    photo = tmp_path / "face.jpg"
    photo.write_bytes(b"jpg")

    voice = MagicMock(voice_id="v1")
    voice.synthesize.side_effect = lambda text, path: Path(path).write_bytes(b"mp3")

    with patch.object(mas, "OUT_DIR", tmp_path / "out"), \
         patch.object(mas.ElevenLabsClient, "from_env", return_value=voice), \
         patch.object(mas, "upload_file", AsyncMock(return_value="https://cdn/f")), \
         patch.object(mas, "KieClient", _kie_with_broken_poll), \
         patch("backend.services.kie_client.asyncio.sleep", AsyncMock()):
        with pytest.raises(KieError):
            asyncio.run(mas.make_scene("Привет", photo))

    saved = list((tmp_path / "out").glob("scene-*.mp4.task_id.txt"))
    assert len(saved) == 1
    assert saved[0].read_text().strip() == "paid-42"
    assert "paid-42" in capsys.readouterr().out
