"""Sprint 15: Site Reality Check Agent.

Proveryaet sootvetstvie deyatel'nosti sayta niche-presetu kampanii cherez
Perplexity Sonar. Vyzyvaetsya iz hunter/runner posle contact_finder.
"""
from backend.agents.site_reality.models import SiteRealityResult

# Runner imported in Task 5 -- ostavlyaem zakommentirovannym poka:
# from backend.agents.site_reality.runner import check_site_reality

CONFIDENCE_THRESHOLD = 0.7
MIN_SUMMARY_LEN = 30

__all__ = [
    "SiteRealityResult",
    "CONFIDENCE_THRESHOLD",
    "MIN_SUMMARY_LEN",
]
