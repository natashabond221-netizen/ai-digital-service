"""Sprint 15: runner Site Reality Check -- vyzov Perplexity + fail-soft.

Proekt ne ispolzuet pytest-asyncio: async-vyzovy gonyaem cherez asyncio.run
v sync-testakh (kak v test_contact_finder.py i test_domain_health.py).
"""
from __future__ import annotations

import asyncio

import pytest

from backend.agents.site_reality.runner import check_site_reality


def _make_fake_ok():
    async def fake_call(**kwargs: object) -> str:
        return (
            '{"site_summary": "Юридические услуги для бизнеса в Москве, более 15 лет.",'
            ' "network_type": "hq", "branch_of_name": null, "is_matched": true,'
            ' "confidence": 0.9, "evidence": ["Юр. услуги для бизнеса"]}'
        )
    return fake_call


def _make_fake_503():
    async def fake_call(**kwargs: object) -> str:
        raise RuntimeError("503 Service Unavailable")
    return fake_call


def test_check_site_reality_happy_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "backend.agents.site_reality.runner._call_openrouter", _make_fake_ok()
    )
    res = asyncio.run(
        check_site_reality(
            inn="7707083893",
            name="АО Юр-Эксперт",
            website="https://urexpert.example",
            niche="legal",
        )
    )
    assert res.skip_reason is None
    assert res.is_matched is True
    assert res.network_type == "hq"
    assert res.confidence == 0.9
    assert res.inn == "7707083893"
    assert res.prompt_version.startswith("v")
    assert res.elapsed_ms >= 0


def test_check_site_reality_perplexity_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "backend.agents.site_reality.runner._call_openrouter", _make_fake_503()
    )
    res = asyncio.run(
        check_site_reality(
            inn="7707083893",
            name="X",
            website="https://x.example",
            niche="legal",
        )
    )
    assert res.skip_reason == "perplexity_error"
    assert res.is_matched is None
    assert res.confidence == 0.0


def test_check_site_reality_unknown_niche_is_fail_soft(monkeypatch: pytest.MonkeyPatch) -> None:
    """Esli vyzyvayushchy kod podsunul levyy niche -- fail-soft, ne padenie.

    NB: _call_openrouter zameshchaet'sya na "vzryvayushchuyusya" zaglushku --
    esli runner-y poydyot do nego (bag v poryadke proverok), test sloman'etsya
    yavno. Tem samym my fiksiruem chto KeyError v build_prompt ostanavlivaet
    runner DO LLM-vyzova.
    """

    async def must_not_be_called(**kwargs: object) -> str:
        raise AssertionError("LLM ne dolzhen vyzyvat'sya pri neizvestnom niche")

    monkeypatch.setattr(
        "backend.agents.site_reality.runner._call_openrouter", must_not_be_called
    )
    res = asyncio.run(
        check_site_reality(
            inn="1234567890",
            name="X",
            website="https://x.example",
            niche="alien_niche_42",
        )
    )
    assert res.skip_reason == "perplexity_error"  # KeyError v build_prompt -> fail-soft
    assert res.is_matched is None
