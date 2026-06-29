"""Tests for KieClient — KIE jobs-API async client."""
import asyncio
import json
import httpx
import pytest
from backend.services.kie_client import KieClient, KieError, KieTimeoutError


def _resp(status_code=200, payload=None):
    return httpx.Response(status_code, json=payload)


class _MockTransport(httpx.MockTransport):
    """Очередь ответов: createTask, затем серия recordInfo."""
    def __init__(self, responses):
        self._responses = list(responses)
        super().__init__(self._handler)

    def _handler(self, request):
        return self._responses.pop(0)


def _client_with(responses):
    transport = _MockTransport(responses)
    client = KieClient(base_url="https://api.kie.ai", api_key="test-key")
    client._transport = transport  # тест инжектит транспорт
    return client


def test_success_returns_url():
    create = _resp(200, {"code": 200, "msg": "ok", "data": {"taskId": "t1"}})
    waiting = _resp(200, {"code": 200, "data": {"taskId": "t1", "state": "waiting"}})
    done = _resp(200, {"code": 200, "data": {
        "taskId": "t1", "state": "success",
        "resultJson": json.dumps({"resultUrls": ["https://cdn/x.mp4"]}),
    }})
    client = _client_with([create, waiting, done])
    url, task_id = asyncio.run(client.create_and_wait(
        model="bytedance/seedance-2", input={"prompt": "p"},
        max_wait=10, poll_interval=0,
    ))
    assert url == "https://cdn/x.mp4"
    assert task_id == "t1"
