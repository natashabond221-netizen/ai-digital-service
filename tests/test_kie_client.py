"""Tests for KieClient — KIE jobs-API async client."""
import asyncio
import json
import httpx
import pytest
from unittest.mock import AsyncMock, patch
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


def test_state_fail_raises_kieerror():
    create = _resp(200, {"code": 200, "data": {"taskId": "t1"}})
    failed = _resp(200, {"code": 200, "data": {
        "taskId": "t1", "state": "fail", "failMsg": "model overloaded"}})
    client = _client_with([create, failed])
    with pytest.raises(KieError, match="model overloaded"):
        asyncio.run(client.create_and_wait(
            model="m", input={}, max_wait=10, poll_interval=0))


def test_timeout_raises():
    create = _resp(200, {"code": 200, "data": {"taskId": "t1"}})
    generating = _resp(200, {"code": 200, "data": {"taskId": "t1", "state": "generating"}})
    # max_wait=0 → проверка лимита срабатывает на первой же итерации
    client = _client_with([create, generating])
    with pytest.raises(KieTimeoutError):
        asyncio.run(client.create_and_wait(
            model="m", input={}, max_wait=0, poll_interval=0))


def test_http_401_raises_kieerror():
    create = _resp(401, {"code": 401, "msg": "You do not have access permissions"})
    client = _client_with([create])
    with pytest.raises(KieError, match="401"):
        asyncio.run(client.create_and_wait(
            model="m", input={}, max_wait=10, poll_interval=0))


def test_bad_result_json_raises():
    create = _resp(200, {"code": 200, "data": {"taskId": "t1"}})
    done = _resp(200, {"code": 200, "data": {
        "taskId": "t1", "state": "success", "resultJson": "not-json"}})
    client = _client_with([create, done])
    with pytest.raises(KieError, match="bad resultJson"):
        asyncio.run(client.create_and_wait(
            model="m", input={}, max_wait=10, poll_interval=0))


def test_retry_on_429_then_success():
    """429 на createTask → retry → 200 → polling → success → url возвращается."""
    retry_429 = _resp(429, {"code": 429, "msg": "rate limit"})
    create_ok = _resp(200, {"code": 200, "data": {"taskId": "t-retry"}})
    done = _resp(200, {"code": 200, "data": {
        "taskId": "t-retry", "state": "success",
        "resultJson": json.dumps({"resultUrls": ["https://cdn/retry.mp4"]}),
    }})
    client = _client_with([retry_429, create_ok, done])
    # monkeypatch asyncio.sleep чтобы backoff не тормозил тест
    with patch("backend.services.kie_client.asyncio.sleep", new=AsyncMock(return_value=None)):
        url, task_id = asyncio.run(client.create_and_wait(
            model="m", input={}, max_wait=10, poll_interval=0,
        ))
    assert url == "https://cdn/retry.mp4"
    assert task_id == "t-retry"


def test_retry_exhausted_raises_kieerror():
    """503 на каждый createTask (_MAX_RETRIES раз) → KieError после исчерпания."""
    import backend.services.kie_client as kie_mod
    # создаём ответов с запасом (_MAX_RETRIES + 1)
    responses = [_resp(503, {"msg": "unavailable"})] * (kie_mod._MAX_RETRIES + 1)
    client = _client_with(responses)
    with patch("backend.services.kie_client.asyncio.sleep", new=AsyncMock(return_value=None)):
        with pytest.raises(KieError):
            asyncio.run(client.create_and_wait(
                model="m", input={}, max_wait=10, poll_interval=0,
            ))
