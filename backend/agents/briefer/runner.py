"""
Briefer-агент — Sprint 5.

Принимает ответы клиента из расширенного Tilda-аудита (5-7 вопросов),
считает score боли, рекомендует пакет (Авто-Сейлз/Юрист/Сервис/Пилорама),
поднимает стадию (BRIEFED при score ≥ порога, иначе UNDER_QUALIFIED) и шлёт
авто-письмо с чек-листом.

Архитектурное решение: скоринг изолирован в `calculate_score(answers) -> dict`.
В Sprint 6+ тело этой функции можно заменить на LLM-вызов, не трогая runner.py.

Вход аудита (поля Tilda-формы, ответы клиента):
    q1_channel: list[str]            — каналы входящих лидов
    q2_crm_time: str                  — время на ручной ввод в CRM
    q3_docs: list[str]                — какие документы создаются вручную
    q4_inventory: str                 — как ведётся складской учёт
    q5_scale: str                     — выдержит ли отдел удвоение потока
    q6_managers: str                  — кол-во менеджеров в продажах
    q7_contact: str (опционально)     — телефон/Telegram для созвона

Выход calculate_score(answers):
    {
      "score": int 0..10,
      "recommended_package": str | None,
      "urgency": "low" | "medium" | "high",
      "key_pains": list[str],
      "briefing_summary": str,
      "reasoning": str,
      "raw_answers": dict,
    }
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any

from loguru import logger
from sqlalchemy import update
from sqlalchemy.orm import Session

from backend.channels import ChannelRecipient, SendStatus
from backend.channels.email_unisender import get_email_channel
from backend.core.settings import settings
from backend.db.models import Lead, LeadStage


# Версия скоринга. Бамп при изменении правил — позволяет инвалидировать кэш
# briefing в Streamlit, если правила существенно поменялись.
# v2 (2026-05-19): добавлены 4 ветки скоринга по нише (manufacturing/legal/
# wholesale/services). Старая логика (q1_channel, q2_crm_time, …) выехала
# в _calculate_score_wholesale. Dispatcher calculate_score(answers, niche_type)
# выбирает ветку по полю `type` из Tilda-формы.
BRIEFER_VERSION = "v2"

# Имена ниш в URL — должны совпадать с PACKAGE_TO_TYPE в pain_mapper.prompts.
NICHE_MANUFACTURING = "manufacturing"
NICHE_LEGAL = "legal"
NICHE_WHOLESALE = "wholesale"
NICHE_SERVICES = "services"
NICHE_SELLER = "seller"
NICHE_ASSISTANT = "assistant"
VALID_NICHE_TYPES = (NICHE_MANUFACTURING, NICHE_LEGAL, NICHE_WHOLESALE, NICHE_SERVICES, NICHE_SELLER, NICHE_ASSISTANT)

# Пакеты — должны совпадать с pain_mapper.runner.VALID_PACKAGES.
PKG_SALES = "Авто-Сейлз"
PKG_LEGAL = "Авто-Юрист"
PKG_SERVICE = "Авто-Сервис"
PKG_WAREHOUSE = "Авто-Пилорама"
PKG_SELLER = "Авто-Селлер"
PKG_ASSISTANT = "Авто-Помощник"

# Стадии, выше которых не понижаем при поступлении аудита.
# Если лид уже WON/LOST/UNSUBSCRIBED — submission записываем, стадию не трогаем.
TERMINAL_STAGES = (LeadStage.WON, LeadStage.LOST, LeadStage.UNSUBSCRIBED)


# ════════════════════════════════════════════════════════════════════════
# Скоринг (без LLM — детерминированные правила)
# ════════════════════════════════════════════════════════════════════════


def _as_list(value: Any) -> list[str]:
    """Tilda может прислать checkbox как list, как строку через ', '/'; ' или одним
    значением. Нормализуем в list[str] (lowercase, без пробелов по краям).

    Tilda по факту разделяет multi-checkbox точкой с запятой (`Звонки; Сайт`),
    а не запятой — что отличается от документации. Поддерживаем оба разделителя.
    """
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip().lower() for v in value if v]
    if isinstance(value, str):
        if not value.strip():
            return []
        normalized = value.replace(";", ",")
        return [p.strip().lower() for p in normalized.split(",") if p.strip()]
    return [str(value).strip().lower()]


def _contains_any(haystack: list[str], needles: tuple[str, ...]) -> bool:
    """True, если в любом из элементов haystack встречается одна из подстрок."""
    return any(any(n in h for n in needles) for h in haystack)


def _calculate_score_wholesale(answers: dict[str, Any]) -> dict[str, Any]:
    """Детерминированный скоринг боли — ветка WHOLESALE (опт/снабжение, 46.*).

    Ниша Авто-Сейлз: поток входящих заявок, квалификация, КП. Это
    исходная (Sprint 5) логика — ожидает старые ключи q1_channel,
    q2_crm_time, q3_docs, q4_inventory, q5_scale, q6_managers.

    С v2 (2026-05-19) переименована из публичной `calculate_score` —
    вместо неё dispatcher `calculate_score(answers, niche_type)`.
    Контракт возвращаемого dict сохранён — см. docstring модуля.
    """
    raw_answers = dict(answers)  # сырьё для будущего LLM, не меняем

    score = 0
    # (weight, package_key, text): weight = вклад в score, package_key =
    # пакет, к которому относится боль (для подбора summary под пакет).
    weighted_pains: list[tuple[int, str | None, str]] = []
    package_votes: dict[str, int] = {PKG_SALES: 0, PKG_LEGAL: 0, PKG_SERVICE: 0, PKG_WAREHOUSE: 0}
    urgency = "low"

    # --- q1: каналы входящих лидов ---
    q1 = _as_list(answers.get("q1_channel"))
    has_whatsapp = _contains_any(q1, ("whatsapp", "wa", "ватсап"))
    has_phone = _contains_any(q1, ("звонк", "телефон", "phone"))
    has_avito = _contains_any(q1, ("авито", "avito"))
    has_site = _contains_any(q1, ("сайт", "форма", "site"))

    # --- q2: время на ручной ввод в CRM ---
    q2 = str(answers.get("q2_crm_time") or "").lower().strip()
    crm_no = "нет crm" in q2 or "без crm" in q2 or q2 == "no_crm"
    crm_long = ">30" in q2 or "30+" in q2 or "более 30" in q2 or q2 == "more_30"
    crm_medium = "15-30" in q2 or "15–30" in q2 or q2 == "15_30"
    crm_high_load = crm_long or crm_medium

    if crm_no:
        score += 2
        weighted_pains.append((2, PKG_SALES, "Нет CRM — заявки теряются"))
        package_votes[PKG_SALES] += 2
    elif crm_long:
        score += 2
        weighted_pains.append((2, PKG_SALES, "Менеджер >30 мин на ввод в CRM"))
        package_votes[PKG_SALES] += 1
    elif crm_medium:
        score += 1
        weighted_pains.append((1, PKG_SALES, "Менеджер 15–30 мин на ввод в CRM"))

    # --- q3: ручные документы ---
    q3 = _as_list(answers.get("q3_docs"))
    docs_kp = _contains_any(q3, ("кп", "коммерческое"))
    docs_contract = _contains_any(q3, ("договор", "contract"))
    docs_acts = _contains_any(q3, ("акт", "счёт", "счет", "invoice"))
    docs_any = bool(q3) and not _contains_any(q3, ("нет", "none"))

    if (docs_contract or docs_kp or docs_acts) and crm_high_load:
        score += 3
        weighted_pains.append((3, PKG_LEGAL, "Ручная подготовка договоров/КП/актов"))
        package_votes[PKG_LEGAL] += 3
    elif docs_any:
        score += 1
        weighted_pains.append((1, PKG_LEGAL, "Документы готовятся вручную"))
        package_votes[PKG_LEGAL] += 1

    # --- q4: складской учёт ---
    q4 = str(answers.get("q4_inventory") or "").lower().strip()
    inv_excel = "excel" in q4 or "эксель" in q4
    inv_none = "нет учёта" in q4 or "нет учета" in q4 or q4 == "no_inventory"
    inv_na = "неприменимо" in q4 or q4 == "na"

    # --- q5: масштабирование ---
    q5 = str(answers.get("q5_scale") or "").lower().strip()
    scale_overloaded = "уже легли" in q5 or "уже легл" in q5 or q5 == "already_overloaded"
    scale_will_fail = "ляжет" in q5 or "да" == q5 or q5 == "yes" or q5 == "will_fail"

    if (inv_excel and (scale_will_fail or scale_overloaded)) or (inv_none and not inv_na):
        score += 3
        weighted_pains.append((3, PKG_WAREHOUSE, "Складской учёт на Excel под перегрузом"))
        package_votes[PKG_WAREHOUSE] += 3
    elif inv_excel:
        score += 1
        weighted_pains.append((1, PKG_WAREHOUSE, "Учёт ведётся в Excel"))
        package_votes[PKG_WAREHOUSE] += 1

    # --- q1 + q2 комбо: лиды теряются в WA без CRM ---
    if has_whatsapp and (crm_no or crm_high_load):
        score += 3
        weighted_pains.append((3, PKG_SALES, "Заявки теряются в WhatsApp"))
        package_votes[PKG_SALES] += 3
    elif has_phone and crm_high_load:
        score += 1
        weighted_pains.append((1, PKG_SALES, "Звонки не доходят до CRM"))
        package_votes[PKG_SALES] += 1

    if has_avito and crm_high_load:
        # Авито = постоянный поток новых заявок, ручная обработка убивает
        package_votes[PKG_SERVICE] += 1
        weighted_pains.append((1, PKG_SERVICE, "Авито-заявки обрабатываются вручную"))

    if scale_overloaded:
        score += 1
        urgency = "high"
    elif scale_will_fail:
        urgency = "medium"

    # --- q6: размер компании ---
    q6 = str(answers.get("q6_managers") or "").lower().strip()
    managers_count = 0
    if ">15" in q6 or "15+" in q6 or "более 15" in q6:
        managers_count = 20
    elif "5-15" in q6 or "5–15" in q6 or "более 5" in q6:
        managers_count = 10
    elif "2-5" in q6 or "2–5" in q6 or "более 2" in q6:
        managers_count = 3
    elif "1" == q6:
        managers_count = 1

    if managers_count >= 5:
        score += 2  # «есть кому платить»
    elif managers_count >= 2:
        score += 1

    # Кэп
    score = min(score, 10)

    # Выбор пакета — кто набрал больше голосов; ничья → None
    recommended_package: str | None = None
    if any(v > 0 for v in package_votes.values()):
        max_votes = max(package_votes.values())
        leaders = [p for p, v in package_votes.items() if v == max_votes]
        if len(leaders) == 1:
            recommended_package = leaders[0]
        # При ничьей оставляем None — Pain-Mapper уже выбирал пакет, не путаем.

    # Сортируем боли по весу (тяжёлые первыми). При равном весе —
    # «своя» боль рекомендованного пакета вверх, чтобы summary не показывал
    # «Авто-Юрист» рядом с болью про CRM.
    def _pain_sort_key(item: tuple[int, str | None, str]) -> tuple[int, int]:
        weight, pkg, _ = item
        package_match_bonus = 1 if (recommended_package and pkg == recommended_package) else 0
        return (-weight, -package_match_bonus)

    weighted_pains.sort(key=_pain_sort_key)
    key_pains: list[str] = [text for _, _, text in weighted_pains]

    # Главная боль для summary — первая после сортировки. Если есть пакет,
    # предпочитаем боль из этого пакета, даже если она чуть «легче».
    top_pain = "Аудит без явных болей"
    if weighted_pains:
        if recommended_package:
            own_pains = [p for p in weighted_pains if p[1] == recommended_package]
            top_pain = own_pains[0][2] if own_pains else weighted_pains[0][2]
        else:
            top_pain = weighted_pains[0][2]

    if recommended_package:
        briefing_summary = f"Рекомендовано: {recommended_package}. Основная боль: {top_pain}"
    else:
        briefing_summary = f"Score={score}/10. {top_pain}"

    reasoning_bits: list[str] = [
        f"score={score}/10",
        f"urgency={urgency}",
        f"managers≈{managers_count}",
    ]
    if recommended_package:
        reasoning_bits.append(f"пакет голосованием: {recommended_package} ({package_votes})")
    reasoning = "; ".join(reasoning_bits)

    return {
        "score": score,
        "recommended_package": recommended_package,
        "urgency": urgency,
        "key_pains": key_pains,
        "briefing_summary": briefing_summary,
        "reasoning": reasoning,
        "raw_answers": raw_answers,
        "version": BRIEFER_VERSION,
    }


# ─── helpers для новых веток ──────────────────────────────────────────────

def _parse_number(value: Any) -> int:
    """Извлечь первое число из строки. «более 50» → 50, «10-20» → 10.

    Tilda присылает ответы input number / select как строки. Нам нужно
    хотя бы порядок величины, точное значение не обязательно.
    """
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip().lower()
    # «более N» → N
    digits = ""
    for ch in s:
        if ch.isdigit():
            digits += ch
        elif digits:
            break
    return int(digits) if digits else 0


def _build_result(
    *,
    score: int,
    recommended_package: str | None,
    urgency: str,
    weighted_pains: list[tuple[int, str | None, str]],
    raw_answers: dict[str, Any],
    reasoning_extra: list[str] | None = None,
) -> dict[str, Any]:
    """Собрать стандартный return-dict для любой ветки скоринга.

    Унифицирует сортировку болей, briefing_summary и reasoning — чтобы
    4 ветки не дублировали этот код.
    """
    score = min(score, 10)

    def _pain_sort_key(item: tuple[int, str | None, str]) -> tuple[int, int]:
        w, pkg, _ = item
        bonus = 1 if (recommended_package and pkg == recommended_package) else 0
        return (-w, -bonus)

    weighted_pains.sort(key=_pain_sort_key)
    key_pains = [text for _, _, text in weighted_pains]

    top_pain = "Аудит без явных болей"
    if weighted_pains:
        if recommended_package:
            own = [p for p in weighted_pains if p[1] == recommended_package]
            top_pain = own[0][2] if own else weighted_pains[0][2]
        else:
            top_pain = weighted_pains[0][2]

    briefing_summary = (
        f"Рекомендовано: {recommended_package}. Основная боль: {top_pain}"
        if recommended_package
        else f"Score={score}/10. {top_pain}"
    )

    reasoning_bits = [f"score={score}/10", f"urgency={urgency}"]
    if recommended_package:
        reasoning_bits.append(f"пакет по нише: {recommended_package}")
    if reasoning_extra:
        reasoning_bits.extend(reasoning_extra)
    reasoning = "; ".join(reasoning_bits)

    return {
        "score": score,
        "recommended_package": recommended_package,
        "urgency": urgency,
        "key_pains": key_pains,
        "briefing_summary": briefing_summary,
        "reasoning": reasoning,
        "raw_answers": dict(raw_answers),
        "version": BRIEFER_VERSION,
    }


# ─── _calculate_score_manufacturing ───────────────────────────────────────

def _calculate_score_manufacturing(answers: dict[str, Any]) -> dict[str, Any]:
    """Ветка production (28.*, 16.*, 25.*, 30.*, 31.*) — пакет Авто-Пилорама.

    Ожидаемые ключи (см. NICHE_QUESTIONS['manufacturing']):
        qm1_nomenclature        — int (кол-во позиций)
        qm2_accounting          — str (1С / Excel / в голове / CRM)
        qm3_hours_per_week      — int (часов на свод остатков)
        qm4_deadlines_slip      — str (да/иногда/нет)
        qm5_crm_erp             — str (название CRM/ERP или 'нет')
    """
    score = 0
    pains: list[tuple[int, str | None, str]] = []
    urgency = "low"

    nomenclature = _parse_number(answers.get("qm1_nomenclature"))
    accounting = str(answers.get("qm2_accounting") or "").lower()
    hours_per_week = _parse_number(answers.get("qm3_hours_per_week"))
    deadlines = str(answers.get("qm4_deadlines_slip") or "").lower()
    crm_erp = str(answers.get("qm5_crm_erp") or "").lower()

    # qm2 — учёт в Excel/в голове = серьёзная боль
    if "excel" in accounting or "эксел" in accounting:
        score += 2
        pains.append((2, PKG_WAREHOUSE, "Учёт остатков ведётся в Excel"))
    elif "голов" in accounting or "никак" in accounting or accounting in {"", "нет"}:
        score += 3
        pains.append((3, PKG_WAREHOUSE, "Учёт остатков не формализован («в голове»)"))
        urgency = "medium"
    elif "1с" in accounting or "crm" in accounting:
        # Учёт есть, но если 1С не связана с цехом — проблема всё равно
        score += 1
        pains.append((1, PKG_WAREHOUSE, "Есть 1С/CRM, но возможен разрыв с цехом"))

    # qm3 — часы на свод
    if hours_per_week >= 10:
        score += 3
        pains.append((3, PKG_WAREHOUSE, f"≈{hours_per_week}ч/нед на свод остатков и закупки"))
    elif hours_per_week >= 4:
        score += 2
        pains.append((2, PKG_WAREHOUSE, f"≈{hours_per_week}ч/нед на свод остатков"))
    elif hours_per_week >= 1:
        score += 1

    # qm4 — срывы сроков
    if "да" in deadlines or "часто" in deadlines or "регуляр" in deadlines:
        score += 2
        pains.append((2, PKG_WAREHOUSE, "Срывы сроков из-за нехватки материала в цехе"))
        urgency = "high"
    elif "иногда" in deadlines or "редко" in deadlines:
        score += 1
        pains.append((1, PKG_WAREHOUSE, "Иногда срывы сроков по материалам"))

    # qm5 — нет ERP/CRM усиливает остальные боли
    no_erp = "нет" in crm_erp or "никак" in crm_erp or crm_erp in {"", "—"}
    if no_erp:
        score += 1
        pains.append((1, PKG_WAREHOUSE, "Нет единой ERP/CRM"))

    # qm1 — много номенклатуры усиливает «есть кому платить»
    if nomenclature >= 500:
        score += 2
    elif nomenclature >= 100:
        score += 1

    return _build_result(
        score=score,
        recommended_package=PKG_WAREHOUSE,
        urgency=urgency,
        weighted_pains=pains,
        raw_answers=answers,
        reasoning_extra=[
            f"nomenclature={nomenclature}",
            f"hours_per_week={hours_per_week}",
        ],
    )


# ─── _calculate_score_legal ───────────────────────────────────────────────

def _calculate_score_legal(answers: dict[str, Any]) -> dict[str, Any]:
    """Ветка legal (69.*, 70.22) — пакет Авто-Юрист.

    Ожидаемые ключи (см. NICHE_QUESTIONS['legal']):
        ql1_docs_per_month       — int (договоров/актов в мес)
        ql2_lawyers              — int (юристов/помощников)
        ql3_minutes_per_doc      — int (мин на один договор)
        ql4_doc_system           — str (1С-Офис / ЭДО / Битрикс / нет)
        ql5_main_pain            — str (свободный текст)
    """
    score = 0
    pains: list[tuple[int, str | None, str]] = []
    urgency = "low"

    docs = _parse_number(answers.get("ql1_docs_per_month"))
    lawyers = _parse_number(answers.get("ql2_lawyers"))
    minutes = _parse_number(answers.get("ql3_minutes_per_doc"))
    system = str(answers.get("ql4_doc_system") or "").lower()
    main_pain = str(answers.get("ql5_main_pain") or "").strip()

    # ql1 × ql3 — общая нагрузка в часах/мес
    total_hours = (docs * minutes) / 60 if docs and minutes else 0
    if total_hours >= 40:
        score += 3
        pains.append((3, PKG_LEGAL, f"≈{int(total_hours)}ч/мес на типовые документы — нагрузка зашкаливает"))
        urgency = "high"
    elif total_hours >= 15:
        score += 2
        pains.append((2, PKG_LEGAL, f"≈{int(total_hours)}ч/мес на типовые документы"))
    elif total_hours >= 5:
        score += 1
        pains.append((1, PKG_LEGAL, "Несколько часов в месяц на типовые документы"))

    # ql3 — долго на один документ
    if minutes >= 60:
        score += 2
        pains.append((2, PKG_LEGAL, f"≈{minutes}мин на один договор — много ручной работы"))
    elif minutes >= 30:
        score += 1

    # ql4 — нет системы
    if "нет" in system or "никак" in system or system in {"", "—"}:
        score += 2
        pains.append((2, PKG_LEGAL, "Нет ЭДО/документной системы"))

    # ql2 — масштаб команды
    if lawyers >= 5:
        score += 2
    elif lawyers >= 2:
        score += 1

    # ql5 — упоминание ключевых слов
    if main_pain:
        if any(w in main_pain.lower() for w in ("ошибк", "правк", "версии", "хаос")):
            score += 1
            pains.append((1, PKG_LEGAL, f"Боль: «{main_pain[:80]}»"))

    return _build_result(
        score=score,
        recommended_package=PKG_LEGAL,
        urgency=urgency,
        weighted_pains=pains,
        raw_answers=answers,
        reasoning_extra=[
            f"docs={docs}",
            f"lawyers={lawyers}",
            f"min/doc={minutes}",
        ],
    )


# ─── _calculate_score_services ────────────────────────────────────────────

def _calculate_score_services(answers: dict[str, Any]) -> dict[str, Any]:
    """Ветка services (всё остальное) — пакет Авто-Сервис.

    Ожидаемые ключи (см. NICHE_QUESTIONS['services']):
        qs1_requests_per_day    — int (обращений в день)
        qs2_booking             — str (где запись: блокнот/CRM/Yclients)
        qs3_admin_call_time     — int (часов/нед на «когда готово»)
        qs4_repeat_clients      — str (работает с повторными: да/нет)
        qs5_booking_system      — str (CRM-система)
    """
    score = 0
    pains: list[tuple[int, str | None, str]] = []
    urgency = "low"

    requests = _parse_number(answers.get("qs1_requests_per_day"))
    booking = str(answers.get("qs2_booking") or "").lower()
    call_hours = _parse_number(answers.get("qs3_admin_call_time"))
    repeat = str(answers.get("qs4_repeat_clients") or "").lower()
    system = str(answers.get("qs5_booking_system") or "").lower()

    # qs2 — где ведётся запись
    if "блокнот" in booking or "тетрад" in booking or booking in {"", "никак", "нет"}:
        score += 3
        pains.append((3, PKG_SERVICE, "Запись ведётся в блокноте/никак"))
        urgency = "high"
    elif "инст" in booking or "директ" in booking or "what" in booking or "телеграм" in booking:
        score += 2
        pains.append((2, PKG_SERVICE, "Запись в мессенджерах/Инсте — теряется"))
    elif "yclients" in booking or "crm" in booking:
        score += 1

    # qs3 — время админа на звонки
    if call_hours >= 10:
        score += 2
        pains.append((2, PKG_SERVICE, f"Админ тратит ≈{call_hours}ч/нед на звонки «когда готово»"))
    elif call_hours >= 4:
        score += 1
        pains.append((1, PKG_SERVICE, f"Админ тратит ≈{call_hours}ч/нед на статус-звонки"))

    # qs4 — повторные клиенты + qs2 без CRM = упущенный LTV
    works_with_repeat = "да" in repeat or "работа" in repeat
    no_system = "нет" in system or "никак" in system or system in {"", "—"}
    if works_with_repeat and no_system:
        score += 3
        pains.append((3, PKG_SERVICE, "Работают с повторными клиентами без напоминаний"))
        if urgency == "low":
            urgency = "medium"
    elif works_with_repeat:
        score += 1

    # qs1 — поток клиентов
    if requests >= 30:
        score += 2
    elif requests >= 10:
        score += 1

    return _build_result(
        score=score,
        recommended_package=PKG_SERVICE,
        urgency=urgency,
        weighted_pains=pains,
        raw_answers=answers,
        reasoning_extra=[
            f"requests/day={requests}",
            f"call_hours/wk={call_hours}",
        ],
    )


# ─── _calculate_score_seller ──────────────────────────────────────────────

def _calculate_score_seller(answers: dict[str, Any]) -> dict[str, Any]:
    """Ветка seller (47.91, маркетплейсы) — пакет Авто-Селлер.

    Ожидаемые ключи (см. NICHE_QUESTIONS['seller']):
        qsl1_marketplaces       — str (Wildberries / Ozon / несколько)
        qsl2_card_count         — int (кол-во активных SKU)
        qsl3_price_check        — str (никак / вручную / через сервис)
        qsl4_lost_positions     — str (ежедневно / иногда / не отслеживаю)
        qsl5_revenue_mp         — int (выручка с маркетплейсов, руб/мес)
    """
    score = 0
    pains: list[tuple[int, str | None, str]] = []
    urgency = "low"

    marketplaces = str(answers.get("qsl1_marketplaces") or "").lower()
    card_count = _parse_number(answers.get("qsl2_card_count"))
    price_check = str(answers.get("qsl3_price_check") or "").lower()
    lost_positions = str(answers.get("qsl4_lost_positions") or "").lower()
    revenue_mp = _parse_number(answers.get("qsl5_revenue_mp"))

    # qsl3 — мониторинг цен конкурентов
    if "никак" in price_check or price_check in {"", "нет"}:
        score += 3
        pains.append((3, PKG_SELLER, "Нет мониторинга цен конкурентов — теряем позиции"))
        urgency = "medium"
    elif "вручную" in price_check:
        score += 2
        pains.append((2, PKG_SELLER, "Мониторинг цен ведётся вручную — нет масштаба"))

    # qsl4 — потеря позиций
    if "ежедневно" in lost_positions:
        score += 3
        pains.append((3, PKG_SELLER, "Позиции проседают ежедневно — нужна авторотация"))
        urgency = "high"
    elif "иногда" in lost_positions:
        score += 1
        pains.append((1, PKG_SELLER, "Иногда замечают просадку позиций"))

    # qsl2 — масштаб каталога
    if card_count >= 100:
        score += 2
        pains.append((2, PKG_SELLER, f"Каталог >{card_count} SKU — ручная работа не масштабируется"))

    # qsl5 — выручка (есть кому платить)
    if revenue_mp >= 1_000_000:
        score += 2

    # qsl1 — несколько маркетплейсов одновременно
    if "несколько" in marketplaces:
        score += 1
        pains.append((1, PKG_SELLER, "Продают на нескольких площадках — синхронизация остатков вручную"))

    return _build_result(
        score=score,
        recommended_package=PKG_SELLER,
        urgency=urgency,
        weighted_pains=pains,
        raw_answers=answers,
        reasoning_extra=[
            f"card_count={card_count}",
            f"revenue_mp={revenue_mp}",
        ],
    )


# ─── _calculate_score_assistant ───────────────────────────────────────────

def _calculate_score_assistant(answers: dict[str, Any]) -> dict[str, Any]:
    """Ветка assistant (горизонтальный fallback) — пакет Авто-Помощник.

    Числовой score только по корзинам qa1 (часы рутины), qa4 (команда),
    qa5 (инструменты). qa2 — свободный текст, в score НЕ участвует
    (идёт в raw_answers).

    Ожидаемые ключи (см. NICHE_QUESTIONS['assistant']):
        qa1_routine_hours  — корзина (до 1 часа / 1–3 часа / 4–5 часов / 5+ часов)
        qa2_main_routine   — str, свободный текст (НЕ скорим)
        qa3_channels       — str/list (мессенджеры / почта / звонки / Telegram)
        qa4_team_size      — int
        qa5_tools          — str (Excel / CRM / блокнот / ничего)

    ВНИМАНИЕ: маркеры корзин qa1 ('5+', '4', '1') завязаны на точный текст
    вариантов в NICHE_QUESTIONS['assistant']. Если переименовать корзины в
    Tilda (напр. «10–15 часов») — обновить и условия ниже, иначе строка
    попадёт не в ту ветку скоринга. Менять текст и логику синхронно.
    """
    score = 0
    pains: list[tuple[int, str | None, str]] = []
    urgency = "low"

    hours_raw = str(answers.get("qa1_routine_hours") or "").lower()
    team_size = _parse_number(answers.get("qa4_team_size"))
    tools = str(answers.get("qa5_tools") or "").lower()

    # qa1 — часы рутины в день (корзины). Проверяем точные маркеры корзин,
    # а не просто наличие цифры: «4–5 часов» тоже содержит «5», поэтому
    # сначала отсекаем «5+», затем «4».
    if "5+" in hours_raw or "5 +" in hours_raw:
        score += 4
        pains.append((4, PKG_ASSISTANT, "5+ часов в день уходит на рутину — собственник тонет в мелочах"))
        urgency = "high"
    elif "4" in hours_raw:
        score += 3
        pains.append((3, PKG_ASSISTANT, "4–5 часов в день на рутину вместо стратегии"))
        urgency = "high"
    elif "1" in hours_raw and "до 1" not in hours_raw:
        score += 2
        pains.append((2, PKG_ASSISTANT, "1–3 часа в день на типовые задачи"))
        urgency = "medium"
    # «до 1 часа» — клиент не созрел, баллов не добавляем.

    # qa4 — есть команда → рутину можно делегировать боту вместо найма.
    if team_size >= 3:
        score += 2
        pains.append((2, PKG_ASSISTANT, "Команда есть, но рутину тащит собственник"))
    elif team_size >= 1:
        score += 1

    # qa5 — нет инструментов (блокнот/ничего) → всё в голове, сильная боль.
    if "блокнот" in tools or "ничего" in tools or tools in {"", "—"}:
        score += 1
        pains.append((1, PKG_ASSISTANT, "Учёт «в блокноте / в голове» — ничего не автоматизировано"))

    return _build_result(
        score=score,
        recommended_package=PKG_ASSISTANT,
        urgency=urgency,
        weighted_pains=pains,
        raw_answers=answers,
        reasoning_extra=[
            f"hours_raw={hours_raw!r}",
            f"team_size={team_size}",
        ],
    )


# ─── Публичный dispatcher ─────────────────────────────────────────────────

def calculate_score(
    answers: dict[str, Any], niche_type: str | None = None,
) -> dict[str, Any]:
    """Dispatcher: выбирает ветку скоринга по `niche_type`.

    `niche_type` приходит из поля Tilda-формы `type` (см. `_extract_audit_submission`
    в backend/api/webhooks.py). Если не задан или невалидный — fallback на
    wholesale, чтобы старые анкеты (без type-поля) продолжали работать.

    Это публичная функция; раньше она была одной большой реализацией под
    Авто-Сейлз. С v2 переименована в `_calculate_score_wholesale`,
    остальные 3 ветки — рядом.
    """
    if niche_type == NICHE_MANUFACTURING:
        return _calculate_score_manufacturing(answers)
    if niche_type == NICHE_LEGAL:
        return _calculate_score_legal(answers)
    if niche_type == NICHE_SERVICES:
        return _calculate_score_services(answers)
    if niche_type == NICHE_SELLER:
        return _calculate_score_seller(answers)
    if niche_type == NICHE_ASSISTANT:
        return _calculate_score_assistant(answers)
    # wholesale (или unknown / None) — старая логика. Это поведение
    # сознательное: если Tilda почему-то не прислала `type`, лучше
    # отработать по старым ключам, чем вернуть score=0.
    return _calculate_score_wholesale(answers)


# ════════════════════════════════════════════════════════════════════════
# Авто-письма
# ════════════════════════════════════════════════════════════════════════


def _format_full_greeting(lead: Lead) -> str:
    """«Имя Отчество, добрый день.» при наличии ФИО, иначе «Здравствуйте.».

    Та же логика, что в Pain-Mapper v9 (см. prompts.format_greeting),
    чтобы голос Briefed/UnderQualified-писем совпадал с pitch.
    """
    parts = (lead.fio_director or "").strip().split()
    if len(parts) >= 3:
        return f"{parts[1]} {parts[2]}, добрый день."
    if len(parts) == 2:
        return f"{parts[1]}, добрый день."
    return "Здравствуйте."


def _build_email_for_briefed(lead: Lead, briefing: dict[str, Any]) -> tuple[str, str]:
    """Тёплое письмо клиенту, прошедшему квалификацию.

    Стиль v9 (2026-05-19): коллега-предприниматель, без штампов
    «На связи …, основатель» и «с заботой о вашем бизнесе». Подпись —
    sender_name + sender_company. Без названия внутреннего пакета
    («Авто-Юрист» и пр.) — описанием боли, не ярлыком.
    """
    greeting = _format_full_greeting(lead)
    top_pain = briefing["key_pains"][0] if briefing.get("key_pains") else None
    pain_line = f"Основная точка, где видна экономия: {top_pain}.\n\n" if top_pain else ""

    body = (
        f"{greeting}\n\n"
        f"Спасибо за ответы — я их посмотрел. По цифрам видно, что точка "
        f"для быстрого внедрения у вас есть.\n\n"
        f"{pain_line}"
        f"В течение 1 рабочего дня пришлю первичный расчёт ROI и план MVP: "
        f"что автоматизируем в первую очередь, в какие сроки и что нужно "
        f"с вашей стороны.\n\n"
        f"Пока готовлю — короткий чек-лист, чтобы наш созвон/переписка "
        f"прошли по делу:\n"
        f"1. Соберите 3-5 типовых заявок (или документов) за последний месяц — "
        f"посмотрим, где теряется время.\n"
        f"2. Найдите доступ к CRM/Excel с цифрами — нужны факты, не догадки.\n"
        f"3. Подумайте, кто из команды будет «амбассадором» внедрения — без "
        f"внутреннего человека любая автоматизация буксует.\n\n"
        f"Если будут вопросы — я на связи здесь, в почте.\n\n"
        f"С уважением,\n"
        f"{settings.sender_name}\n"
        f"{settings.sender_company}"
    )
    subject = "Принял ваши ответы — готовлю расчёт"
    return subject, body


def _build_email_for_under_qualified(lead: Lead, briefing: dict[str, Any]) -> tuple[str, str]:
    """Вежливое письмо клиенту, не прошедшему квалификацию.

    v9-стиль. Сохраняем репутацию: даём полезный чек-лист, не закрываем
    дверь. Никаких имён пакетов в теле — описанием.
    """
    greeting = _format_full_greeting(lead)

    body = (
        f"{greeting}\n\n"
        f"Спасибо за ответы. По вашим цифрам не вижу точки, где AI-агенты "
        f"дали бы быструю окупаемость в ближайшие 1-2 месяца — а строить "
        f"проект без понятной отдачи я не возьмусь.\n\n"
        f"Чтобы это время не пропало впустую, оставлю короткий чек-лист "
        f"самопроверки на ближайшие 6 месяцев — он поможет поймать момент, "
        f"когда автоматизация станет выгодной:\n\n"
        f"1. Замерьте, сколько ваши менеджеры тратят на ручной ввод в CRM каждый "
        f"день. Если суммарно >2 часов — это уже окупаемая автоматизация.\n"
        f"2. Посчитайте, сколько договоров/КП/актов готовится вручную в месяц. "
        f"От 30 документов в месяц — пора возвращаться.\n"
        f"3. Поговорите с менеджерами, сколько заявок «теряется» в WhatsApp/"
        f"звонках. Если >10% — это деньги, которые лежат на столе.\n\n"
        f"Когда любая из этих метрик уйдёт «в красную зону» — возвращайтесь, "
        f"посчитаем ROI повторно. Я сохраню ваш контакт и сам напишу через "
        f"6 месяцев, если не дадите знать раньше.\n\n"
        f"С уважением,\n"
        f"{settings.sender_name}\n"
        f"{settings.sender_company}"
    )
    subject = "Спасибо за диагностику — чек-лист самопроверки"
    return subject, body


async def _send_briefer_email(lead: Lead, briefing: dict[str, Any], stage: LeadStage) -> dict[str, Any]:
    """Отправить авто-письмо клиенту. Возвращает dict для логирования
    в enrichment.briefer_email (не в outreach_log — это transactional, не
    исходящая рассылка под квоту).
    """
    if not lead.email:
        return {"status": "skipped", "reason": "no_email"}
    if not settings.has_email_channel:
        return {"status": "skipped", "reason": "email_channel_not_configured"}

    if stage == LeadStage.BRIEFED:
        subject, body = _build_email_for_briefed(lead, briefing)
    else:
        subject, body = _build_email_for_under_qualified(lead, briefing)

    channel = get_email_channel()
    recipient = ChannelRecipient(
        inn=lead.inn,
        name=lead.name,
        email=lead.email,
        fio_director=lead.fio_director,
    )
    result = await channel.send(recipient, subject, body)
    return {
        "status": result.status.value,
        "provider_message_id": result.provider_message_id,
        "error": result.error,
        "subject": subject,
        "stage_after_audit": stage.value,
        "sent_at": datetime.now(timezone.utc).isoformat(),
    }


# ════════════════════════════════════════════════════════════════════════
# Основной процессор
# ════════════════════════════════════════════════════════════════════════


def process_audit(
    db: Session,
    inn: str,
    raw_answers: dict[str, Any],
    submitted_at: str | None = None,
    niche_type: str | None = None,
    utm_source: str | None = None,
) -> dict[str, Any]:
    """Обработать одну submission аудита.

    `niche_type` (v2, 2026-05-19) — manufacturing/legal/wholesale/services.
    Приходит из поля Tilda-формы `type`; webhook прокидывает в эту функцию.
    Если None — fallback на wholesale (старая логика, для backwards-compat).

    Поток:
      1. Найти лид по ИНН (если нет — вернуть lead_not_found).
      2. Идемпотентность: дедуп по (inn, submitted_at).
      3. calculate_score(raw_answers, niche_type) → briefing.
      4. Определить новую стадию (BRIEFED/UNDER_QUALIFIED). Терминальные стадии
         не трогаем.
      5. Записать audit_submissions[] и briefer_verdict в enrichment.
      6. Отправить авто-письмо (асинхронно, через event loop текущей сессии).
      7. Вернуть итог webhook'у.

    Возврат:
        {"status": "accepted" | "duplicate" | "lead_not_found",
         "inn": str | None,
         "new_stage": str | None,
         "briefing": dict | None}
    """
    lead = db.get(Lead, inn)
    if lead is None:
        logger.warning("Briefer: лид {} не найден в БД, audit проигнорирован", inn)
        return {"status": "lead_not_found", "inn": inn, "new_stage": None, "briefing": None}

    submitted_at = submitted_at or datetime.now(timezone.utc).isoformat()

    # Дедуп по (inn, submitted_at): Tilda может ретраить при сетевом сбое.
    existing = list((lead.enrichment or {}).get("audit_submissions") or [])
    if any(s.get("submitted_at") == submitted_at for s in existing):
        logger.info("Briefer: дубль audit-submission для {} ({})", inn, submitted_at)
        return {
            "status": "duplicate",
            "inn": inn,
            "new_stage": lead.stage.value,
            "briefing": (lead.enrichment or {}).get("briefer_verdict"),
        }

    briefing = calculate_score(raw_answers, niche_type=niche_type)

    # Решение по стадии
    new_stage: LeadStage | None = None
    if lead.stage not in TERMINAL_STAGES:
        if briefing["score"] >= settings.briefer_score_threshold:
            new_stage = LeadStage.BRIEFED
        else:
            new_stage = LeadStage.UNDER_QUALIFIED

    submission = {
        "submitted_at": submitted_at,
        "raw_answers": briefing["raw_answers"],
        "score": briefing["score"],
        "recommended_package": briefing["recommended_package"],
        "urgency": briefing["urgency"],
        "key_pains": briefing["key_pains"],
        "briefing_summary": briefing["briefing_summary"],
        "version": briefing["version"],
        "utm_source": utm_source,
    }
    new_log = existing + [submission]

    # Отправляем письмо (если возможно). Запускаем event loop — webhook у нас
    # async, но process_audit может вызываться и из sync-кода (тесты, CLI).
    email_log: dict[str, Any] = {"status": "skipped", "reason": "stage_unchanged"}
    if new_stage is not None:
        try:
            email_log = asyncio.run(_send_briefer_email(lead, briefing, new_stage))
        except RuntimeError:
            # Уже в event loop — webhook async. Не блокируем, делаем sync stub.
            # В webhook'е сами вызовем await отдельно через process_audit_async.
            email_log = {"status": "deferred", "reason": "called_from_async_context"}

    payload_jsonb = json.dumps(
        {
            "audit_submissions": new_log,
            "briefer_verdict": {
                "score": briefing["score"],
                "recommended_package": briefing["recommended_package"],
                "urgency": briefing["urgency"],
                "key_pains": briefing["key_pains"],
                "briefing_summary": briefing["briefing_summary"],
                "reasoning": briefing["reasoning"],
                "version": briefing["version"],
                "computed_at": datetime.now(timezone.utc).isoformat(),
            },
            "briefer_email_log": (lead.enrichment or {}).get("briefer_email_log", [])
            + [email_log],
        },
        ensure_ascii=False,
    )
    values: dict[str, Any] = {"enrichment": Lead.enrichment.op("||")(payload_jsonb)}
    if new_stage is not None:
        values["stage"] = new_stage

    db.execute(update(Lead).where(Lead.inn == inn).values(**values))
    db.commit()

    final_stage = (new_stage.value if new_stage else lead.stage.value)
    logger.info(
        "Briefer: лид {} → stage={} score={}/10 pkg={} email={}",
        inn, final_stage, briefing["score"], briefing["recommended_package"], email_log.get("status"),
    )
    return {
        "status": "accepted",
        "inn": inn,
        "new_stage": final_stage,
        "briefing": briefing,
    }


async def process_audit_async(
    db: Session,
    inn: str,
    raw_answers: dict[str, Any],
    submitted_at: str | None = None,
    niche_type: str | None = None,
    utm_source: str | None = None,
) -> dict[str, Any]:
    """Async-обёртка для вызова из webhook'а.

    `niche_type` (v2, 2026-05-19) — manufacturing/legal/wholesale/services;
    webhook извлекает из поля Tilda-формы `type` и передаёт сюда.

    Делает то же, что process_audit, но письмо шлёт через `await` без
    asyncio.run — корректно для FastAPI-контекста.
    """
    lead = db.get(Lead, inn)
    if lead is None:
        logger.warning("Briefer: лид {} не найден в БД, audit проигнорирован", inn)
        return {"status": "lead_not_found", "inn": inn, "new_stage": None, "briefing": None}

    submitted_at = submitted_at or datetime.now(timezone.utc).isoformat()

    existing = list((lead.enrichment or {}).get("audit_submissions") or [])
    if any(s.get("submitted_at") == submitted_at for s in existing):
        logger.info("Briefer: дубль audit-submission для {} ({})", inn, submitted_at)
        return {
            "status": "duplicate",
            "inn": inn,
            "new_stage": lead.stage.value,
            "briefing": (lead.enrichment or {}).get("briefer_verdict"),
        }

    briefing = calculate_score(raw_answers, niche_type=niche_type)

    new_stage: LeadStage | None = None
    if lead.stage not in TERMINAL_STAGES:
        if briefing["score"] >= settings.briefer_score_threshold:
            new_stage = LeadStage.BRIEFED
        else:
            new_stage = LeadStage.UNDER_QUALIFIED

    submission = {
        "submitted_at": submitted_at,
        "raw_answers": briefing["raw_answers"],
        "score": briefing["score"],
        "recommended_package": briefing["recommended_package"],
        "urgency": briefing["urgency"],
        "key_pains": briefing["key_pains"],
        "briefing_summary": briefing["briefing_summary"],
        "version": briefing["version"],
        "utm_source": utm_source,
    }
    new_log = existing + [submission]

    email_log: dict[str, Any] = {"status": "skipped", "reason": "stage_unchanged"}
    if new_stage is not None:
        email_log = await _send_briefer_email(lead, briefing, new_stage)

    payload_jsonb = json.dumps(
        {
            "audit_submissions": new_log,
            "briefer_verdict": {
                "score": briefing["score"],
                "recommended_package": briefing["recommended_package"],
                "urgency": briefing["urgency"],
                "key_pains": briefing["key_pains"],
                "briefing_summary": briefing["briefing_summary"],
                "reasoning": briefing["reasoning"],
                "version": briefing["version"],
                "computed_at": datetime.now(timezone.utc).isoformat(),
            },
            "briefer_email_log": (lead.enrichment or {}).get("briefer_email_log", [])
            + [email_log],
        },
        ensure_ascii=False,
    )
    values: dict[str, Any] = {"enrichment": Lead.enrichment.op("||")(payload_jsonb)}
    if new_stage is not None:
        values["stage"] = new_stage

    db.execute(update(Lead).where(Lead.inn == inn).values(**values))
    db.commit()

    final_stage = (new_stage.value if new_stage else lead.stage.value)
    logger.info(
        "Briefer: лид {} → stage={} score={}/10 pkg={} email={}",
        inn, final_stage, briefing["score"], briefing["recommended_package"], email_log.get("status"),
    )
    return {
        "status": "accepted",
        "inn": inn,
        "new_stage": final_stage,
        "briefing": briefing,
    }
