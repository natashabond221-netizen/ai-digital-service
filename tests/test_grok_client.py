"""Тесты клиента Grok Imagine. Сеть не используется."""
import asyncio
import itertools
from unittest.mock import patch

import pytest

from backend.agents.content.factory import media_clients as mc


class _Resp:
    def __init__(self, payload):
        self._p = payload
        self.status_code = 200
        self.text = str(payload)

    def json(self):
        return self._p

    def raise_for_status(self):
        return None


def _fake_client(create_payload, record_payloads, captured):
    """Фейковый httpx-клиент: пишет тело запроса в captured."""
    seq = list(record_payloads)

    class _C:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, **kw):
            captured["body"] = json
            return _Resp(create_payload)

        async def get(self, url, params=None, **kw):
            return _Resp(seq.pop(0) if len(seq) > 1 else seq[0])

    return _C()


def test_grok_request_body_matches_contract():
    """Контракт выверен пробами: duration строкой, 720p, 9:16, nsfw_checker."""
    captured = {}
    create = {"code": 200, "data": {"taskId": "t1"}}
    record = {"code": 200, "data": {"state": "success",
                                    "resultJson": '{"resultUrls":["http://x/v.mp4"]}'}}
    with patch.object(mc, "_client", lambda: _fake_client(create, [record], captured)):
        url = asyncio.run(mc.generate_video_grok(
            "тёплый свет", image_url="http://x/frame.png", poll_interval=0))

    assert url == "http://x/v.mp4"
    body = captured["body"]
    assert body["model"] == "grok-imagine/image-to-video"
    assert body["input"]["duration"] == "6", "duration должен быть строкой"
    assert body["input"]["resolution"] == "720p"
    assert body["input"]["aspect_ratio"] == "9:16"
    assert body["input"]["image_urls"] == ["http://x/frame.png"]
    assert body["input"]["nsfw_checker"] is True


def test_grok_15_request_body_matches_contract():
    """Grok 1.5 Preview: duration ЧИСЛОМ, 15 с, nsfw_checker выключен.

    Контракт выверен живой пробой 2026-08-03 (probe_grok_multiface.py).
    Число vs строка — не косметика: у старой модели строка обязательна,
    и перепутанный тип отдаёт HTTP 500 посреди оплаченного прогона.
    """
    captured = {}
    create = {"code": 200, "data": {"taskId": "t15"}}
    record = {"code": 200, "data": {"state": "success",
                                    "resultJson": '{"resultUrls":["http://x/v15.mp4"]}'}}
    with patch.object(mc, "_client", lambda: _fake_client(create, [record], captured)):
        url = asyncio.run(mc.generate_video_grok_15(
            "тёплый свет", image_url="http://x/frame.png", poll_interval=0))

    assert url == "http://x/v15.mp4"
    body = captured["body"]
    assert body["model"] == "grok-imagine-video-1-5-preview"
    assert body["input"]["duration"] == 15, "duration должен быть ЧИСЛОМ"
    assert not isinstance(body["input"]["duration"], str)
    assert body["input"]["resolution"] == "720p"
    assert body["input"]["aspect_ratio"] == "9:16"
    assert body["input"]["image_urls"] == ["http://x/frame.png"]
    assert body["input"]["nsfw_checker"] is False


def test_grok_15_sends_single_image():
    """image_urls ровно из одного элемента: у модели maxItems=1.

    Все лица приезжают ОДНИМ собранным кадром seedream — второе фото
    модель принять не может по контракту.
    """
    captured = {}
    create = {"code": 200, "data": {"taskId": "t15"}}
    record = {"code": 200, "data": {"state": "success",
                                    "resultJson": '{"resultUrls":["http://x/v.mp4"]}'}}
    with patch.object(mc, "_client", lambda: _fake_client(create, [record], captured)):
        asyncio.run(mc.generate_video_grok_15(
            "x", image_url="http://x/f.png", poll_interval=0))

    assert len(captured["body"]["input"]["image_urls"]) == 1


def test_grok_15_fail_state_raises():
    """state=fail → MediaClientError: сеть и отказ апстрима не роняют задачу."""
    captured = {}
    create = {"code": 200, "data": {"taskId": "t15"}}
    record = {"code": 200, "data": {"state": "fail", "failMsg": "upstream down"}}
    with patch.object(mc, "_client", lambda: _fake_client(create, [record], captured)):
        with pytest.raises(mc.MediaClientError, match="upstream down"):
            asyncio.run(mc.generate_video_grok_15(
                "x", image_url="http://x/f.png", poll_interval=0))


def test_grok_fail_state_raises():
    """state=fail → MediaClientError с текстом причины."""
    captured = {}
    create = {"code": 200, "data": {"taskId": "t1"}}
    record = {"code": 200, "data": {"state": "fail",
                                    "failMsg": "upstream timed out"}}
    with patch.object(mc, "_client", lambda: _fake_client(create, [record], captured)):
        with pytest.raises(mc.MediaClientError, match="upstream timed out"):
            asyncio.run(mc.generate_video_grok(
                "x", image_url="http://x/f.png", poll_interval=0))


def test_grok_timeout_raises(monkeypatch):
    """Вечный waiting → таймаут после нескольких опросов, не зависание.

    Время подменяется, а не выставляется max_wait=0: иначе проверка
    срабатывала бы на первой итерации и цикл опроса не тестировался бы
    вообще.
    """
    captured = {}
    create = {"code": 200, "data": {"taskId": "t1"}}
    record = {"code": 200, "data": {"state": "waiting"}}

    # Тики бесконечны, а не список из пяти: подменяется time.monotonic
    # глобального модуля, и цикл asyncio зовёт его сам при закрытии —
    # конечный итератор исчерпывался и падал StopIteration уже ПОСЛЕ
    # того, как клиент отработал правильно.
    ticks = itertools.count(0, 10)
    monkeypatch.setattr(mc.time, "monotonic", lambda: next(ticks))

    polls = {"n": 0}
    orig = _fake_client

    def counting_client(*a, **kw):
        c = orig(create, [record], captured)
        real_get = c.get

        async def get(*args, **kwargs):
            polls["n"] += 1
            return await real_get(*args, **kwargs)

        c.get = get
        return c

    with patch.object(mc, "_client", counting_client):
        with pytest.raises(mc.MediaClientError, match="timeout"):
            asyncio.run(mc.generate_video_grok(
                "x", image_url="http://x/f.png", max_wait=600,
                poll_interval=0))

    assert polls["n"] >= 3, "цикл опроса должен был отработать несколько раз"
