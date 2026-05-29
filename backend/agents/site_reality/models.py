"""Kontrakt SiteRealityResult + Pydantic-validatsiya syrogo otveta LLM."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field


@dataclass
class SiteRealityResult:
    """Itog raboty Site Reality Check Agent'a dlya odnogo lida.

    Polya zapisyvayutsya v Lead.enrichment["site_reality"] cherez
    to_enrichment_dict(). Pole inn -- tol'ko dlya logov, v enrichment
    ne idyot (uzhe est' v Lead.inn).

    is_matched=None -- tekhnicheskiy "neizvestno" (skip ili fail-soft).
    Vmeste s is_matched=None ZAPOLNYAETSYA skip_reason, chtoby
    final_stage_decision korrektno otrabotal pravilo #4 (DISCOVERED).
    """

    inn: str
    site_summary: str | None
    network_type: Literal["hq", "branch", "independent"] | None
    is_matched: bool | None
    confidence: float  # 0.0..1.0
    branch_of_name: str | None
    evidence: list[str]
    skip_reason: str | None  # None pri uspekhe
    elapsed_ms: int
    prompt_version: str

    def __post_init__(self) -> None:
        # Invariant: is_matched=None vsegda paritsya so skip_reason != None.
        # Bez etogo final_stage_decision ne smozhet otlichit' "skip / fail-soft"
        # ot "model' otvetila no my ne ponyali" -- a pravila #3-#7 raznye.
        if self.is_matched is None and not self.skip_reason:
            raise ValueError(
                "is_matched=None trebuet skip_reason != None"
            )

    def to_enrichment_dict(self) -> dict[str, Any]:
        return {
            "site_summary": self.site_summary,
            "network_type": self.network_type,
            "is_matched": self.is_matched,
            "confidence": self.confidence,
            "branch_of_name": self.branch_of_name,
            "evidence": list(self.evidence),
            "skip_reason": self.skip_reason,
            "elapsed_ms": self.elapsed_ms,
            "prompt_version": self.prompt_version,
        }


class _RealityRaw(BaseModel):
    """Syroy otvet Perplexity (do post-validatsii v parser.py).

    Pydantic gwarantiruet tipy, diapazon confidence i enum network_type.
    Pole branch_of_name optional (None pri network_type != "branch").
    """

    site_summary: str
    network_type: Literal["hq", "branch", "independent"]
    branch_of_name: str | None = None
    is_matched: bool
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list, max_length=3)
