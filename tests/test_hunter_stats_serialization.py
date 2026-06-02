"""Регрессия: _stats_to_dict должен сериализовать ВСЕ поля, которые читает UI.

Баг (2026-06-02): UI Hunter-прогресса показывал «Без email (drop)», «Карантин
info@», «Perplexity вызовов», «Причины отсутствия email», «Источники email»,
но _stats_to_dict их не клал в словарь → всегда 0/пусто. Из-за этого разрыв
«найдено 5 → показано 1» был необъясним (3 лида дропнуты по no_email, невидимо).

Тот же класс бага, что фикс Sprint 15 («_stats_to_dict пропускал счётчики»).
"""
from __future__ import annotations

from backend.agents.hunter.jobs import _stats_to_dict
from backend.agents.hunter.runner import HunterStats


def test_stats_to_dict_includes_all_ui_consumed_fields():
    """Поля, которые render_hunter_progress читает из stats, должны
    присутствовать в сериализации (иначе UI всегда показывает 0/пусто)."""
    stats = HunterStats(
        fetched=5,
        accepted=1,
        already_contacted_skipped=1,
        no_email_skipped=3,
        low_contact_quality=2,
        perplexity_calls=4,
    )
    stats.add_no_email_reason("no_contacts_found")
    stats.add_email_source("dadata")

    d = _stats_to_dict(stats)

    # счётчики, которые UI выводит как metric
    assert d["no_email_skipped"] == 3
    assert d["low_contact_quality"] == 2
    assert d["perplexity_calls"] == 4
    # словари, которые UI выводит в expander
    assert d["no_email_reasons"] == {"no_contacts_found": 1}
    assert d["email_sources"] == {"dadata": 1}
