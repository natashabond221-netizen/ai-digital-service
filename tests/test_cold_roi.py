from __future__ import annotations

from backend.services.cold_roi import compute_cold_roi


def test_assistant_roi_matches_js():
    answers = {"qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000"}
    assert compute_cold_roi("assistant", answers) == 34650


def test_manufacturing_roi_matches_js():
    answers = {"qrm1_hours_per_week": "10", "qrm2_people": "3", "qrm3_salary": "80000"}
    assert compute_cold_roi("manufacturing", answers) == 42000


def test_legal_roi_matches_js():
    answers = {"qrl1_docs_per_month": "50", "qrl2_minutes_per_doc": "45", "qrl3_hourly_rate": "1500"}
    assert compute_cold_roi("legal", answers) == 39375


def test_wholesale_roi_matches_js():
    answers = {"qrw1_leads_per_month": "120", "qrw2_minutes_per_kp": "90", "qrw3_margin_per_deal": "80000"}
    assert compute_cold_roi("wholesale", answers) == 144000


def test_services_roi_matches_js():
    answers = {"qrs1_requests_per_day": "20", "qrs2_minutes_per_request": "30", "qrs3_admin_salary": "50000"}
    assert compute_cold_roi("services", answers) == 48125


def test_seller_roi_matches_js():
    answers = {"qrsl1_revenue_mp": "1000000", "qrsl3_lost_share_pct": "15"}
    assert compute_cold_roi("seller", answers) == 105000


def test_missing_fields_returns_none():
    assert compute_cold_roi("assistant", {}) is None


def test_zero_field_returns_none_like_js():
    # JS: if (!x ...) return null — 0 трактуется как незаполнено
    answers = {"qra1_hours_per_day": "0", "qra2_people": "2", "qra3_salary": "60000"}
    assert compute_cold_roi("assistant", answers) is None


def test_non_numeric_returns_none():
    answers = {"qra1_hours_per_day": "abc", "qra2_people": "2", "qra3_salary": "60000"}
    assert compute_cold_roi("assistant", answers) is None


def test_unknown_niche_returns_none_like_js():
    # JS calculate() при неизвестном type → return null (НЕ fallback на manufacturing)
    answers = {"qrm1_hours_per_week": "10", "qrm2_people": "3", "qrm3_salary": "80000"}
    assert compute_cold_roi(None, answers) is None
    assert compute_cold_roi("nonsense", answers) is None


def test_number_with_spaces_and_comma():
    # parseNum чистит нецифровое и меняет запятую на точку
    answers = {"qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60 000"}
    assert compute_cold_roi("assistant", answers) == 34650
