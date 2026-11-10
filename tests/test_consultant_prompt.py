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


# --- 10.11: живой диалог на сайте ---

def test_цены_одна_лестница_без_пакетов_кворка():
    """Пакеты Эконом/Стандарт/Бизнес (30/50/80) — с Kwork; в письмах и на Авито их нет."""
    p = build_system_prompt(load_tenant_config("ai_digital_service"))
    for word in ("Эконом", "Стандарт", "Бизнес 80", "50 000", "80 000", "30, 50 и 80"):
        assert word not in p


def test_не_отправляет_в_форму_тех_кто_уже_оставил_контакты():
    """В чат пускают только после имени и email/телефона — форма внизу лишняя."""
    cfg = load_tenant_config("ai_digital_service")
    for text in (cfg.cta.primary, cfg.guardrails.on_price_question):
        assert "форм" not in text.lower()
    assert "контакт" in cfg.cta.primary


def test_не_выдумывает_возможности():
    """Бот обещал «продублировать звонком» и SMS — этого нет."""
    p = build_system_prompt(load_tenant_config("ai_digital_service"))
    assert "Называй только возможности из описания продуктов" in p
    assert "SMS" in p and "звонки" in p
