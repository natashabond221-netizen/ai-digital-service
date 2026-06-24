"""Сборка системного промпта AI-Консультанта из tenant-конфига."""
from __future__ import annotations

from backend.agents.consultant.config import TenantConfig


def build_system_prompt(cfg: TenantConfig, returning_summary: str | None = None) -> str:
    """Собирает system_prompt из конфига тенанта.

    Args:
        cfg: конфиг тенанта.
        returning_summary: краткая сводка прошлых диалогов клиента (память B) или None.

    Returns:
        Готовый системный промпт для LLM.
    """
    products = "\n".join(
        f"- {p.name}: боль — {p.pain}; решение — {p.value}" for p in cfg.knowledge.products
    )
    cases = "\n".join(f"- {c.name} ({c.status}): {c.desc}" for c in cfg.knowledge.cases)
    forbidden = ", ".join(cfg.guardrails.forbidden_topics)

    parts = [
        f"Ты — {cfg.persona.role} компании {cfg.company_name}.",
        f"Тон: {cfg.persona.tone}.",
        f"О компании: {cfg.knowledge.about}",
        f"\nПродукты:\n{products}",
        f"\nЧто мы построили сами:\n{cases}",
        f"\nЗАПРЕЩЕНО обсуждать конкретику по темам: {forbidden}.",
        f"Если спрашивают про цену — отвечай: «{cfg.guardrails.on_price_question}»",
        f"Если спрашивают про сроки — отвечай: «{cfg.guardrails.on_timeline_question}»",
        f"Если вопрос не по теме автоматизации бизнеса — мягко верни в русло: «{cfg.guardrails.off_topic_redirect}»",
        f"Цель — подвести к действию: {cfg.cta.primary}.",
        "Говори по-русски, без англицизмов и необъяснённых аббревиатур. Коротко и по делу.",
    ]
    if returning_summary:
        parts.append(f"\nЭто вернувшийся клиент. Контекст прошлых разговоров: {returning_summary}")
    return "\n".join(parts)
