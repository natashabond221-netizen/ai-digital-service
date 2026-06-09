"""Sprint 16 — фикс webhook whitelist для ниши «Авто-Бухгалтер» (accountant).

Баг (тот же класс, что чинили для seller, см. test_seller_niche.py Task 9):
Pain-Mapper подписывает audit/ROI-URL с niche_type='accountant'
(PACKAGE_TO_TYPE["Авто-Бухгалтер"] == "accountant"), но whitelist в
_extract_submission и _extract_audit_submission не содержал 'accountant' →
niche_type обнулялся → подпись не сходилась → webhook возвращал 403,
анкета не доходила до briefer.

Заодно убираем дублирование: хардкод-кортежи ниш в webhooks.py заменяются
на единый источник истины VALID_NICHE_TYPES из briefer.runner.
"""
from __future__ import annotations

from backend.agents.briefer.runner import VALID_NICHE_TYPES


def _make_roi_data(niche: str) -> dict:
    """Минимальный payload ROI-формы с заданной нишей."""
    return {
        "inn": "1234567890",
        "type": niche,
        "submitted_at": "2026-06-03T10:00:00+00:00",
    }


def _make_audit_data(niche: str) -> dict:
    """Минимальный payload Audit-формы с заданной нишей."""
    return {
        "utm_inn": "1234567890",
        "type": niche,
        "submitted_at": "2026-06-03T10:00:00+00:00",
    }


def test_accountant_in_valid_niche_types():
    """'accountant' должен быть в едином источнике истины VALID_NICHE_TYPES."""
    assert "accountant" in VALID_NICHE_TYPES


def test_extract_submission_accountant_not_nulled():
    """_extract_submission: niche_type='accountant' остаётся 'accountant', не None."""
    from backend.api.webhooks import _extract_submission

    result = _extract_submission(_make_roi_data("accountant"))
    assert result["niche_type"] == "accountant", (
        f"Ожидали niche_type='accountant', получили {result['niche_type']!r}. "
        "Добавь 'accountant' в whitelist _extract_submission (webhooks.py)."
    )


def test_extract_audit_submission_accountant_not_nulled():
    """_extract_audit_submission: niche_type='accountant' остаётся 'accountant', не None.

    До фикса whitelist не содержал 'accountant' → niche_type обнулялся,
    затем Audit-webhook возвращал 403 (niche_type обязателен для подписи).
    """
    from backend.api.webhooks import _extract_audit_submission

    _, _, _, niche_type = _extract_audit_submission(_make_audit_data("accountant"))
    assert niche_type == "accountant", (
        f"Ожидали niche_type='accountant', получили {niche_type!r}. "
        "Добавь 'accountant' в whitelist _extract_audit_submission (webhooks.py)."
    )


def test_extract_submission_existing_niches_unaffected():
    """Регресс: все ниши из VALID_NICHE_TYPES проходят ROI-whitelist."""
    from backend.api.webhooks import _extract_submission

    for niche in VALID_NICHE_TYPES:
        result = _extract_submission(_make_roi_data(niche))
        assert result["niche_type"] == niche, f"Ниша {niche!r} неожиданно занулилась"


def test_extract_audit_submission_existing_niches_unaffected():
    """Регресс: все ниши из VALID_NICHE_TYPES проходят Audit-whitelist."""
    from backend.api.webhooks import _extract_audit_submission

    for niche in VALID_NICHE_TYPES:
        _, _, _, niche_type = _extract_audit_submission(_make_audit_data(niche))
        assert niche_type == niche, f"Ниша {niche!r} неожиданно занулилась в audit"


def test_extract_submission_garbage_niche_still_nulled():
    """Мусорные типы ниш по-прежнему зануляются (whitelist продолжает работать)."""
    from backend.api.webhooks import _extract_submission

    result = _extract_submission(_make_roi_data("хакер"))
    assert result["niche_type"] is None
