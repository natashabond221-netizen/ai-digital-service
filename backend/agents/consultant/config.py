"""Загрузка и валидация tenant-конфига AI-Консультанта."""
from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel

_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config" / "consultant"


class Persona(BaseModel):
    role: str
    tone: str
    greeting: str


class Product(BaseModel):
    name: str
    pain: str
    value: str


class Case(BaseModel):
    name: str
    status: str
    desc: str


class Knowledge(BaseModel):
    about: str
    products: list[Product]
    cases: list[Case]


class Guardrails(BaseModel):
    forbidden_topics: list[str]
    off_topic_redirect: str
    on_price_question: str
    on_timeline_question: str
    max_messages_per_session: int
    error_fallback: str


class Cta(BaseModel):
    primary: str
    hot_lead_signal: list[str]


class TenantConfig(BaseModel):
    tenant_id: str
    company_name: str
    language: str
    persona: Persona
    knowledge: Knowledge
    guardrails: Guardrails
    cta: Cta


def load_tenant_config(tenant_id: str) -> TenantConfig:
    """Читает YAML-конфиг тенанта и валидирует его в TenantConfig.

    Args:
        tenant_id: имя файла без .yaml в backend/config/consultant/.

    Returns:
        Провалидированный TenantConfig.

    Raises:
        FileNotFoundError: если файла конфига нет.
    """
    path = _CONFIG_DIR / f"{tenant_id}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"Конфиг тенанта не найден: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return TenantConfig(**data)
