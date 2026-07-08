"""Тесты узлов и графа Сценариста."""
import asyncio
import json

import pytest

from backend.agents.content.factory.screenwriter_nodes import write_scripts_node
from backend.agents.content.factory.script_schemas import Script


class _FakeRouter:
    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = 0

    async def acomplete(self, **kw):
        self.calls += 1
        return self._replies.pop(0)


def _valid_three():
    one = {"mode": "sales_reels", "topic": "t", "logline": "l", "tone": "w",
           "message": "m", "pain": "боль",
           "beats": [{"index": i, "purpose": "p", "action": "a"} for i in range(3)],
           "aspect_ratio": "9:16"}
    return json.dumps([one, one, one])


def _state():
    return {"mode": "sales_reels", "topic": "t", "aspect_ratio": "9:16",
            "icp_pain": None, "scripts": [], "errors": [], "variant_group": ""}


def test_write_scripts_returns_three_valid():
    r = _FakeRouter([_valid_three()])
    out = asyncio.run(write_scripts_node(_state(), router=r))
    assert len(out["scripts"]) == 3
    assert all(isinstance(s, Script) for s in out["scripts"])


def test_write_scripts_retries_then_succeeds():
    bad = json.dumps([{"mode": "sales_reels", "topic": "t", "logline": "l",
                       "tone": "w", "message": "m", "beats": []}] * 3)  # 0 бит, нет pain
    r = _FakeRouter([bad, _valid_three()])
    out = asyncio.run(write_scripts_node(_state(), router=r))
    assert r.calls == 2
    assert len(out["scripts"]) == 3


def test_write_scripts_fatal_after_retries():
    bad = json.dumps([{"mode": "x", "topic": "t", "logline": "l", "tone": "w",
                       "message": "m", "beats": []}] * 3)
    r = _FakeRouter([bad, bad, bad])
    with pytest.raises(ValueError):
        asyncio.run(write_scripts_node(_state(), router=r))
