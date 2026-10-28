"""Тесты для сборки system_prompt AI-Консультанта."""
from __future__ import annotations

from backend.agents.consultant.config import load_tenant_config
from backend.agents.consultant.prompt import build_system_prompt


def test_prompt_includes_role_products_guardrails():
    cfg = load_tenant_config("ai_digital_service")
    p = build_system_prompt(cfg)
    assert cfg.persona.role in p
    assert "Сайт или лендинг с AI-ботом" in p
    assert cfg.guardrails.on_price_question in p
    assert cfg.guardrails.on_timeline_question in p


def test_prompt_no_raw_jargon():
    cfg = load_tenant_config("ai_digital_service")
    p = build_system_prompt(cfg)
    assert "SMB" not in p and "MAS" not in p


def test_prompt_returning_client_block():
    cfg = load_tenant_config("ai_digital_service")
    p = build_system_prompt(cfg, returning_summary="Прошлый раз спрашивал про Авто-Бухгалтера")
    assert "Авто-Бухгалтера" in p
