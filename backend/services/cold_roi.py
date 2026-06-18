"""ROI-расчёт для ХОЛОДНОЙ ветки (порт формулы из frontend/forms/roi.html).

KNOWN TECHDEBT: дублирует JS calculate() в roi.html (тёплая ветка). Тёплый
roi.html НЕ трогаем. Унификация в единый бэк-расчёт — отдельный спринт.
Числа обязаны совпадать с JS для одинаковых входов (см. tests/test_cold_roi.py).

Порт 1:1 с roi.html:
  AUTOMATION_FACTOR = 0.7, WORK_HOURS_PER_MONTH = 160.
  parseNum: чистит нецифровое, ',' → '.', не-число → 0.
  Math.round в JS = round-half-up → math.floor(x + 0.5).
  В каждой нише `if (!a || !b || ...) return null` — 0 трактуется как
  незаполнено (в JS `!0` истинно), поэтому 0 → None.
  calculate() при неизвестной нише возвращает null (НЕ fallback).
"""
from __future__ import annotations

import math

AUTOMATION_FACTOR = 0.7
WORK_HOURS_PER_MONTH = 160


def _num(answers: dict, key: str) -> float:
    """Аналог JS parseNum: чистит нецифровое, ',' → '.', не-число → 0."""
    raw = str(answers.get(key, ""))
    cleaned = "".join(ch for ch in raw if ch.isdigit() or ch in ".,").replace(",", ".")
    try:
        n = float(cleaned)
    except ValueError:
        return 0.0
    return n if math.isfinite(n) else 0.0


def _round(x: float) -> int:
    """JS Math.round (round-half-up), а не банковское round()."""
    return math.floor(x + 0.5)


def _assistant(a: dict) -> int | None:
    hours_day = _num(a, "qra1_hours_per_day")
    people = _num(a, "qra2_people")
    salary = _num(a, "qra3_salary")
    if not hours_day or not people or not salary:
        return None
    hours_per_month = hours_day * 22 * people
    cost_per_hour = salary / WORK_HOURS_PER_MONTH
    return _round(hours_per_month * cost_per_hour * AUTOMATION_FACTOR)


def _manufacturing(a: dict) -> int | None:
    hours = _num(a, "qrm1_hours_per_week")
    people = _num(a, "qrm2_people")
    salary = _num(a, "qrm3_salary")
    if not hours or not people or not salary:
        return None
    hours_per_month = hours * 4 * people
    cost_per_hour = salary / WORK_HOURS_PER_MONTH
    return _round(hours_per_month * cost_per_hour * AUTOMATION_FACTOR)


def _legal(a: dict) -> int | None:
    docs = _num(a, "qrl1_docs_per_month")
    minutes = _num(a, "qrl2_minutes_per_doc")
    rate = _num(a, "qrl3_hourly_rate")
    if not docs or not minutes or not rate:
        return None
    hours_per_month = (docs * minutes) / 60
    return _round(hours_per_month * rate * AUTOMATION_FACTOR)


def _wholesale(a: dict) -> int | None:
    leads = _num(a, "qrw1_leads_per_month")
    minutes = _num(a, "qrw2_minutes_per_kp")
    margin = _num(a, "qrw3_margin_per_deal")
    if not leads or not minutes or not margin:
        return None
    # +30% заявок, конверсия ~5% (как в JS calcWholesale).
    extra_deals = leads * 0.30 * 0.05
    return _round(extra_deals * margin)


def _services(a: dict) -> int | None:
    requests = _num(a, "qrs1_requests_per_day")
    minutes = _num(a, "qrs2_minutes_per_request")
    salary = _num(a, "qrs3_admin_salary")
    if not requests or not minutes or not salary:
        return None
    hours_per_month = (requests * minutes * 22) / 60
    cost_per_hour = salary / WORK_HOURS_PER_MONTH
    return _round(hours_per_month * cost_per_hour * AUTOMATION_FACTOR)


def _seller(a: dict) -> int | None:
    revenue = _num(a, "qrsl1_revenue_mp")
    lost_pct = _num(a, "qrsl3_lost_share_pct")
    if not revenue or not lost_pct:
        return None
    return _round(revenue * (lost_pct / 100) * AUTOMATION_FACTOR)


_CALCULATORS = {
    "assistant": _assistant,
    "manufacturing": _manufacturing,
    "legal": _legal,
    "wholesale": _wholesale,
    "services": _services,
    "seller": _seller,
}


def compute_cold_roi(niche_type: str | None, roi_answers: dict) -> int | None:
    """Выгода ₽/мес или None. Порт JS calculate(): неизвестная ниша → None."""
    calc = _CALCULATORS.get(niche_type or "")
    if calc is None:
        return None
    return calc(roi_answers)
