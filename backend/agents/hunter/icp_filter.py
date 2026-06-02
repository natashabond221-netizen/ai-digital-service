"""
ICP-фильтр — дешёвый Python-отсев ДО LLM-квалификации.

Источник правил: .claude/icp/auto-sales.md §2, §3, §5, §9.

Цель — отсеять очевидно непрофильное (банкроты, госы, бюджетники,
филиалы, инфобизнес, слишком молодые/старые/маленькие/большие)
без обращений к LLM. Один прогон по 10 000 компаний из DaData →
~9 000 отсеется здесь, бюджет на LLM экономится.

Фильтр работает поверх «суррогатного» dict, описывающего лида:
- name: str
- inn: str
- okved: str (главный)
- okveds_extra: list[str] (доп. ОКВЭДы из find-party)
- revenue_rub: int | None
- employees: int | None
- registration_date_iso: str | None  (YYYY-MM-DD)
- state_status: str  ("ACTIVE" / "LIQUIDATING" / ...)
- branch_type: str  ("MAIN" / "BRANCH")
- opf_short: str  ("ООО" / "ИП" / "АО" / ...)
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

# --- Стоп-слова из ICP §3 (case-insensitive substring) ---

NAME_STOPWORDS: tuple[str, ...] = (
    "ликвидация",
    "конкурсный",
    "арбитражный",
    "банкрот",
    "управляющий",
    "ликвидатор",
    "филиал",
    "представительство",
    "казённое",
    "казенное",
    "муниципальное",
    "бюджетное",
    "автономное учреждение",
    "религиозн",
    "политическ",
    "адвокатск",
    "нотариальн",
    "снт",
    "тсж",
    "жск",
    "гск",
    # инфобизнес и сетевой маркетинг (ICP §3 уточнение от владельца)
    "инфобизнес",
    "инфопродукт",
    "сетевой маркетинг",
    "mlm",
    "многоуровневый маркетинг",
)

# Стоп-ОКВЭДы: госорганы, благотворительность, религия, политика
STOP_OKVEDS: tuple[str, ...] = (
    "84.",   # государственное управление
    "94.",   # деятельность общественных и прочих организаций
    "88.",   # социальные услуги без обеспечения проживания (часто муниципальные)
    "85.11", # дошкольное образование (обычно муниципальное)
    "85.12", # начальное общее образование
    "85.13", # основное общее образование
    "85.14", # среднее общее образование
)

# Состояния юрлица: всё, кроме ACTIVE — отсев или флаг
TERMINAL_STATUSES: tuple[str, ...] = (
    "LIQUIDATED",
    "LIQUIDATING",
    "BANKRUPT",
    "REORGANIZING",
)


@dataclass(frozen=True)
class FilterDecision:
    """Решение фильтра по одному лиду."""
    passed: bool
    reasons: tuple[str, ...]  # для лога: почему отсеяли (или почему пропустили)

    @classmethod
    def reject(cls, *reasons: str) -> "FilterDecision":
        return cls(passed=False, reasons=reasons)

    @classmethod
    def accept(cls, *reasons: str) -> "FilterDecision":
        return cls(passed=True, reasons=reasons or ("ok",))


@dataclass
class IcpThresholds:
    """Пороги фильтра. По умолчанию — из ICP «Авто-Сейлз» §2."""
    min_revenue_rub: int = 12_000_000
    max_revenue_rub: int = 500_000_000
    min_employees: int = 5
    max_employees: int = 100
    min_company_age_years: int = 2

    # Если revenue/employees недоступны (бывает на бесплатном тарифе DaData) —
    # не отсеиваем, а пропускаем дальше для ручного просмотра.
    # Иначе на старте отсеется почти всё.
    allow_missing_finance: bool = True


def _has_stop_substring(text: str | None, stopwords: tuple[str, ...]) -> str | None:
    if not text:
        return None
    low = text.lower()
    return next((w for w in stopwords if w in low), None)


def _starts_with_any(okved: str | None, prefixes: tuple[str, ...]) -> str | None:
    if not okved:
        return None
    return next((p for p in prefixes if okved.startswith(p)), None)


def _company_age_years(registration_date_iso: str | None) -> float | None:
    if not registration_date_iso:
        return None
    try:
        reg = datetime.fromisoformat(registration_date_iso).date()
    except ValueError:
        return None
    today = date.today()
    return (today - reg).days / 365.25


def passes_icp(
    lead: dict[str, Any],
    thresholds: IcpThresholds | None = None,
    niche_preset_key: str | None = None,
) -> FilterDecision:
    """Главная функция фильтра. Возвращает FilterDecision.

    Lead — словарь с полями (см. модуль-док). Все поля опциональны:
    отсутствие critical-поля трактуется консервативно — пропускаем
    дальше для ручной проверки.
    """
    th = thresholds or IcpThresholds()

    # 1. Статус юрлица — обязателен ACTIVE
    status = (lead.get("state_status") or "").upper()
    if status in TERMINAL_STATUSES:
        return FilterDecision.reject(f"state={status}")

    # 2. Только головные организации
    branch_type = (lead.get("branch_type") or "").upper()
    if branch_type and branch_type != "MAIN":
        return FilterDecision.reject(f"branch_type={branch_type}")

    # 3. Стоп-слова в имени
    name = lead.get("name") or ""
    bad_word = _has_stop_substring(name, NAME_STOPWORDS)
    if bad_word:
        return FilterDecision.reject(f"name_stopword={bad_word!r}")

    # 4. Стоп-ОКВЭДы (главный + дополнительные)
    okved = lead.get("okved")
    bad_okved = _starts_with_any(okved, STOP_OKVEDS)
    if bad_okved:
        return FilterDecision.reject(f"stop_okved={okved} (prefix={bad_okved})")
    for extra in lead.get("okveds_extra") or ():
        bad_extra = _starts_with_any(extra, STOP_OKVEDS)
        if bad_extra:
            return FilterDecision.reject(f"stop_okved_extra={extra}")

    # 5. Возраст компании. Для marketplace_seller порог смягчён до 1 года —
    # селлеры — молодая индустрия, много компаний < 2 лет. См. spec 2026-06-02.
    min_age = 1 if niche_preset_key == "marketplace_seller" else th.min_company_age_years
    age = _company_age_years(lead.get("registration_date_iso"))
    if age is not None and age < min_age:
        return FilterDecision.reject(f"too_young={age:.1f}y < {min_age}y")

    # 6. Финансовые рамки (если данные есть)
    revenue = lead.get("revenue_rub")
    if revenue is not None:
        if revenue < th.min_revenue_rub:
            return FilterDecision.reject(f"revenue_low={revenue}")
        if revenue > th.max_revenue_rub:
            return FilterDecision.reject(f"revenue_high={revenue}")
    elif not th.allow_missing_finance:
        return FilterDecision.reject("revenue_missing")

    # 7. Размер штата
    employees = lead.get("employees")
    if employees is not None:
        if employees < th.min_employees:
            return FilterDecision.reject(f"employees_low={employees}")
        if employees > th.max_employees:
            return FilterDecision.reject(f"employees_high={employees}")
    elif not th.allow_missing_finance:
        return FilterDecision.reject("employees_missing")

    return FilterDecision.accept(
        f"age={age:.1f}y" if age is not None else "age=unknown",
        f"revenue={revenue}" if revenue is not None else "revenue=unknown",
        f"employees={employees}" if employees is not None else "employees=unknown",
    )


__all__ = [
    "FilterDecision",
    "IcpThresholds",
    "passes_icp",
    "NAME_STOPWORDS",
    "STOP_OKVEDS",
    "TERMINAL_STATUSES",
]
