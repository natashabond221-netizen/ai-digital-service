"""
Импорт компаний из реестра ПТПП (https://permtpp.ru/members/) в таблицу leads.

Параметризован по `RubricSpec` — для каждой целевой рубрики задан её slug
и список целевых ОКВЭД для фильтрации в DaData. Это позволяет точно бить
по нашим 5 нишам (Авто-Юрист / Авто-Сейлз / Авто-Пилорама) без шума.

Поток для каждой компании:
1. Парсер: name, website, email, phone, address из карточки ПТПП.
2. DaData suggest_party(name, okved=<целевые>, region=Пермь) → ИНН.
3. DaData findById(inn) → полные реквизиты + finance + employee_count.
4. Upsert в `leads`:
   — новая запись: stage=DISCOVERED, region_kladr=5900000000000,
     enrichment.permtpp = {rubric_slug, rubric_title, source_url, contacts}.
   — существующая: ПУСТЫЕ поля (website/email/phone/fio_director) дозаполняются,
     stage/features/weights НЕ трогаем.

Этот importer НЕ применяет ICP-фильтр (3-12M₽, штат от 2). Это делает Hunter
на следующем этапе. Importer только заводит DISCOVERED-лидов.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.agents.hunter.runner import _extract_director_fio
from backend.agents.hunter.scoring_config import WEIGHTS_VERSION
from backend.db.models import Lead, LeadStage
from backend.db.session import SessionLocal
from backend.sources.dadata import get_dadata_client
from backend.sources.permtpp_parser import (
    PermTppCompany,
    fetch_companies_for_rubric,
    fetch_rubrics,
)

# КЛАДР-код Пермского края (субъект РФ)
PERM_KRAI_KLADR = "5900000000000"

# DaData возвращает ОКВЭД одной строкой "69.10". Префикс достаточно для матча.


@dataclass(frozen=True)
class RubricSpec:
    """Соответствие рубрики ПТПП → целевые ОКВЭДы DaData → рекомендуемый пакет."""
    slug: str
    target_okved_prefixes: tuple[str, ...]
    package_hint: str  # для логов / последующего Pain-Mapper'а


# Пять целевых рубрик из project_perm_expansion. Расширяется без правок importer'а.
DEFAULT_RUBRICS: tuple[RubricSpec, ...] = (
    RubricSpec(
        slug="konsaltingovye_yuridicheskie_uslugi_uslugi_eksperta",
        target_okved_prefixes=("69.10", "69.20", "70.22"),
        package_hint="Авто-Юрист",
    ),
    RubricSpec(
        slug="auditorskie_bukhgalterskie_uslugi",
        target_okved_prefixes=("69.20", "69.10"),
        package_hint="Авто-Бухгалтер",
    ),
    RubricSpec(
        slug="snabzhenie_sbyt",
        target_okved_prefixes=("46.",),
        package_hint="Авто-Сейлз",
    ),
    RubricSpec(
        slug="lesnaya_i_derevoobrabatyvayushchaya_promyshlennost",
        target_okved_prefixes=("16.", "31.0"),
        package_hint="Авто-Пилорама",
    ),
    RubricSpec(
        slug="mashinostroitelnaya_promyshlennost",
        target_okved_prefixes=("25.", "27.", "28.", "29.", "30."),
        package_hint="Авто-Пилорама",
    ),
)


@dataclass
class ImportStats:
    parsed: int = 0
    matched_in_dadata: int = 0
    inserted: int = 0
    updated: int = 0
    skipped_no_match: int = 0
    skipped_wrong_okved: int = 0
    skipped_wrong_region: int = 0
    errors: int = 0
    examples_no_match: list[str] = field(default_factory=list)
    per_rubric: dict[str, dict[str, int]] = field(default_factory=dict)


# Чистка названия для DaData suggest. На ПТПП названия уже почти чистые
# (h1 страницы), но бывают кавычки-ёлочки, восклицательные знаки, дефисы внутри
# юр-наименования (КОМПАНИЯ «ИНКОРС» → «КОМПАНИЯ ИНКОРС»).
_QUOTES_RE = re.compile(r"[«»\"']")
_PARENS_RE = re.compile(r"\s*\([^)]*\)")  # отрезаем хвосты вида "(ТД)" в конце


def _clean_name_for_search(name: str) -> str | None:
    s = _QUOTES_RE.sub(" ", name)
    s = _PARENS_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s or None


def _matches_target_okved(okved: str | None, prefixes: tuple[str, ...]) -> bool:
    if not okved:
        return False
    return any(okved.startswith(p) for p in prefixes)


async def _find_inn_via_dadata(
    client,
    query: str,
    target_okved_prefixes: tuple[str, ...],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None]:
    """Поиск (suggest+findById). Возвращает (suggestion, full_data, reject_reason).

    Если suggest вообще ничего не вернул → ("no_match", None, None).
    Если есть результаты, но ни один не совпал по ОКВЭД-префиксу → ("wrong_okved", ...).
    """
    try:
        suggestions = await client.suggest_party(
            query=query,
            count=5,
            region_kladr_id=PERM_KRAI_KLADR,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("DaData suggest({!r}) failed: {}", query, e)
        return None, None, "dadata_error"

    if not suggestions:
        return None, None, "no_match"

    chosen = None
    for s in suggestions:
        d = s.get("data") or {}
        state = (d.get("state") or {}).get("status")
        if state != "ACTIVE":
            continue
        okved = d.get("okved") or ""
        if _matches_target_okved(okved, target_okved_prefixes):
            chosen = s
            break

    if not chosen:
        return None, None, "wrong_okved"

    inn = (chosen.get("data") or {}).get("inn")
    if not inn:
        return chosen, None, None
    try:
        full = await client.find_party_by_inn(inn)
    except Exception as e:  # noqa: BLE001
        logger.warning("DaData findById({}) failed: {}", inn, e)
        full = None
    return chosen, full, None


def _safe_int(v) -> int | None:
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _is_potential_reseller(okved: str | None) -> bool:
    return bool(okved) and okved.startswith("73.11")


def _upsert_permtpp_lead(
    company: PermTppCompany,
    rubric: RubricSpec,
    suggestion: dict[str, Any],
    full: dict[str, Any] | None,
    stats: ImportStats,
) -> None:
    """Создать/обновить Lead. У существующих лидов stage/features НЕ трогаем."""
    data = full or (suggestion.get("data") or {})
    inn = data.get("inn")
    if not inn:
        stats.errors += 1
        return

    name_obj = data.get("name") or {}
    address_obj = data.get("address") or {}
    state_obj = data.get("state") or {}
    okved_main = data.get("okved")

    # КЛАДР региона из DaData (subject-level)
    region_kladr = ((address_obj.get("data") or {}).get("region_kladr_id")) or PERM_KRAI_KLADR

    payload = {
        "inn": inn,
        "name": name_obj.get("short_with_opf") or company.name,
        "name_full": name_obj.get("full_with_opf"),
        "ogrn": data.get("ogrn"),
        "kpp": data.get("kpp"),
        "opf_short": (data.get("opf") or {}).get("short"),
        "okved_main": okved_main,
        "okveds_extra": [o.get("code") for o in (data.get("okveds") or []) if o.get("code")],
        "revenue_rub": _safe_int((data.get("finance") or {}).get("income")),
        "employees": _safe_int(data.get("employee_count")),
        "region_kladr": region_kladr,
        "address": address_obj.get("value") or address_obj.get("unrestricted_value") or company.address,
        "website": company.website,
        "email": company.email,
        "phone": company.phone,
        "state_status": state_obj.get("status"),
        "fio_director": _extract_director_fio(data),
        "is_potential_reseller": _is_potential_reseller(okved_main),
    }

    base_features = {
        "has_active_vacancy_sales": False,
        "paid_ads_active": False,
        "has_jivosite": False,
        "site_alive": False,
        "has_whatsapp_button": False,
        "has_form": False,
        "has_acquiring": False,
        "tenchat_active": False,
        "reviews_2gis_10plus": False,
        "corp_email": bool(payload["email"]),
        "phone_present": bool(payload["phone"]),
        "okved_high_priority": _matches_target_okved(okved_main, rubric.target_okved_prefixes),
        "revenue_in_range": False,
        "employees_in_range": False,
    }

    permtpp_enrichment = {
        "rubric_slug": company.rubric_slug,
        "rubric_title": company.rubric_title,
        "source_url": company.source_url,
        "company_slug": company.slug,
        "package_hint": rubric.package_hint,
        "fetched_at": company.fetched_at,
    }

    with SessionLocal() as session:
        existing = session.execute(select(Lead).where(Lead.inn == inn)).scalar_one_or_none()
        if existing:
            updates = {}
            if company.website and not existing.website:
                updates["website"] = company.website
            if company.email and not existing.email:
                updates["email"] = company.email
            if company.phone and not existing.phone:
                updates["phone"] = company.phone
            if payload["fio_director"] and not existing.fio_director:
                updates["fio_director"] = payload["fio_director"]
            if updates:
                session.execute(
                    Lead.__table__.update().where(Lead.inn == inn).values(**updates)
                )
                session.commit()
                stats.updated += 1
        else:
            stmt = pg_insert(Lead).values(
                **payload,
                features=base_features,
                weights_version=WEIGHTS_VERSION,
                stage=LeadStage.DISCOVERED,
                source="permtpp",
                enrichment={"permtpp": permtpp_enrichment},
            )
            session.execute(stmt)
            session.commit()
            stats.inserted += 1


async def import_permtpp_to_db(
    rubrics: tuple[RubricSpec, ...] = DEFAULT_RUBRICS,
    concurrency: int = 4,
    dry_run: bool = False,
) -> ImportStats:
    """Прогнать все целевые рубрики ПТПП в БД.

    Args:
        rubrics: список RubricSpec. По умолчанию — 5 целевых ниш.
        concurrency: количество одновременных HTTP-запросов к permtpp и DaData.
        dry_run: если True, парсит, дёргает DaData, но НЕ пишет в БД.
            Используется для предварительной оценки качества матчинга.
    """
    stats = ImportStats()
    client = get_dadata_client()

    # Получим titles рубрик (для логов и enrichment)
    rubrics_index = dict(await fetch_rubrics())

    for rubric in rubrics:
        rubric_title = rubrics_index.get(rubric.slug)
        rubric_stats = {"parsed": 0, "matched": 0, "inserted": 0, "updated": 0, "rejected": 0}
        logger.info(
            "ПТПП ввоз рубрики {!r} ({}); таргет ОКВЭД: {}",
            rubric.slug, rubric_title or "?", rubric.target_okved_prefixes,
        )

        companies, parse_stats = await fetch_companies_for_rubric(
            rubric.slug, rubric_title=rubric_title, concurrency=concurrency,
        )
        rubric_stats["parsed"] = len(companies)
        stats.parsed += len(companies)

        sem = asyncio.Semaphore(concurrency)

        async def _process(company: PermTppCompany) -> None:
            async with sem:
                query = _clean_name_for_search(company.name)
                if not query:
                    stats.skipped_no_match += 1
                    return
                sug, full, reason = await _find_inn_via_dadata(
                    client, query, rubric.target_okved_prefixes,
                )
                if reason == "no_match":
                    stats.skipped_no_match += 1
                    if len(stats.examples_no_match) < 10:
                        stats.examples_no_match.append(f"{rubric.slug}: {query!r}")
                    rubric_stats["rejected"] += 1
                    return
                if reason == "wrong_okved":
                    stats.skipped_wrong_okved += 1
                    rubric_stats["rejected"] += 1
                    return
                if reason == "dadata_error":
                    stats.errors += 1
                    return
                if not sug:
                    stats.skipped_no_match += 1
                    return

                stats.matched_in_dadata += 1
                rubric_stats["matched"] += 1
                if dry_run:
                    return
                before_inserted = stats.inserted
                before_updated = stats.updated
                try:
                    _upsert_permtpp_lead(company, rubric, sug, full, stats)
                except Exception:  # noqa: BLE001
                    stats.errors += 1
                    logger.exception("permtpp upsert failed for {!r}", query)
                    return
                rubric_stats["inserted"] += stats.inserted - before_inserted
                rubric_stats["updated"] += stats.updated - before_updated

        await asyncio.gather(*(_process(c) for c in companies))
        stats.per_rubric[rubric.slug] = rubric_stats
        logger.info(
            "ПТПП рубрика {!r}: parsed={parsed} matched={matched} "
            "inserted={inserted} updated={updated} rejected={rejected}",
            rubric.slug, **rubric_stats,
        )

    logger.info(
        "ПТПП import готов: parsed={} matched={} inserted={} updated={} "
        "no_match={} wrong_okved={} errors={}",
        stats.parsed, stats.matched_in_dadata, stats.inserted, stats.updated,
        stats.skipped_no_match, stats.skipped_wrong_okved, stats.errors,
    )
    return stats


# ════════════════════════════════════════════════════════════════════════
# CLI
# ════════════════════════════════════════════════════════════════════════


if __name__ == "__main__":
    import sys

    dry = "--dry-run" in sys.argv
    s = asyncio.run(import_permtpp_to_db(dry_run=dry))
    print()
    print("=" * 70)
    print(f"ПТПП ИМПОРТ ИТОГИ ({'DRY-RUN' if dry else 'РЕАЛЬНЫЙ'}):")
    print(f"  Распарсено компаний:   {s.parsed}")
    print(f"  Найдено в DaData:      {s.matched_in_dadata}")
    print(f"  Вставлено новых:       {s.inserted}")
    print(f"  Обновлено существующих:{s.updated}")
    print(f"  Не найдено в DaData:   {s.skipped_no_match}")
    print(f"  Не та ОКВЭД:           {s.skipped_wrong_okved}")
    print(f"  Ошибок:                {s.errors}")
    print()
    print("По рубрикам:")
    for slug, r in s.per_rubric.items():
        print(f"  {slug:60} "
              f"parsed={r['parsed']:>3} matched={r['matched']:>3} "
              f"ins={r['inserted']:>3} rej={r['rejected']:>3}")
    if s.examples_no_match:
        print()
        print("Не сматчилось (первые 10 query):")
        for q in s.examples_no_match:
            print(f"  - {q}")
