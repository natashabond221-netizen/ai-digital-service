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
BRIEFER_VERSION = "v1"

# Пакеты — должны совпадать с pain_mapper.runner.VALID_PACKAGES.
PKG_SALES = "Авто-Сейлз"
PKG_LEGAL = "Авто-Юрист"
PKG_SERVICE = "Авто-Сервис"
PKG_WAREHOUSE = "Авто-Пилорама"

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


def calculate_score(answers: dict[str, Any]) -> dict[str, Any]:
    """Детерминированный скоринг боли по ответам Tilda-аудита.

    Изолированная функция: в Sprint 6+ заменяется на LLM-вызов без правок
    в runner.py. Контракт фиксирован — см. docstring модуля.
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


# ════════════════════════════════════════════════════════════════════════
# Авто-письма
# ════════════════════════════════════════════════════════════════════════


def _build_email_for_briefed(lead: Lead, briefing: dict[str, Any]) -> tuple[str, str]:
    """Тёплое письмо клиенту, прошедшему квалификацию.

    Используется sender_name из настроек — не выдумываем.
    """
    name = (lead.fio_director or "").split()[1] if (lead.fio_director and len(lead.fio_director.split()) >= 3) else None
    greeting = f"Здравствуйте, {name}!" if name else "Здравствуйте!"

    pkg = briefing.get("recommended_package")
    pkg_line = (
        f"По вашим ответам это пакет «{pkg}» — он закрывает основную боль:\n— {briefing['key_pains'][0]}.\n\n"
        if pkg and briefing.get("key_pains")
        else ""
    )

    body = (
        f"{greeting}\n\n"
        f"Спасибо, что прошли экспресс-диагностику. Беру в работу.\n\n"
        f"{pkg_line}"
        f"В течение 1 рабочего дня я пришлю первичный расчёт ROI и план MVP — "
        f"что именно автоматизируем, в какие сроки, на каких этапах нужны ваши "
        f"данные.\n\n"
        f"Чек-лист подготовки к встрече (5 минут):\n"
        f"1. Соберите 3-5 типовых заявок за последний месяц — посмотрим, где теряется время.\n"
        f"2. Найдите доступ к CRM (или Excel/таблице с заявками) — нужны цифры, не догадки.\n"
        f"3. Подумайте, кто из менеджеров будет «амбассадором» внедрения — без него любая автоматизация буксует.\n\n"
        f"На связи {settings.sender_name}, {settings.sender_role}.\n"
        f"{settings.pitch_signature}"
    )
    subject = "Принял ваши ответы — готовлю расчёт"
    return subject, body


def _build_email_for_under_qualified(lead: Lead, briefing: dict[str, Any]) -> tuple[str, str]:
    """Вежливое письмо клиенту, не прошедшему квалификацию.

    Сохраняем репутацию: даём полезный чек-лист, не закрываем дверь.
    """
    name = (lead.fio_director or "").split()[1] if (lead.fio_director and len(lead.fio_director.split()) >= 3) else None
    greeting = f"Здравствуйте, {name}!" if name else "Здравствуйте!"

    body = (
        f"{greeting}\n\n"
        f"Спасибо за ответы. По диагностике видно, что у вас сейчас нет явной "
        f"точки, где AI-агенты дадут быструю окупаемость — мы не сможем "
        f"гарантировать вам результат за 1-2 месяца, как обычно делаем.\n\n"
        f"Чтобы это время не пропало впустую, вот короткий чек-лист "
        f"самопроверки на ближайшие 6 месяцев — он поможет понять, когда "
        f"автоматизация станет выгодной:\n\n"
        f"1. Замерьте, сколько менеджеры тратят на ручной ввод в CRM каждый день. "
        f"Если суммарно >2 часов — это уже окупаемая автоматизация.\n"
        f"2. Посчитайте, сколько договоров/КП/актов готовится вручную в месяц. "
        f"От 30 документов — пора смотреть в сторону «Авто-Юриста».\n"
        f"3. Поговорите с менеджерами, сколько заявок «теряется» в WhatsApp/звонках. "
        f"Если >10% — это деньги, которые лежат на столе.\n\n"
        f"Когда любая из этих метрик уйдёт «в красную зону» — возвращайтесь, "
        f"посчитаем ROI повторно. Я сохраню ваш контакт и сам напишу через "
        f"6 месяцев, если не дадите знать раньше.\n\n"
        f"На связи {settings.sender_name}, {settings.sender_role}.\n"
        f"{settings.pitch_signature}"
    )
    subject = "Спасибо за диагностику — чек-лист подготовки"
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
) -> dict[str, Any]:
    """Обработать одну submission аудита.

    Поток:
      1. Найти лид по ИНН (если нет — вернуть lead_not_found).
      2. Идемпотентность: дедуп по (inn, submitted_at).
      3. calculate_score(raw_answers) → briefing.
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

    briefing = calculate_score(raw_answers)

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
) -> dict[str, Any]:
    """Async-обёртка для вызова из webhook'а.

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

    briefing = calculate_score(raw_answers)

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
