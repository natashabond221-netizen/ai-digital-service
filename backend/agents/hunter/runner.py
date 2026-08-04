"""
Hunter runner — оркестратор первого шага воронки.

Поток:
    DaData.suggest_party (по ОКВЭД+регион)
      → DaData.find_party_by_inn (для finance/employees)
        → ICP-фильтр (Python, без LLM)
          → если passed: features из DaData-данных + scorer
            → upsert в таблицу leads со stage=DISCOVERED
          → если rejected: запись со stage=REJECTED_BY_ICP
            (для аналитики «почему отсеяли»)

В Спринте 1 features заполняются только тем, что есть в DaData
(okved, revenue, employees, телефон, e-mail). Остальное (JivoSite,
TenChat, hh.ru-вакансии и т.п.) добавит Researcher в Спринте 2.

Сам по себе скор в Спринте 1 не используется для отсева —
только для мониторинга. Threshold ≥50 включится в Pain-Mapper
после обогащения.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from loguru import logger
from sqlalchemy import func, text

from backend.agents.hunter import apify_budget, contact_finder
from backend.agents.hunter.contact_finder import ContactSearchResult
from backend.agents.hunter.email_classifier import EmailClass, classify_all, website_from_email
from backend.agents.hunter.icp_filter import FilterDecision, IcpThresholds, passes_icp
from backend.agents.hunter.niche_presets import niche_key_for_okved
from backend.agents.hunter.scorer import compute_score
from backend.agents.hunter.scoring_config import WEIGHTS_VERSION
from backend.agents.site_reality import CONFIDENCE_THRESHOLD, check_site_reality
from backend.agents.site_reality.models import SiteRealityResult
from backend.core.settings import settings
from backend.db.models import Lead, LeadStage
from backend.db import session as _session_module
from backend.sources import apify_places, http_probe
from backend.sources.apify_places import ApifyPlacesResult, BatchItem
from backend.sources.dadata import DaDataClient, get_dadata_client


def final_stage_decision(
    contact_result: ContactSearchResult,
    reality_result: SiteRealityResult | None,
) -> LeadStage:
    """Sprint 15: vybor finalnoy stadii lida posle contact_finder + Site Reality.

    Pravila v poryadke proverki (sm. spec §2.4):
      1. Net email -> DROPPED
      2. info@-uroven' -> LOW_CONTACT_QUALITY
      3. Reality propushcheno (kill-switch / no_website / low_contact_quality) -> DISCOVERED
      4. Reality fail-soft (skip_reason != None) -> DISCOVERED
      5. Mismatch + confidence >= porog -> REALITY_CHECK_FAILED
      6. Mismatch + confidence < porog -> DISCOVERED (ruchnaya proverka)
      7. Match (vklyuchaya filial'y) -> DISCOVERED

    Chistaya funktsiya: bez sobytiy, bez BD, bez seti. Polnost'yu testiruema.
    """
    if contact_result.chosen_email is None:
        return LeadStage.DROPPED
    if contact_result.is_low_quality:
        return LeadStage.LOW_CONTACT_QUALITY
    if reality_result is None:
        return LeadStage.DISCOVERED
    if reality_result.skip_reason is not None:
        return LeadStage.DISCOVERED
    if reality_result.is_matched is False and reality_result.confidence >= CONFIDENCE_THRESHOLD:
        return LeadStage.REALITY_CHECK_FAILED
    return LeadStage.DISCOVERED


def _select_insert_dialect(session):
    """Return the right insert() factory for the current dialect.

    Hunter._upsert_lead runs against PostgreSQL in prod and SQLite in tests.
    Both dialects expose `.on_conflict_do_update(index_elements=, set_=)` with
    identical semantics — only the import path differs.
    """
    dialect_name = session.bind.dialect.name
    if dialect_name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert
        return sqlite_insert
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    return pg_insert


# Доменные суффиксы публичных почтовых сервисов — для признака corp_email
PUBLIC_EMAIL_DOMAINS = (
    "@mail.ru", "@yandex.ru", "@ya.ru", "@gmail.com",
    "@list.ru", "@bk.ru", "@inbox.ru", "@rambler.ru",
)


@dataclass
class HunterStats:
    fetched: int = 0
    rejected_by_icp: int = 0
    accepted: int = 0
    enriched: int = 0
    errors: int = 0
    already_contacted_skipped: int = 0
    rejection_reasons: dict[str, int] = field(default_factory=dict)
    no_email_skipped: int = 0
    low_contact_quality: int = 0
    no_email_reasons: dict[str, int] = field(default_factory=dict)
    email_sources: dict[str, int] = field(default_factory=dict)
    contact_search_total_ms: int = 0
    perplexity_calls: int = 0
    # Sprint 15 — Reality Check telemetry
    site_reality_called: int = 0       # был ли вызов Perplexity (успешный или нет)
    site_reality_succeeded: int = 0    # валидный JSON, is_matched определён
    site_reality_skipped: int = 0      # пропущено: kill-switch / нет website / нет ниши
    site_reality_failed: int = 0       # perplexity_error / invalid_json / empty_summary
    reality_check_failed_count: int = 0  # лидов попали в стадию REALITY_CHECK_FAILED
    branch_detected_count: int = 0       # network_type == "branch"
    low_confidence_count: int = 0        # is_matched=False & confidence < threshold
    # Apify (спека 2026-08-04 §7.1)
    apify_batches: int = 0               # запусков актора
    apify_lookups: int = 0               # лидов отправлено в батчи
    apify_matched: int = 0
    apify_rejected_match: int = 0        # нашли, но не наш (порог/сеть)
    apify_not_found: int = 0
    apify_errors: int = 0
    apify_charged_usd: float = 0.0
    apify_skipped_budget: int = 0
    apify_skipped_ttl: int = 0
    phone_only: int = 0                  # лидов ушло в стадию PHONE_ONLY

    def add_rejection(self, reason: str) -> None:
        self.rejection_reasons[reason] = self.rejection_reasons.get(reason, 0) + 1

    def add_no_email_reason(self, reason: str) -> None:
        self.no_email_reasons[reason] = self.no_email_reasons.get(reason, 0) + 1

    def add_email_source(self, source: str) -> None:
        self.email_sources[source] = self.email_sources.get(source, 0) + 1


# ---------------------------------------------------------------- helpers

def _extract_lead_from_dadata(suggestion: dict[str, Any]) -> dict[str, Any] | None:
    """Преобразует suggestion из DaData в плоский dict для ICP-фильтра.

    Возвращает None, если у компании нет ИНН (странная запись, отсев).
    """
    data = suggestion.get("data") or {}
    inn = data.get("inn")
    if not inn:
        return None

    name_obj = data.get("name") or {}
    state = data.get("state") or {}
    address_obj = data.get("address") or {}
    address_data = address_obj.get("data") or {}
    region_name = address_data.get("region_with_type") or address_data.get("region")
    city = (
        address_data.get("city_with_type")
        or address_data.get("city")
        or address_data.get("settlement_with_type")
        or address_data.get("settlement")
    )
    region_kladr = address_data.get("region_kladr_id")
    opf = data.get("opf") or {}

    reg_ts = state.get("registration_date")
    reg_iso: str | None = None
    if reg_ts:
        # DaData возвращает миллисекунды.
        try:
            reg_iso = datetime.utcfromtimestamp(reg_ts / 1000).date().isoformat()
        except (TypeError, OSError):
            reg_iso = None

    return {
        "inn": inn,
        "ogrn": data.get("ogrn"),
        "kpp": data.get("kpp"),
        "name": name_obj.get("short_with_opf") or suggestion.get("value") or "",
        "name_full": name_obj.get("full_with_opf"),
        "okved": data.get("okved"),
        "okveds_extra": [o.get("code") for o in (data.get("okveds") or []) if o.get("code")],
        "branch_type": data.get("branch_type"),
        "opf_short": opf.get("short"),
        "state_status": state.get("status"),
        "registration_date_iso": reg_iso,
        "address": (address_obj.get("value") or address_obj.get("unrestricted_value")),
        "region_kladr": region_kladr,
        "region_name": region_name,
        "city": city,
        "phones_raw": data.get("phones") or [],
        "emails_raw": data.get("emails") or [],
        "revenue_rub": _safe_int((data.get("finance") or {}).get("income")),
        "employees": _safe_int(data.get("employee_count")),
        "fio_director": _extract_director_fio(data),
    }


def _safe_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# Маркеры, что в management.name лежит название юрлица, а не ФИО физлица.
# Бывает у компаний, чей руководитель — управляющая организация: DaData
# кладёт её название в management.name, post при этом часто null.
# Сравнение в upper-case по substring.
CORPORATE_FIO_MARKERS = (
    "ОБЩЕСТВО С ОГРАНИЧЕННОЙ",
    "ООО",
    " АО",
    "АО ",
    "ЗАО",
    "ОАО",
    "ПАО",
    "НКО",
    "АКЦИОНЕРНОЕ ОБЩЕСТВО",
    "УПРАВЛЯЮЩАЯ КОМПАНИЯ",
    "УПРАВЛЯЮЩАЯ ОРГАНИЗАЦИЯ",
    "ИНДИВИДУАЛЬНЫЙ ПРЕДПРИНИМАТЕЛЬ",
    "ТОВАРИЩЕСТВО",
    "КООПЕРАТИВ",
)
CORPORATE_POST_MARKERS = (
    "УПРАВЛЯЮЩАЯ ОРГАНИЗАЦИЯ",
    "УПРАВЛЯЮЩАЯ КОМПАНИЯ",
    "УПРАВЛЯЮЩИЙ ИП",
)


def _looks_like_company_name(raw: str, post: str | None = None) -> bool:
    """True, если строка похожа на название юрлица, а не ФИО."""
    upper = raw.upper()
    if any(m in upper for m in CORPORATE_FIO_MARKERS):
        return True
    if post:
        post_upper = post.upper()
        if any(m in post_upper for m in CORPORATE_POST_MARKERS):
            return True
    # Кавычки в имени — почти всегда юрлицо ("Мегастрой", «Эксперт»).
    if any(ch in raw for ch in ('"', "«", "»")):
        return True
    return False


def _extract_director_fio(data: dict[str, Any]) -> str | None:
    """ФИО руководителя в Title Case.

    Юрлица: data.management.name = "ИВАНОВ ИВАН ИВАНОВИЧ".
    ИП: data.management отсутствует, ФИО собирается из data.fio
    {surname, name, patronymic}.

    Особый случай: если руководитель — управляющая организация, DaData
    кладёт её название в management.name. Возвращаем None — для приветствия
    в pitch такая «фамилия» не годится (приветствие просто не сформируется).

    Возвращает строку «Фамилия Имя [Отчество]» в Title Case или None.
    Парсинг приветствия (Имя Отчество) — на стороне Pain-Mapper.
    """
    mgmt = data.get("management") or {}
    raw = (mgmt.get("name") or "").strip()
    if raw and _looks_like_company_name(raw, mgmt.get("post")):
        # Управляющая организация — это не ФИО, для приветствия не годится.
        raw = ""
    if not raw:
        fio = data.get("fio") or {}
        parts = [
            (fio.get("surname") or "").strip(),
            (fio.get("name") or "").strip(),
            (fio.get("patronymic") or "").strip(),
        ]
        raw = " ".join(p for p in parts if p)
    if not raw:
        return None
    # .title() корректно работает с кириллицей: "ИВАНОВ ИВАН" → "Иванов Иван".
    return raw.title()


def _is_corporate_email(email: str | None) -> bool:
    if not email:
        return False
    low = email.lower()
    return not any(low.endswith(d) for d in PUBLIC_EMAIL_DOMAINS)


def _check_already_contacted(inn: str) -> bool:
    """True, если по этому ИНН уже идёт работа.

    «Уже идёт работа» = stage не Discovered ИЛИ есть успешная outreach-отправка.
    Используется Hunter для UI-счётчика `already_contacted_skipped`.
    Сам лид всё равно upsert'ится — свежие контакты от DaData полезны.
    """
    from sqlalchemy import select

    with _session_module.SessionLocal() as session:
        row = session.execute(
            select(Lead.stage, Lead.last_outreach_at).where(Lead.inn == inn)
        ).first()
    if row is None:
        return False
    stage, last_outreach_at = row
    # DROPPED/PHONE_ONLY — лид сохранён, но с ним никто не работал. Считать их
    # «уже в работе» значит раздуть счётчик UI сотнями мусорных (спека §6.3).
    not_yet_worked = (LeadStage.DISCOVERED, LeadStage.DROPPED, LeadStage.PHONE_ONLY)
    return stage not in not_yet_worked or last_outreach_at is not None


def _build_features(lead: dict[str, Any]) -> dict[str, bool]:
    """Заполняем те признаки, которые видны прямо из DaData.

    Остальные ставим в False (Researcher обновит в Спринте 2).
    """
    okved = lead.get("okved") or ""
    in_target_okveds = any(okved.startswith(t) for t in settings.hunter_target_okveds)

    revenue = lead.get("revenue_rub")
    revenue_in_range = (
        revenue is not None
        and settings.hunter_min_revenue_rub <= revenue <= settings.hunter_max_revenue_rub
    )

    employees = lead.get("employees")
    employees_in_range = (
        employees is not None
        and settings.hunter_min_employees <= employees <= settings.hunter_max_employees
    )

    first_email = (lead.get("emails_raw") or [{}])[0]
    email_value = first_email.get("value") if isinstance(first_email, dict) else None
    has_phone = bool(lead.get("phones_raw"))

    return {
        # Поведенческие — пока не определимы из DaData (Researcher: hh.ru/Director)
        "has_active_vacancy_sales": False,
        "paid_ads_active": False,
        # Digital — пока не определимы (Researcher: парсинг сайта)
        "has_jivosite": False,
        "site_alive": False,
        "has_whatsapp_button": False,
        "has_form": False,
        "has_acquiring": False,
        # Контактная зрелость — частично из DaData
        "tenchat_active": False,
        "reviews_2gis_10plus": False,
        "corp_email": _is_corporate_email(email_value),
        "phone_present": has_phone,
        # Базовая квалификация — полностью из DaData
        "okved_high_priority": in_target_okveds,
        "revenue_in_range": revenue_in_range,
        "employees_in_range": employees_in_range,
    }


def _first_phone(lead: dict[str, Any]) -> str | None:
    phones = lead.get("phones_raw") or []
    if not phones:
        return None
    p = phones[0]
    return p.get("value") if isinstance(p, dict) else None


def _first_email(lead: dict[str, Any]) -> str | None:
    emails = lead.get("emails_raw") or []
    if not emails:
        return None
    e = emails[0]
    return e.get("value") if isinstance(e, dict) else None


def _is_potential_reseller(okved: str | None) -> bool:
    if not okved:
        return False
    return any(okved.startswith(t) for t in settings.hunter_reseller_okveds)


# ---------------------------------------------------------------- upsert

def _upsert_lead(
    lead: dict[str, Any],
    decision: FilterDecision,
    features: dict[str, bool] | None,
    job_id: uuid.UUID | None = None,
    target_stage: "LeadStage | None" = None,
    contact_search_blob: dict[str, Any] | None = None,
    site_reality_blob: dict[str, Any] | None = None,
) -> None:
    """Идемпотентный upsert по inn с защитой воронки.

    См. spec «Защита от регресса воронки» —
    docs/superpowers/specs/2026-05-26-hunter-ui-and-db-expansion-design.md
    """
    if target_stage is None:
        target_stage = LeadStage.DISCOVERED if decision.passed else LeadStage.REJECTED_BY_ICP

    reg_iso = lead.get("registration_date_iso")
    reg_dt = datetime.fromisoformat(reg_iso) if reg_iso else None

    insert_payload = {
        "inn": lead["inn"],
        "name": lead.get("name") or "",
        "name_full": lead.get("name_full"),
        "ogrn": lead.get("ogrn"),
        "kpp": lead.get("kpp"),
        "opf_short": lead.get("opf_short"),
        "okved_main": lead.get("okved"),
        "okveds_extra": lead.get("okveds_extra"),
        "revenue_rub": lead.get("revenue_rub"),
        "employees": lead.get("employees"),
        "region_kladr": lead.get("region_kladr"),
        "region_name": lead.get("region_name"),
        "city": lead.get("city"),
        "address": lead.get("address"),
        "phone": _first_phone(lead),
        "email": _first_email(lead),
        "website": lead.get("website"),
        "state_status": lead.get("state_status"),
        "registration_date": reg_dt,
        "fio_director": lead.get("fio_director"),
        "features": features or {},
        "weights_version": WEIGHTS_VERSION,
        "stage": target_stage,
        "is_potential_reseller": _is_potential_reseller(lead.get("okved")),
        "source": "hunter:dadata",
        "source_run_id": job_id,
        "enrichment": {
            **({"contact_search": contact_search_blob} if contact_search_blob else {}),
            **({"site_reality": site_reality_blob} if site_reality_blob else {}),
        },
    }

    with _session_module.SessionLocal() as session:
        insert_factory = _select_insert_dialect(session)
        stmt = insert_factory(Lead).values(**insert_payload)

        always_update = {
            "name": stmt.excluded.name,
            "name_full": stmt.excluded.name_full,
            "ogrn": stmt.excluded.ogrn,
            "kpp": stmt.excluded.kpp,
            "opf_short": stmt.excluded.opf_short,
            "okved_main": stmt.excluded.okved_main,
            "okveds_extra": stmt.excluded.okveds_extra,
            "revenue_rub": stmt.excluded.revenue_rub,
            "employees": stmt.excluded.employees,
            "region_kladr": stmt.excluded.region_kladr,
            "region_name": stmt.excluded.region_name,
            "city": stmt.excluded.city,
            "address": stmt.excluded.address,
            "state_status": stmt.excluded.state_status,
            "registration_date": stmt.excluded.registration_date,
            "features": stmt.excluded.features,
            "weights_version": stmt.excluded.weights_version,
            "is_potential_reseller": stmt.excluded.is_potential_reseller,
        }

        only_if_null = {
            "phone": func.coalesce(Lead.phone, stmt.excluded.phone),
            "email": func.coalesce(Lead.email, stmt.excluded.email),
            "website": func.coalesce(Lead.website, stmt.excluded.website),
            "fio_director": func.coalesce(Lead.fio_director, stmt.excluded.fio_director),
        }

        # DROPPED и PHONE_ONLY — рабочие карантины, а не продвинутые стадии.
        # Если они попадают в advanced_stages, CASE навсегда возвращает старую
        # стадию, и лид не поднимется даже когда Apify найдёт ему контакты —
        # фича блокировала бы сама себя (спека §6.1, аудит B1).
        advanced_stages = ", ".join(
            f"'{s.value}'"
            for s in LeadStage
            if s not in (
                LeadStage.DISCOVERED,
                LeadStage.REJECTED_BY_ICP,
                LeadStage.LOW_CONTACT_QUALITY,
                LeadStage.DROPPED,
                LeadStage.PHONE_ONLY,
            )
        )
        stage_update = {
            "stage": text(
                f"CASE WHEN leads.stage IN ({advanced_stages}) "
                f"THEN leads.stage ELSE excluded.stage END"
            )
        }

        source_run_id_update = {
            "source_run_id": text(
                "CASE "
                "WHEN leads.stage = 'rejected_by_icp' AND excluded.stage = 'discovered' "
                "  THEN excluded.source_run_id "
                "WHEN leads.stage = 'discovered' AND leads.last_outreach_at IS NULL "
                "  THEN excluded.source_run_id "
                "ELSE leads.source_run_id END"
            )
        }

        # enrichment мёржим только когда есть новый contact_search-блоб:
        # JSONB-конкатенация (||) сохраняет существующие ключи (reengagement_log
        # и т.п.). Без блоба enrichment не трогаем — старое поведение.
        # || намеренно поверхностный (top-level): contact_search — самостоятельное
        # поддерево, нам нужно лишь добавить/заменить его, не сливая внутрь.
        # Lead.enrichment NOT NULL (default dict) — coalesce-guard не нужен.
        enrichment_update = {}
        if contact_search_blob or site_reality_blob:
            enrichment_update = {
                "enrichment": Lead.enrichment.op("||")(stmt.excluded.enrichment)
            }

        update_set = {
            **always_update,
            **only_if_null,
            **stage_update,
            **source_run_id_update,
            **enrichment_update,
        }

        stmt = stmt.on_conflict_do_update(
            index_elements=["inn"],
            set_=update_set,
        )

        session.execute(stmt)
        session.commit()


# ---------------------------------------------------------------- Apify-фаза

@dataclass
class PendingLead:
    """Лид, просохший в проходе 1: ICP пройден, но email не найден.

    В БД ещё не записан — стадия решается в проходе 2, после Apify. Писать
    DROPPED в проходе 1 нельзя: получилась бы двойная запись с разными
    стадиями (спека §5.4).
    """
    lead: dict[str, Any]
    decision: FilterDecision
    contact_result: ContactSearchResult
    apify_result: ApifyPlacesResult | None = None


def _group_by_city(pendings: list[PendingLead]) -> dict[str | None, list[PendingLead]]:
    """Сгруппировать буфер по городам.

    `locationQuery` актора — один на запуск, поэтому батч однороден по городу.
    Лиды без города идут отдельной группой (матчинг там строже — только по ИНН).
    """
    groups: dict[str | None, list[PendingLead]] = {}
    for p in pendings:
        groups.setdefault(p.lead.get("city") or None, []).append(p)
    return groups


def _to_batch_items(pendings: list[PendingLead]) -> list[BatchItem]:
    """Собрать вход батча из буфера."""
    return [
        BatchItem(
            inn=p.lead["inn"],
            name=p.lead.get("name") or "",
            city=p.lead.get("city"),
            address_hint=p.lead.get("address"),
        )
        for p in pendings
    ]


async def _run_apify_phase(
    pendings: list[PendingLead],
    stats: HunterStats,
    budget: "apify_budget.BudgetGuard | None",
    on_progress: Callable[[HunterStats], None] | None = None,
) -> None:
    """Фаза батча: добрать контакты просохшим лидам через Apify.

    Проставляет `pending.apify_result` на месте. Fail-soft: любая беда с
    источником оставляет `apify_result=None`, и лид уйдёт в DROPPED — но
    сохранится, а не потеряется.

    Args:
        pendings: буфер лидов после прохода 1.
        stats: счётчики прогона.
        budget: страж дневного лимита (None — лимит не проверяем, для тестов).
        on_progress: колбэк прогресса; дёргается после каждой группы, иначе UI
            выглядит зависшим на время ожидания актора (аудит M8).
    """
    if not settings.apify_enabled or not pendings:
        return

    # TTL: за тех, кого недавно проверяли, платить второй раз незачем.
    fresh: list[PendingLead] = []
    for p in pendings:
        if apify_budget.is_within_recheck_ttl(p.lead["inn"]):
            stats.apify_skipped_ttl += 1
        else:
            fresh.append(p)
    if not fresh:
        return

    for city, group in _group_by_city(fresh).items():
        for chunk_start in range(0, len(group), settings.apify_batch_size):
            chunk = group[chunk_start : chunk_start + settings.apify_batch_size]
            if budget is not None and not budget.can_spend():
                stats.apify_skipped_budget += len(chunk)
                logger.warning("Hunter: дневной лимит Apify исчерпан, пропускаю {} лидов",
                               len(chunk))
                continue

            outcome = await apify_places.lookup_batch(_to_batch_items(chunk), city=city)
            stats.apify_batches += 1
            stats.apify_lookups += len(chunk)
            stats.apify_charged_usd += outcome.charged_usd
            if budget is not None:
                budget.add_spend(outcome.charged_usd)
            if outcome.batch_error:
                stats.apify_errors += 1
                logger.warning("Hunter: батч Apify отдал ошибку {}", outcome.batch_error)

            for p in chunk:
                res = outcome.results.get(p.lead["inn"])
                if res is None:
                    continue
                p.apify_result = res
                if res.matched:
                    stats.apify_matched += 1
                elif res.match_reason == "not_found":
                    stats.apify_not_found += 1
                elif res.match_reason in ("rejected_network", "rejected_low_score"):
                    stats.apify_rejected_match += 1

            if on_progress is not None:
                try:
                    on_progress(stats)
                except Exception:
                    logger.exception("Hunter: on_progress callback failed, продолжаю")


def _apify_blob(res: ApifyPlacesResult, has_website: bool) -> dict[str, Any]:
    """Блоб источника для enrichment.contact_search.sources_results."""
    blob = res.to_dict()
    blob["has_website"] = has_website
    # ⚑ Отсутствие сайта — не брак лида, а квалифицирующий признак под оффер
    # «сайт + AI-агент 24/7»: боль видна ещё до разговора (спека §6bis).
    blob["no_site_opportunity"] = not has_website
    if not has_website:
        blob["call_script_hint"] = "no_site_ai_agent"
    return blob


# ---------------------------------------------------------------- main

async def run_hunter(
    okveds: list[str] | None = None,
    region_kladr: str | None = None,
    count_per_okved: int = 100,
    enrich: bool = True,
    job_id: uuid.UUID | None = None,
    on_progress: Callable[["HunterStats"], None] | None = None,
    niche_preset_key: str | None = None,
) -> HunterStats:
    """Запустить Hunter по списку ОКВЭДов в одном регионе.

    okveds: если None — берётся из settings.hunter_target_okveds
    region_kladr: если None — settings.hunter_target_regions[0]
    enrich: если True — для каждого лида делается find-party-by-inn
            (дороже по запросам, но даёт finance + employee_count)
    """
    target_okveds = okveds or list(settings.hunter_target_okveds)
    target_region = region_kladr or (
        settings.hunter_target_regions[0] if settings.hunter_target_regions else None
    )
    thresholds = IcpThresholds(
        min_revenue_rub=settings.hunter_min_revenue_rub,
        max_revenue_rub=settings.hunter_max_revenue_rub,
        min_employees=settings.hunter_min_employees,
        max_employees=settings.hunter_max_employees,
        min_company_age_years=settings.hunter_min_company_age_years,
    )

    stats = HunterStats()
    client = get_dadata_client()
    seen_inns: set[str] = set()
    # Буфер просохших лидов для батча Apify (спека §5.4). Стадия им ставится
    # только в проходе 2 — раньше писать нельзя, будет двойная запись.
    pending: list[PendingLead] = []
    budget = apify_budget.BudgetGuard() if settings.apify_enabled else None

    async def _drain_pending() -> None:
        """Прогнать буфер через Apify и дописать лиды в БД."""
        if not pending:
            return
        batch, pending[:] = list(pending), []
        # Прогресс флашим до фазы батча: она долгая (актор + поллинг), иначе
        # UI выглядит зависшим (аудит M8).
        if on_progress is not None:
            try:
                on_progress(stats)
            except Exception:
                logger.exception("Hunter: on_progress callback failed, продолжаю")
        await _run_apify_phase(batch, stats, budget=budget, on_progress=on_progress)
        for p in batch:
            try:
                await _finalize_lead(
                    p, stats, job_id=job_id,
                    niche_preset_key=niche_preset_key, on_progress=on_progress,
                )
            except Exception:
                stats.errors += 1
                logger.exception("Hunter: ошибка финализации {}, пропускаю", p.lead.get("inn"))

    # DaData suggest требует непустой query. Перебираем самые частые
    # ОПФ-префиксы, чтобы покрыть юрлица и ИП. Дедуп по ИНН.
    queries = ("ООО", "ИП", "АО", "ЗАО", "ОАО")

    # ВАЖНО: НЕ оборачиваем в try/finally с aclose() — DaData-клиент singleton,
    # закрытие ломает все последующие запуски Hunter в этом же процессе backend.
    # Singleton сам закроется при остановке процесса (см. dadata.py:39).
    # Регрессия: до 2026-05-28 здесь стоял finally: aclose() → второй
    # запуск Hunter падал с "Cannot send a request, as the client has been closed".
    for okved in target_okveds:
        logger.info("Hunter: ищу ОКВЭД {} в регионе {}", okved, target_region)
        for q in queries:
            suggestions = await client.suggest_party(
                query=q,
                okved=[okved],
                region_kladr_id=target_region,
                count=count_per_okved,
            )
            stats.fetched += len(suggestions)

            for s in suggestions:
                inn = ((s.get("data") or {}).get("inn"))
                if inn and inn in seen_inns:
                    continue  # Уже обработан в этом запуске
                if inn:
                    seen_inns.add(inn)
                try:
                    p = await _process_one_phase1(
                        s, client, thresholds, stats,
                        enrich=enrich, job_id=job_id, on_progress=on_progress,
                        niche_preset_key=niche_preset_key,
                    )
                except Exception:
                    stats.errors += 1
                    logger.exception("Hunter: ошибка на одной компании, пропускаю")
                    continue
                if p is not None:
                    pending.append(p)
                    if len(pending) >= settings.apify_batch_size:
                        await _drain_pending()

    # Хвост буфера — прогон закончился, добираем что накопилось.
    await _drain_pending()

    logger.info(
        "Hunter завершён: fetched={} accepted={} rejected={} errors={}",
        stats.fetched, stats.accepted, stats.rejected_by_icp, stats.errors,
    )
    if stats.rejection_reasons:
        logger.info("Top-причин отказа: {}", _top_reasons(stats.rejection_reasons, 10))
    return stats


async def _process_one_phase1(
    suggestion: dict[str, Any],
    client: DaDataClient,
    thresholds: IcpThresholds,
    stats: HunterStats,
    enrich: bool,
    job_id: uuid.UUID | None = None,
    on_progress: Callable[[HunterStats], None] | None = None,
    niche_preset_key: str | None = None,
) -> PendingLead | None:
    """Проход 1: DaData-обогащение, ICP, бесплатная цепочка contact_finder.

    Лид, которому email нашёлся бесплатно, дописывается в БД прямо здесь —
    короткое замыкание цепочки сохраняется полностью, и в платный батч Apify
    он не попадает (спека §5.4, аудит B5/M5).

    Args:
        suggestion: сырой ответ DaData suggest.
        client: клиент DaData.
        thresholds: пороги ICP.
        stats: счётчики прогона.
        enrich: делать ли find_party_by_inn.
        job_id: id прогона Хантера.
        on_progress: колбэк прогресса.
        niche_preset_key: ключ пресета ниши.

    Returns:
        PendingLead, если лид просох (email не найден) и его надо отдать в батч
        Apify. None — лид уже финализирован или отсеян.
    """
    lead = _extract_lead_from_dadata(suggestion)
    if not lead:
        stats.errors += 1
        return None

    if _check_already_contacted(lead["inn"]):
        stats.already_contacted_skipped += 1

    if enrich:
        try:
            enriched_data = await client.find_party_by_inn(lead["inn"])
            if enriched_data:
                # Дополняем недостающие поля
                finance = enriched_data.get("finance") or {}
                if lead.get("revenue_rub") is None:
                    lead["revenue_rub"] = _safe_int(finance.get("income"))
                if lead.get("employees") is None:
                    lead["employees"] = _safe_int(enriched_data.get("employee_count"))
                # Доп ОКВЭДы есть только в find-party
                okveds = enriched_data.get("okveds") or []
                if okveds and not lead.get("okveds_extra"):
                    lead["okveds_extra"] = [o.get("code") for o in okveds if o.get("code")]
                # ФИО руководителя: find-party нередко возвращает management
                # даже когда в suggest его нет — добиваем здесь.
                if not lead.get("fio_director"):
                    lead["fio_director"] = _extract_director_fio(enriched_data)
                stats.enriched += 1
        except Exception:
            logger.exception("Hunter: enrich {} упал, продолжаю без него", lead["inn"])

    decision = passes_icp(lead, thresholds=thresholds, niche_preset_key=niche_preset_key)

    if not decision.passed:
        stats.rejected_by_icp += 1
        for r in decision.reasons:
            stats.add_rejection(_reason_bucket(r))
        _upsert_lead(lead, decision, features=None, job_id=job_id)
        if on_progress is not None:
            try:
                on_progress(stats)
            except Exception:
                logger.exception("Hunter: on_progress callback failed, продолжаю")
        return None

    contact_result = await contact_finder.find_contacts(
        inn=lead["inn"],
        name=lead.get("name") or "",
        okved=lead.get("okved"),
        region_kladr=lead.get("region_kladr"),
        website_from_dadata=lead.get("website"),
        emails_from_dadata=lead.get("emails_raw") or [],
    )
    stats.contact_search_total_ms += contact_result.elapsed_ms
    if "perplexity" in contact_result.sources_tried:
        stats.perplexity_calls += 1

    if contact_result.chosen_email is None:
        # Просох на бесплатной цепочке — в буфер под батч Apify. В БД НЕ пишем:
        # стадию решает проход 2, иначе двойная запись с разными стадиями.
        logger.info("Hunter: lead {} bez email ({}), v ochered' na Apify",
                    lead["inn"], contact_result.skip_reason)
        return PendingLead(lead=lead, decision=decision, contact_result=contact_result)

    await _accept_lead(
        lead, decision, contact_result, stats,
        job_id=job_id, niche_preset_key=niche_preset_key, on_progress=on_progress,
    )
    return None


async def _accept_lead(
    lead: dict[str, Any],
    decision: FilterDecision,
    contact_result: ContactSearchResult,
    stats: HunterStats,
    job_id: uuid.UUID | None,
    niche_preset_key: str | None,
    on_progress: Callable[[HunterStats], None] | None,
    forced_stage: LeadStage | None = None,
    extra_source_blob: dict[str, Any] | None = None,
) -> None:
    """Записать принятый лид: Site Reality, выбор стадии, upsert.

    Общий хвост для прохода 1 (email нашёлся бесплатно) и прохода 2 (email
    добрал Apify) — чтобы логика записи не разъехалась между ветками.

    Args:
        lead: плоский dict лида.
        decision: вердикт ICP.
        contact_result: результат contact_finder (возможно, дополненный Apify).
        stats: счётчики прогона.
        job_id: id прогона Хантера.
        niche_preset_key: ключ пресета ниши.
        on_progress: колбэк прогресса.
        forced_stage: стадия в обход `final_stage_decision` (PHONE_ONLY/DROPPED
            из прохода 2 — там решает наличие сайта, а не email).
        extra_source_blob: блоб источника Apify для enrichment.
    """
    if contact_result.website:
        lead["website"] = contact_result.website
    elif not lead.get("website") and contact_result.chosen_email:
        # Sprint 15.1: contact_finder не нашёл сайт — выводим из корпоративного
        # email-домена (ekbsales@fiera.ru -> https://fiera.ru). Freemail-домены
        # отсекаются внутри website_from_email. Site Reality НЕ запускаем: домен
        # живьём не проверяли, Reality читает contact_result.website (остаётся None).
        fallback_site = website_from_email(contact_result.chosen_email)
        if fallback_site:
            lead["website"] = fallback_site
    # _upsert_lead берёт контакт через _first_email/_first_phone (читают
    # emails_raw/phones_raw). Кладём найденный контакт туда, иначе он потеряется.
    if contact_result.chosen_email:
        lead["emails_raw"] = [{"value": contact_result.chosen_email}]
    if contact_result.chosen_phone:
        lead["phones_raw"] = [{"value": contact_result.chosen_phone}]
    if contact_result.email_source:
        stats.add_email_source(contact_result.email_source)

    # --- Sprint 15: Site Reality Check ---
    # Если niche_preset_key не передан явно — пробуем вывести из ОКВЭД лида.
    effective_niche = niche_preset_key or niche_key_for_okved(lead.get("okved"))

    reality_result: SiteRealityResult | None = None
    should_call_reality = (
        settings.site_reality_enabled
        and effective_niche is not None
        and not contact_result.is_low_quality
        and contact_result.website is not None
    )
    if should_call_reality:
        stats.site_reality_called += 1
        reality_result = await check_site_reality(
            inn=lead["inn"],
            name=lead.get("name") or "",
            website=contact_result.website,
            niche=effective_niche,
        )
        if reality_result.skip_reason is None:
            stats.site_reality_succeeded += 1
        else:
            stats.site_reality_failed += 1
        if reality_result.network_type == "branch":
            stats.branch_detected_count += 1
        if (
            reality_result.is_matched is False
            and reality_result.confidence < settings.site_reality_confidence_threshold
        ):
            stats.low_confidence_count += 1
    elif settings.site_reality_enabled and not contact_result.is_low_quality:
        # Reality Check propushchen ne iz-za kill-switch i ne iz-za info@-karantina.
        # Prichiny: net website ILI OKVED ne mappilsya na niche-preset.
        # V oboikh sluchayakh nuzhno schitat' v skipped -- inache "called + skipped"
        # ne sxodyatsya s populyatsiey post-contact_finder lidov.
        stats.site_reality_skipped += 1

    # --- Final stage decision ---
    target_stage = forced_stage or final_stage_decision(contact_result, reality_result)
    if target_stage == LeadStage.LOW_CONTACT_QUALITY:
        stats.low_contact_quality += 1
    if target_stage == LeadStage.REALITY_CHECK_FAILED:
        stats.reality_check_failed_count += 1
    if target_stage == LeadStage.PHONE_ONLY:
        stats.phone_only += 1

    features = _build_features(lead)
    score_result = compute_score(features)
    logger.debug(
        "Hunter accept: {} {} score={}/{} stage={} email={} ({})",
        lead["inn"], lead.get("name"), score_result.score, score_result.max_possible,
        target_stage.value, contact_result.chosen_email, contact_result.email_source,
    )
    if target_stage != LeadStage.DROPPED:
        stats.accepted += 1
    contact_blob = contact_result.to_enrichment_dict()
    if extra_source_blob is not None:
        contact_blob["sources_results"] = {
            **(contact_blob.get("sources_results") or {}),
            apify_places.SOURCE_KEY: extra_source_blob,
        }
    _upsert_lead(
        lead, decision, features=features, job_id=job_id,
        target_stage=target_stage,
        contact_search_blob=contact_blob,
        site_reality_blob=(reality_result.to_enrichment_dict() if reality_result is not None else None),
    )
    if on_progress is not None:
        try:
            on_progress(stats)
        except Exception:
            logger.exception("Hunter: on_progress callback failed, prodolzhayu")


async def _finalize_lead(
    pending: PendingLead,
    stats: HunterStats,
    job_id: uuid.UUID | None = None,
    niche_preset_key: str | None = None,
    on_progress: Callable[[HunterStats], None] | None = None,
) -> None:
    """Проход 2: решить судьбу просохшего лида после фазы Apify.

    Маршрутизация — по наличию САЙТА, а не email (решение Михаила, спека §6bis):
        сайт есть -> http_probe -> email найден ? DISCOVERED : PHONE_ONLY
        сайта нет -> PHONE_ONLY + флаг `no_site_opportunity`

    Отсутствие сайта — не брак лида, а квалифицирующий признак под оффер
    «сайт + AI-агент 24/7».

    Args:
        pending: лид из буфера (с уже проставленным `apify_result`).
        stats: счётчики прогона.
        job_id: id прогона Хантера.
        niche_preset_key: ключ пресета ниши.
        on_progress: колбэк прогресса.
    """
    lead, cr, res = pending.lead, pending.contact_result, pending.apify_result

    if res is None or not res.matched:
        # Apify не помог — лид сохраняем в DROPPED, а не выбрасываем: он ещё
        # поднимется, когда контакты найдутся (решение 9.4).
        stats.no_email_skipped += 1
        stats.add_no_email_reason(cr.skip_reason or "unknown")
        await _accept_lead(
            lead, pending.decision, cr, stats, job_id=job_id,
            niche_preset_key=niche_preset_key, on_progress=on_progress,
            forced_stage=LeadStage.DROPPED,
            extra_source_blob=(res.to_dict() if res is not None else None),
        )
        return

    cr.sources_tried.append(apify_places.SOURCE_KEY)
    website = res.website or cr.website
    emails = list(res.emails)

    # Сайт появился — догоняем http_probe: карточка часто отдаёт только адрес
    # сайта, а почта лежит на самом сайте.
    if website and not emails:
        try:
            probe = await http_probe.probe(website)
            emails.extend(probe.emails or [])
            cr.sources_results["http_probe_apify"] = {
                "emails": probe.emails, "phones": probe.phones
            }
        except Exception:
            logger.exception("Hunter: http_probe после Apify упал для {}", lead["inn"])

    if emails:
        cls = classify_all(emails)
        if cls.chosen_email:
            cr.chosen_email = cls.chosen_email
            cr.chosen_class = cls.chosen_class
            cr.chosen_score = cls.chosen_score
            cr.is_public_provider = cls.chosen_is_public_provider
            cr.email_source = apify_places.SOURCE_KEY
            cr.is_low_quality = (
                cls.chosen_class == EmailClass.ROLE_COLD
                or (cls.chosen_is_public_provider and cls.chosen_score < 80)
            )
            cr.email_classified = {k.value: v for k, v in cls.classified.items() if v}
    cr.website = website
    if res.phones and not cr.chosen_phone:
        cr.chosen_phone = res.phones[0]

    forced = None if cr.chosen_email else LeadStage.PHONE_ONLY
    if forced is LeadStage.PHONE_ONLY:
        stats.no_email_skipped += 1
        stats.add_no_email_reason("phone_only" if res.phones else (cr.skip_reason or "unknown"))

    await _accept_lead(
        lead, pending.decision, cr, stats, job_id=job_id,
        niche_preset_key=niche_preset_key, on_progress=on_progress,
        forced_stage=forced,
        extra_source_blob=_apify_blob(res, has_website=bool(website)),
    )


async def _process_one(
    suggestion: dict[str, Any],
    client: DaDataClient,
    thresholds: IcpThresholds,
    stats: HunterStats,
    enrich: bool,
    job_id: uuid.UUID | None = None,
    on_progress: Callable[[HunterStats], None] | None = None,
    niche_preset_key: str | None = None,
) -> None:
    """Обработать одну компанию целиком, без батча Apify.

    Тонкая обёртка над двумя проходами для одиночного вызова (тесты, отладка,
    возможные будущие точечные прогоны). `run_hunter` использует проходы
    напрямую, чтобы копить буфер и платить за батч, а не за лид.
    """
    pending = await _process_one_phase1(
        suggestion, client, thresholds, stats,
        enrich=enrich, job_id=job_id, on_progress=on_progress,
        niche_preset_key=niche_preset_key,
    )
    if pending is None:
        return
    await _run_apify_phase([pending], stats, budget=None, on_progress=on_progress)
    await _finalize_lead(
        pending, stats, job_id=job_id,
        niche_preset_key=niche_preset_key, on_progress=on_progress,
    )


def _reason_bucket(reason: str) -> str:
    """Сгруппировать конкретные причины («revenue_low=300000») в бакеты."""
    return reason.split("=", 1)[0]


def _top_reasons(d: dict[str, int], n: int) -> list[tuple[str, int]]:
    return sorted(d.items(), key=lambda kv: kv[1], reverse=True)[:n]


# ---------------------------------------------------------------- CLI

if __name__ == "__main__":
    """Запуск из CLI: python -m backend.agents.hunter.runner"""
    asyncio.run(run_hunter())
