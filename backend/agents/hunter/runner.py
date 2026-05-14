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
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from loguru import logger
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.agents.hunter.icp_filter import FilterDecision, IcpThresholds, passes_icp
from backend.agents.hunter.scorer import compute_score
from backend.agents.hunter.scoring_config import WEIGHTS_VERSION
from backend.core.settings import settings
from backend.db.models import Lead, LeadStage
from backend.db.session import SessionLocal
from backend.sources.dadata import DaDataClient, get_dadata_client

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
    rejection_reasons: dict[str, int] = field(default_factory=dict)

    def add_rejection(self, reason: str) -> None:
        self.rejection_reasons[reason] = self.rejection_reasons.get(reason, 0) + 1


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
) -> None:
    """Идемпотентный upsert по inn. Один лид = одна строка."""
    stage = LeadStage.DISCOVERED if decision.passed else LeadStage.REJECTED_BY_ICP

    reg_iso = lead.get("registration_date_iso")
    reg_dt = datetime.fromisoformat(reg_iso) if reg_iso else None

    payload = {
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
        "address": lead.get("address"),
        "phone": _first_phone(lead),
        "email": _first_email(lead),
        "state_status": lead.get("state_status"),
        "registration_date": reg_dt,
        "fio_director": lead.get("fio_director"),
        "features": features or {},
        "weights_version": WEIGHTS_VERSION,
        "stage": stage,
        "is_potential_reseller": _is_potential_reseller(lead.get("okved")),
    }

    stmt = pg_insert(Lead).values(**payload)
    stmt = stmt.on_conflict_do_update(
        index_elements=["inn"],
        set_={
            k: stmt.excluded[k]
            for k in payload
            if k != "inn"
        },
    )

    with SessionLocal() as session:
        session.execute(stmt)
        session.commit()


# ---------------------------------------------------------------- main

async def run_hunter(
    okveds: list[str] | None = None,
    region_kladr: str | None = None,
    count_per_okved: int = 100,
    enrich: bool = True,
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

    # DaData suggest требует непустой query. Перебираем самые частые
    # ОПФ-префиксы, чтобы покрыть юрлица и ИП. Дедуп по ИНН.
    queries = ("ООО", "ИП", "АО", "ЗАО", "ОАО")

    try:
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
                        await _process_one(s, client, thresholds, stats, enrich=enrich)
                    except Exception:
                        stats.errors += 1
                        logger.exception("Hunter: ошибка на одной компании, пропускаю")
    finally:
        await client.aclose()

    logger.info(
        "Hunter завершён: fetched={} accepted={} rejected={} errors={}",
        stats.fetched, stats.accepted, stats.rejected_by_icp, stats.errors,
    )
    if stats.rejection_reasons:
        logger.info("Top-причин отказа: {}", _top_reasons(stats.rejection_reasons, 10))
    return stats


async def _process_one(
    suggestion: dict[str, Any],
    client: DaDataClient,
    thresholds: IcpThresholds,
    stats: HunterStats,
    enrich: bool,
) -> None:
    lead = _extract_lead_from_dadata(suggestion)
    if not lead:
        stats.errors += 1
        return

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

    decision = passes_icp(lead, thresholds=thresholds)

    if not decision.passed:
        stats.rejected_by_icp += 1
        for r in decision.reasons:
            stats.add_rejection(_reason_bucket(r))
        _upsert_lead(lead, decision, features=None)
        return

    features = _build_features(lead)
    score_result = compute_score(features)
    logger.debug(
        "Hunter accept: {} {} score={}/{}",
        lead["inn"], lead.get("name"), score_result.score, score_result.max_possible,
    )
    stats.accepted += 1
    _upsert_lead(lead, decision, features=features)


def _reason_bucket(reason: str) -> str:
    """Сгруппировать конкретные причины («revenue_low=300000») в бакеты."""
    return reason.split("=", 1)[0]


def _top_reasons(d: dict[str, int], n: int) -> list[tuple[str, int]]:
    return sorted(d.items(), key=lambda kv: kv[1], reverse=True)[:n]


# ---------------------------------------------------------------- CLI

if __name__ == "__main__":
    """Запуск из CLI: python -m backend.agents.hunter.runner"""
    asyncio.run(run_hunter())
