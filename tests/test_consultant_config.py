from __future__ import annotations

from backend.core.llm_router import MODEL_CHAINS


def test_consultant_chain_exists_and_multi_provider():
    chain = MODEL_CHAINS["consultant"]
    assert len(chain) >= 2, "нужно >=2 моделей для fallback"
    providers = {m.split("/")[1] if m.startswith("openrouter/") else m.split("/")[0] for m in chain}
    assert len(providers) >= 2, "модели должны быть от разных провайдеров"
