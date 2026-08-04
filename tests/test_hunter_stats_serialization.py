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


def test_stats_to_dict_includes_apify_fields():
    """Спека 2026-08-04 §7.1: счётчики Apify и phone_only должны долетать до UI."""
    stats = HunterStats(
        apify_batches=2,
        apify_lookups=16,
        apify_matched=9,
        apify_rejected_match=3,
        apify_not_found=4,
        apify_errors=1,
        apify_charged_usd=0.13,
        apify_skipped_budget=5,
        apify_skipped_ttl=7,
        phone_only=6,
    )

    d = _stats_to_dict(stats)

    assert d["apify_batches"] == 2
    assert d["apify_lookups"] == 16
    assert d["apify_matched"] == 9
    assert d["apify_rejected_match"] == 3
    assert d["apify_not_found"] == 4
    assert d["apify_errors"] == 1
    assert d["apify_charged_usd"] == 0.13
    assert d["apify_skipped_budget"] == 5
    assert d["apify_skipped_ttl"] == 7
    assert d["phone_only"] == 6


def test_stats_to_dict_serializes_every_field():
    """Структурная страховка от того же класса бага в будущем.

    `_stats_to_dict` — ручной литерал. Любое новое поле HunterStats, забытое
    в нём, молча не долетит до UI (баги 2026-06-02 и Sprint 15). Здесь этот
    разрыв ловится автоматически, без ручного перечисления полей.
    """
    import dataclasses

    d = _stats_to_dict(HunterStats())
    missing = {f.name for f in dataclasses.fields(HunterStats)} - set(d)
    assert not missing, f"поля HunterStats не сериализуются: {sorted(missing)}"
