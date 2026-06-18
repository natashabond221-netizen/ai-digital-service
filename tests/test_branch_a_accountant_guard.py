"""Страховка ветки A для accountant (техдолг whitelist niche_type).

Task 0 выявил: PACKAGE_TO_TYPE даёт 7 niche_type (включая accountant), но
VALID_NICHE_TYPES в briefer = 6 (без accountant). Документируем, что ветка A
для ОКВЭД 69.20 (Авто-Бухгалтер → accountant) НЕ падает: calculate_score даёт
wholesale-fallback (см. briefer/runner.py::calculate_score), pitch корректен.
См. project_niche_techdebt_whitelist / project_accountant_niche_backlog.
"""
from __future__ import annotations

from backend.agents.briefer.runner import VALID_NICHE_TYPES
from backend.services.okved_niche_bridge import okved_to_niche


def test_accountant_niche_resolves():
    # 69.20 → accountant (через мост), не падает
    assert okved_to_niche("69.20", name="Бухучёт", inn="7700000000") == "accountant"


def test_accountant_not_in_briefer_whitelist_is_known():
    # Документируем техдолг: accountant вне VALID_NICHE_TYPES → wholesale-fallback
    # в скоринге. Ветка A при этом не падает.
    assert "accountant" not in VALID_NICHE_TYPES


def test_calculate_score_accountant_falls_back_not_crash():
    # accountant не среди явных веток calculate_score → wholesale-fallback,
    # функция не бросает и возвращает осмысленный score-словарь.
    from backend.agents.briefer.runner import calculate_score

    result = calculate_score({}, niche_type="accountant")
    assert isinstance(result, dict)
    assert "score" in result
