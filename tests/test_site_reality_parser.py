"""Sprint 15: parser otveta Perplexity + post-validatsiya."""
from __future__ import annotations

import json

from backend.agents.site_reality.parser import parse_response


def _full_json(**overrides: object) -> str:
    base = {
        "site_summary": "Юридические услуги для бизнеса в Москве, более 15 лет.",
        "network_type": "hq",
        "branch_of_name": None,
        "is_matched": True,
        "confidence": 0.85,
        "evidence": ["Юр.сопровождение бизнеса"],
    }
    base.update(overrides)  # type: ignore[arg-type]
    return json.dumps(base, ensure_ascii=False)


def test_parser_clean_json() -> None:
    res = parse_response(_full_json())
    assert res.is_matched is True
    assert res.network_type == "hq"
    assert res.confidence == 0.85
    assert res.skip_reason is None
    assert res.site_summary.startswith("Юридические")


def test_parser_strips_preamble() -> None:
    raw = "Here is the analysis you requested:\n\n" + _full_json()
    res = parse_response(raw)
    assert res.is_matched is True
    assert res.skip_reason is None


def test_parser_invalid_json() -> None:
    res = parse_response("not a json at all {{{}")
    assert res.skip_reason == "invalid_json"
    assert res.is_matched is None
    assert res.confidence == 0.0


def test_parser_invalid_network_type() -> None:
    res = parse_response(_full_json(network_type="branch_office"))  # ne v enume
    assert res.skip_reason == "invalid_json"
    assert res.is_matched is None


def test_parser_confidence_out_of_range() -> None:
    res = parse_response(_full_json(confidence=1.5))
    assert res.skip_reason == "invalid_json"


def test_parser_empty_summary_forces_skip() -> None:
    """site_summary < 30 simvolov -> confidence=0.0, is_matched=None, skip_reason."""
    res = parse_response(_full_json(site_summary="Сайт в разработке"))  # 17 simv
    assert res.skip_reason == "empty_summary"
    assert res.is_matched is None
    assert res.confidence == 0.0


def test_parser_evidence_capped_returns_skip() -> None:
    """Bol'she 3 tsitat -> Pydantic max_length=3 srazu padaet -> invalid_json."""
    res = parse_response(_full_json(evidence=["a", "b", "c", "d"]))
    assert res.skip_reason == "invalid_json"


def test_parser_passes_metadata_through() -> None:
    """inn / elapsed_ms / prompt_version pridut iz runner-a, parser ikh prokidyvaet."""
    res = parse_response(_full_json(), inn="7707083893", elapsed_ms=234, prompt_version="v1.0")
    assert res.inn == "7707083893"
    assert res.elapsed_ms == 234
    assert res.prompt_version == "v1.0"


def test_parser_non_string_raw_is_fail_soft() -> None:
    """Kontrakt: fail-soft dazhe pri tipovoy nesootvetstvii (int/None/dict)."""
    for bogus in (None, 123, {"hi": "no"}, []):
        res = parse_response(bogus)  # type: ignore[arg-type]
        assert res.skip_reason == "invalid_json"
        assert res.is_matched is None
        assert res.confidence == 0.0
