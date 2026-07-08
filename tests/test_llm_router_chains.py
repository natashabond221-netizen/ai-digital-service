"""Тесты цепочек моделей LLMRouter (_build_chains).

Баг найден на живом E2E B1 (2026-07-07): режиссёр зовёт task_type="content",
которого не было в MODEL_CHAINS → падал на дефолт analyst (deepseek-chat),
не тянущий строгий JSON раскадровки. Плюс claude_sonnet-fallback указывал на
мёртвую claude-3.5-sonnet (404 на OpenRouter).
"""
from backend.core.llm_router import _build_chains


def test_content_chain_exists_and_leads_with_sonnet_45():
    chains = _build_chains()
    assert "content" in chains, "нет цепочки content — режиссёр падает на analyst"
    assert chains["content"][0] == "openrouter/anthropic/claude-sonnet-4.5", (
        "первой моделью content должна быть живая claude-sonnet-4.5"
    )
    # fallback другого провайдера обязателен (иначе тихий провал при снятии модели)
    assert len(chains["content"]) >= 2
    assert any("deepseek" in m for m in chains["content"][1:])


def test_no_dead_claude_35_anywhere():
    # claude-3.5-sonnet мёртв на OpenRouter (404). Ни одна цепочка не должна на неё
    # ссылаться — раньше на неё указывал claude_sonnet-fallback (coder/architect).
    chains = _build_chains()
    dead = "openrouter/anthropic/claude-3.5-sonnet"
    for task, models in chains.items():
        assert dead not in models, f"цепочка {task} использует мёртвую claude-3.5-sonnet"
