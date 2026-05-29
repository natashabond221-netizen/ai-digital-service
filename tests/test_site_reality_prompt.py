"""Sprint 15: sborka promtpa Site Reality Check."""
from __future__ import annotations

import pytest

from backend.agents.site_reality.niche_descriptions import NICHE_DESCRIPTIONS
from backend.agents.site_reality.prompts import (
    SITE_REALITY_PROMPT_VERSION,
    build_prompt,
)


def test_prompt_version_is_semver_like() -> None:
    assert SITE_REALITY_PROMPT_VERSION.startswith("v")
    assert len(SITE_REALITY_PROMPT_VERSION) >= 3


def test_build_prompt_contains_all_required_fields() -> None:
    p = build_prompt(
        name="АО Юр-Эксперт",
        inn="7707083893",
        website="https://urexpert.example",
        niche="legal",
    )
    assert "АО Юр-Эксперт" in p
    assert "7707083893" in p
    assert "https://urexpert.example" in p
    # Polnoe opisanie nishi vstavleno (update-proof: pri pravke teksta opisaniya
    # test ne lomaetsya, esli kontrakt build_prompt sokhranyaetsya).
    assert NICHE_DESCRIPTIONS["legal"] in p
    # JSON-skeleton dolzhen byt' (model' otvechaet strogo JSON-om)
    assert '"site_summary"' in p
    assert '"network_type"' in p
    assert '"is_matched"' in p
    assert '"confidence"' in p
    assert '"evidence"' in p
    # Yazyk otveta -- russkiy
    assert "русск" in p.lower()


def test_build_prompt_unknown_niche_raises() -> None:
    with pytest.raises(KeyError):
        build_prompt(
            name="X",
            inn="1234567890",
            website="https://x.example",
            niche="alien_niche_42",
        )


def test_build_prompt_demands_strict_json() -> None:
    """Promtp dolzhen yasno zapretit' markdown-obyortku vokrug JSON."""
    p = build_prompt(
        name="X",
        inn="1234567890",
        website="https://x.example",
        niche="legal",
    )
    assert "markdown" in p.lower()
    assert "JSON" in p


def test_build_prompt_uses_keyword_only_args() -> None:
    """API zadayot kwargs-only -- chtoby v vyzove ne pereputat' poryadok."""
    with pytest.raises(TypeError):
        build_prompt("X", "1234", "https://x", "legal")  # type: ignore[misc]
