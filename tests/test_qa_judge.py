import asyncio
from backend.agents.content.factory import qa_judge


class FakeRouter:
    def __init__(self, reply): self._reply = reply
    async def acomplete(self, prompt, **kw):
        assert kw.get("images"), "судье должны прийти кадры"
        assert kw.get("task_type") == "vision"
        return self._reply


def test_judge_parses_reject():
    r = FakeRouter('{"score": 3, "verdict": "reject", "reasons": ["морфинг лица"]}')
    out = asyncio.run(qa_judge.judge_scene(["QUJD"], router=r, scene_desc="заезд машины", threshold=6))
    assert out["verdict"] == "reject"
    assert out["score"] == 3
    assert "морфинг лица" in out["reasons"]


def test_judge_below_threshold_is_reject():
    r = FakeRouter('{"score": 5, "verdict": "ok", "reasons": []}')
    out = asyncio.run(qa_judge.judge_scene(["QUJD"], router=r, scene_desc="x", threshold=6))
    # score < threshold перекрывает verdict модели → reject
    assert out["verdict"] == "reject"


def test_judge_non_json_graceful():
    r = FakeRouter("Error: цепочка моделей исчерпана")
    out = asyncio.run(qa_judge.judge_scene(["QUJD"], router=r, scene_desc="x", threshold=6))
    assert out["verdict"] == "ok"  # graceful: не роняем ролик
