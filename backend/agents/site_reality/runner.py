"""Site Reality Check runner: odin vyzov Perplexity na lid.

Bez retry. Pri lyubom sboye -- fail-soft (skip_reason != None,
is_matched=None, confidence=0.0). final_stage_decision otpravit takie
lidy v DISCOVERED (pravilo #4).
"""
from __future__ import annotations

import time

from loguru import logger

from backend.agents.site_reality.models import SiteRealityResult
from backend.agents.site_reality.parser import parse_response
from backend.agents.site_reality.prompts import (
    SITE_REALITY_PROMPT_VERSION,
    build_prompt,
)
from backend.core.llm_router import _call_openrouter

MODEL_ID = "perplexity/sonar"
TEMPERATURE = 0.1
MAX_TOKENS = 800

_SYSTEM_PROMPT = (
    "Ты бизнес-аналитик, который анализирует сайты компаний для определения "
    "их реальной деятельности и принадлежности к сетям. Отвечай строго "
    "в формате JSON, без markdown-обёртки."
)


async def check_site_reality(
    *,
    inn: str,
    name: str,
    website: str,
    niche: str,
) -> SiteRealityResult:
    """Odin vyzov Perplexity dlya lida.

    Args:
        inn: ИНН (dlya logov i tela otveta).
        name: nazvanie kompanii.
        website: polnyy URL sayta.
        niche: identifikator niche-preseta kampanii (klyuch v NICHE_DESCRIPTIONS).

    Returns:
        SiteRealityResult so skip_reason=None pri uspekhe, ili so skip_reason
        ("perplexity_error" | "invalid_json" | "empty_summary") pri sboye.
    """
    started = time.monotonic()
    try:
        user_prompt = build_prompt(name=name, inn=inn, website=website, niche=niche)
    except KeyError:
        logger.warning("site_reality: neizvestnyy niche '{}', fail-soft", niche)
        return _failed_result("perplexity_error", inn=inn, started=started)

    try:
        raw = await _call_openrouter(
            model_id=MODEL_ID,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=TEMPERATURE,
            max_tokens=MAX_TOKENS,
        )
    except Exception as e:  # noqa: BLE001 -- fail-soft po dizaynu
        logger.warning("site_reality: Perplexity upal dlya ИНН {}: {}", inn, e)
        return _failed_result("perplexity_error", inn=inn, started=started)

    elapsed_ms = int((time.monotonic() - started) * 1000)
    return parse_response(
        raw,
        inn=inn,
        elapsed_ms=elapsed_ms,
        prompt_version=SITE_REALITY_PROMPT_VERSION,
    )


def _failed_result(reason: str, *, inn: str, started: float) -> SiteRealityResult:
    """Vyravneno s parser._failed: reason positional, ostal'noe kwargs."""
    return SiteRealityResult(
        inn=inn,
        site_summary=None,
        network_type=None,
        is_matched=None,
        confidence=0.0,
        branch_of_name=None,
        evidence=[],
        skip_reason=reason,
        elapsed_ms=int((time.monotonic() - started) * 1000),
        prompt_version=SITE_REALITY_PROMPT_VERSION,
    )
