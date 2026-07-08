import asyncio
from backend.core import llm_router


def test_vision_chain_exists():
    assert "vision" in llm_router.MODEL_CHAINS
    assert len(llm_router.MODEL_CHAINS["vision"]) >= 1


def test_acomplete_images_builds_multimodal(monkeypatch):
    captured = {}

    async def fake_call_one(model, messages, *a, **kw):
        captured["messages"] = messages
        return '{"ok": true}'

    monkeypatch.setattr(llm_router, "_call_one", fake_call_one)
    r = llm_router.LLMRouter()
    out = asyncio.run(r.acomplete("оцени", task_type="vision", images=["QUJD"]))
    user = captured["messages"][-1]
    assert user["role"] == "user"
    # мультимодальный контент-массив
    assert isinstance(user["content"], list)
    kinds = [part["type"] for part in user["content"]]
    assert "text" in kinds and "image_url" in kinds
    img = next(p for p in user["content"] if p["type"] == "image_url")
    assert img["image_url"]["url"].startswith("data:image/png;base64,QUJD")
    assert out == '{"ok": true}'


def test_acomplete_no_images_unchanged(monkeypatch):
    captured = {}

    async def fake_call_one(model, messages, *a, **kw):
        captured["messages"] = messages
        return "text-ok"

    monkeypatch.setattr(llm_router, "_call_one", fake_call_one)
    r = llm_router.LLMRouter()
    out = asyncio.run(r.acomplete("привет", task_type="fast"))
    # старое поведение: content — строка
    assert captured["messages"][-1]["content"] == "привет"
    assert out == "text-ok"
