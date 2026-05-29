"""Sprint 15: Site Reality Check Agent.

Proveryaet sootvetstvie deyatel'nosti sayta niche-presetu kampanii cherez
Perplexity Sonar. Vyzyvaetsya iz hunter/runner posle contact_finder.
"""
from backend.agents.site_reality.models import SiteRealityResult
# MIN_SUMMARY_LEN -- istochnik istiny v parser.py (gating tam zhe).
# Zdes' re-export dlya vneshnih potrebiteley (test'y, final_stage_decision).
from backend.agents.site_reality.parser import MIN_SUMMARY_LEN
from backend.agents.site_reality.runner import check_site_reality

CONFIDENCE_THRESHOLD = 0.7

__all__ = [
    "SiteRealityResult",
    "check_site_reality",
    "CONFIDENCE_THRESHOLD",
    "MIN_SUMMARY_LEN",
]
