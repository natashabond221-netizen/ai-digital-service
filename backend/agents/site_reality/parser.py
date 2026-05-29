"""Parsing syrogo otveta Perplexity v SiteRealityResult.

Tsep' obrabotki:
  1. Regex vyrezaet pervyy {...}-obyekt (zashchita ot preambul).
  2. json.loads -> pri oshibke skip_reason="invalid_json".
  3. _RealityRaw validiruet tipy, diapazony, enum.
  4. Post-validatsiya: site_summary < MIN_SUMMARY_LEN -> skip_reason="empty_summary".

Fail-soft po dizaynu: lyubaya tekhnicheskaya oshibka -> skip_reason != None,
is_matched=None, confidence=0.0. runner.py prokidyvaet metadannye
(inn, elapsed_ms, prompt_version) cherez kwargs.
"""
from __future__ import annotations

import json
import re

from loguru import logger
from pydantic import ValidationError

from backend.agents.site_reality.models import SiteRealityResult, _RealityRaw

# Minimum site_summary length (characters) to consider the response usable.
# Must match backend.agents.site_reality.MIN_SUMMARY_LEN.
MIN_SUMMARY_LEN = 30

_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def _failed(
    reason: str,
    *,
    inn: str = "",
    elapsed_ms: int = 0,
    prompt_version: str = "v1.0",
) -> SiteRealityResult:
    return SiteRealityResult(
        inn=inn,
        site_summary=None,
        network_type=None,
        is_matched=None,
        confidence=0.0,
        branch_of_name=None,
        evidence=[],
        skip_reason=reason,
        elapsed_ms=elapsed_ms,
        prompt_version=prompt_version,
    )


def parse_response(
    raw: str,
    *,
    inn: str = "",
    elapsed_ms: int = 0,
    prompt_version: str = "v1.0",
) -> SiteRealityResult:
    """Razobrat' syroy tekst-otvet Perplexity v SiteRealityResult.

    Args:
        raw: vse, chto vernul LLM (vozmozhno s preambuloy).
        inn / elapsed_ms / prompt_version: metadannye, prokidyvayemye iz runner-a.
    """
    # Strakhovka: _call_openrouter() typirovan -> str, no kontrakt fail-soft
    # obyazyvaet vyzhit' i pri tipovoy nesootvetstvii (None / int / vy chayno).
    safe_raw = raw if isinstance(raw, str) else ""
    match = _JSON_OBJECT_RE.search(safe_raw)
    if not match:
        logger.warning(
            "site_reality: ne nashli JSON v otvete LLM (len={})", len(safe_raw)
        )
        return _failed(
            "invalid_json",
            inn=inn,
            elapsed_ms=elapsed_ms,
            prompt_version=prompt_version,
        )

    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as e:
        logger.warning("site_reality: json.loads upal: {}", e)
        return _failed(
            "invalid_json",
            inn=inn,
            elapsed_ms=elapsed_ms,
            prompt_version=prompt_version,
        )

    try:
        validated = _RealityRaw.model_validate(data)
    except ValidationError as e:
        logger.warning("site_reality: Pydantic-validatsiya upala: {}", e)
        return _failed(
            "invalid_json",
            inn=inn,
            elapsed_ms=elapsed_ms,
            prompt_version=prompt_version,
        )

    if len(validated.site_summary) < MIN_SUMMARY_LEN:
        logger.info(
            "site_reality: pustoy summary ({} simv) -> empty_summary",
            len(validated.site_summary),
        )
        # Partial-failure path: sayt validnyy, no zaglushka tipa "Сайт в разработке".
        # SOKHRANYAEM site_summary/network_type/evidence -- Inbox pokazhet ikh
        # operatoru. NE zamenyay etot blok na _failed("empty_summary"), inache
        # poteryaem partial-context, kotoryy nuzhen dlya ruchnogo razbora.
        return SiteRealityResult(
            inn=inn,
            site_summary=validated.site_summary,
            network_type=validated.network_type,
            is_matched=None,
            confidence=0.0,
            branch_of_name=validated.branch_of_name,
            evidence=list(validated.evidence),
            skip_reason="empty_summary",
            elapsed_ms=elapsed_ms,
            prompt_version=prompt_version,
        )

    return SiteRealityResult(
        inn=inn,
        site_summary=validated.site_summary,
        network_type=validated.network_type,
        is_matched=validated.is_matched,
        confidence=validated.confidence,
        branch_of_name=validated.branch_of_name,
        evidence=list(validated.evidence),
        skip_reason=None,
        elapsed_ms=elapsed_ms,
        prompt_version=prompt_version,
    )
