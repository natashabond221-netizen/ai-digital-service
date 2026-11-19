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
    assert len(cfg.knowledge.products) == 8  # 03.11: + простой бот и система; 19.11: + ассистент для соцсетей
    assert cfg.guardrails.max_messages_per_session == 30
    assert "10 рабочих дней" in cfg.guardrails.on_timeline_question


def test_config_has_no_raw_jargon():
    cfg = load_tenant_config("ai_digital_service")
    assert "SMB" not in cfg.knowledge.about
    assert "MAS" not in cfg.knowledge.about


def test_цены_консультанта_совпадают_с_сайтом():
    """03.11: лестница цен — сайт и AI-консультант называют одно и то же,
    иначе заказчик из письма с КП на 60 000 увидит «бот от 10 000» без пояснений."""
    from pathlib import Path
    cfg = load_tenant_config("ai_digital_service")
    faq = (Path(__file__).parents[1] / "frontend/site/index.html").read_text(encoding="utf-8")
    for price in ("от 10 000 ₽", "от 30 000 ₽", "от 60 000 ₽", "от 140 000 ₽", "от 15 000 ₽"):
        assert price in cfg.guardrails.on_price_question, price
        assert price in faq, price
