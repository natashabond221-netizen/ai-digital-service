from __future__ import annotations

from backend.agents.consultant.config import load_tenant_config
from backend.core.llm_router import MODEL_CHAINS


def test_consultant_chain_exists_and_multi_provider():
    chain = MODEL_CHAINS["consultant"]
    assert len(chain) >= 2, "нужно >=2 моделей для fallback"
    providers = {m.split("/")[1] if m.startswith("openrouter/") else m.split("/")[0] for m in chain}
    assert len(providers) >= 2, "модели должны быть от разных провайдеров"


def test_load_tenant_config_ai_digital_service():
    cfg = load_tenant_config("ai_digital_service")
    assert cfg.tenant_id == "ai_digital_service"
    assert len(cfg.knowledge.products) == 7
    assert cfg.guardrails.max_messages_per_session == 30
    assert "техническ" in cfg.guardrails.on_timeline_question.lower()


def test_config_has_no_raw_jargon():
    cfg = load_tenant_config("ai_digital_service")
    assert "SMB" not in cfg.knowledge.about
    assert "MAS" not in cfg.knowledge.about
