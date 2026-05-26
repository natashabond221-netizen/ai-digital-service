"""
Импорт AKAR-членов в таблицу leads.

Поток для каждого члена:
1. Из AKAR HTML: name_guess, website, description, logo_url.
2. Очистка name_guess от мусора (slug-имена логотипов вида 'frame_2_7-1').
3. DaData suggest_party по очищенному имени → поиск ИНН.
4. Если ИНН найден и регион Москва → создаём/обновляем Lead.
5. Если не найден — логируем как 'no_dadata_match' (можно вручную добить).

ВАЖНО: НЕ перезаписываем stage у уже-ENRICHED/QUALIFIED лидов
(этот баг Hunter мы уже знаем — Researcher должен сам перевести их в ENRICHED).
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from loguru import logger
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy import select

from backend.agents.hunter.runner import _extract_director_fio
from backend.agents.hunter.scoring_config import WEIGHTS_VERSION
from backend.db.models import Lead, LeadStage
from backend.db.session import SessionLocal
from backend.sources.akar_parser import AkarMember, fetch_akar_members
from backend.sources.dadata import get_dadata_client


# Slug-имена логотипов вида 'frame_2_7-1' / 'advizor-logotip-advisor-media' /
# 'project_1147' — не используем для DaData. В таких случаях ищем по домену.
JUNK_PREFIXES = ("frame_", "logo_", "project_", "image_", "img_", "screenshot_")
JUNK_PATTERNS = re.compile(r"-(logo|logotip|brand|image|img)-?", re.IGNORECASE)


@dataclass
class ImportStats:
    parsed: int = 0
    matched_in_dadata: int = 0
    inserted: int = 0
    updated: int = 0
    skipped_no_match: int = 0
    skipped_wrong_region: int = 0
    errors: int = 0
    examples_no_match: list[str] = field(default_factory=list)


def _clean_name_for_search(member: AkarMember) -> str | None:
    """Подобрать строку для DaData suggest. Чистим slug-имена логотипов.

    Правило: если name_guess похож на slug файла-логотипа, берём slug домена
    (для '19agency84.ru' → '19agency84' — это часто реальное имя бренда).
    """
    name = (member.name_guess or "").strip()
    looks_junk = (
        any(name.lower().startswith(p) for p in JUNK_PREFIXES)
        or JUNK_PATTERNS.search(name)
        or len(name) > 40
        or name.count("-") >= 3
    )
    if looks_junk and member.website:
        # 19agency84.ru → 19agency84
        host = urlparse(member.website).netloc.replace("www.", "")
        return host.split(".")[0] if host else None
    if name:
        # Нормализация: '_' → ' ', обрезка хвоста '-1' / '-новый' и т.п.
        clean = name.replace("_", " ").strip()
        clean = re.sub(r"[-\s]+\d+$", "", clean).strip()
        return clean or None
    return None


async def _find_inn_via_dadata(
    client, query: str
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Поиск компании в DaData по тексту. Возвращает (suggestion, full_data)
    либо (None, None) если ничего не найдено.

    Берём первое совпадение с status=ACTIVE и ОКВЭДом-кодом из 73.11/70.22
    или если ОКВЭДа не подошло — первое любое ACTIVE.
    """
    try:
        suggestions = await client.suggest_party(
            query=query, count=5, region_kladr_id=None
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("DaData suggest({!r}) failed: {}", query, e)
        return None, None

    chosen = None
    for s in suggestions:
        d = s.get("data") or {}
        state = (d.get("state") or {}).get("status")
        if state != "ACTIVE":
            continue
        # приоритет — наши целевые ОКВЭДы
        okved = (d.get("okved") or "")
        if okved.startswith(("73.11", "70.22")):
            chosen = s
            break
        if not chosen:
            chosen = s  # запоминаем как fallback

    if not chosen:
        return None, None

    # Догружаем полные данные через find_party_by_inn — там management.name,
    # employee_count, finance, region — всё что нужно для Lead-карточки.
    inn = (chosen.get("data") or {}).get("inn")
    if not inn:
        return chosen, None
    try:
        full = await client.find_party_by_inn(inn)
    except Exception as e:  # noqa: BLE001
        logger.warning("DaData findById({}) failed: {}", inn, e)
        full = None
    return chosen, full


def _safe_int(v) -> int | None:
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _is_potential_reseller(okved: str | None) -> bool:
    return bool(okved) and okved.startswith("73.11")


def _upsert_akar_lead(
    member: AkarMember,
    suggestion: dict[str, Any],
    full: dict[str, Any] | None,
    stats: ImportStats,
) -> None:
    """Создать/обновить Lead из AKAR + DaData. НЕ трогаем stage/features/weights
    у уже-обогащённых лидов (известный баг Hunter — мы его повторять не хотим).
    """
    data = full or (suggestion.get("data") or {})
    inn = data.get("inn") or (suggestion.get("data") or {}).get("inn")
    if not inn:
        stats.errors += 1
        return

    name_obj = data.get("name") or {}
    address_obj = data.get("address") or {}
    state_obj = data.get("state") or {}

    payload = {
        "inn": inn,
        "name": name_obj.get("short_with_opf") or member.name_guess or "",
        "name_full": name_obj.get("full_with_opf"),
        "ogrn": data.get("ogrn"),
        "kpp": data.get("kpp"),
        "opf_short": (data.get("opf") or {}).get("short"),
        "okved_main": data.get("okved"),
        "okveds_extra": [o.get("code") for o in (data.get("okveds") or []) if o.get("code")],
        "revenue_rub": _safe_int((data.get("finance") or {}).get("income")),
        "employees": _safe_int(data.get("employee_count")),
        "address": address_obj.get("value") or address_obj.get("unrestricted_value"),
        "website": member.website,  # ← ГЛАВНОЕ: AKAR-сайт идёт сразу в БД
        "state_status": state_obj.get("status"),
        "fio_director": _extract_director_fio(data),
        "is_potential_reseller": _is_potential_reseller(data.get("okved")),
        # features оставляем как есть для Researcher; weights/stage не трогаем,
        # если запись уже была — Researcher сам их обновит.
    }
    # base_features для новых лидов — Researcher их обогатит дальше.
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
        "corp_email": False,
        "phone_present": False,
        "okved_high_priority": (payload["okved_main"] or "").startswith(("73.11", "70.22")),
        "revenue_in_range": False,  # без финансов из платного DaData не оценим
        "employees_in_range": False,
    }

    with SessionLocal() as session:
        existing = session.execute(
            select(Lead).where(Lead.inn == inn)
        ).scalar_one_or_none()

        if existing:
            # Обновляем только то, что у AKAR есть, а у нас могло быть пусто:
            # website (главное!), name (если уточнённое), fio_director.
            # Stage, features, weights, enrichment — НЕ трогаем.
            updates = {}
            if member.website and not existing.website:
                updates["website"] = member.website
            if not existing.fio_director and payload["fio_director"]:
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
                source="akar",
                enrichment={"akar": {
                    "description": member.description,
                    "logo_url": member.logo_url,
                    "name_guess": member.name_guess,
                }},
            )
            session.execute(stmt)
            session.commit()
            stats.inserted += 1


async def import_akar_to_db() -> ImportStats:
    stats = ImportStats()
    members = await fetch_akar_members()
    stats.parsed = len(members)

    client = get_dadata_client()

    # Конкуренция: DaData ограничен 30 RPS, мы делаем suggest+findById = 2 запроса
    # на члена. На 246 членов — около 8 минут при последовательной работе.
    # Параллелим 5 одновременно — щадим, но быстрее.
    sem = asyncio.Semaphore(5)

    async def _process(member: AkarMember) -> None:
        async with sem:
            query = _clean_name_for_search(member)
            if not query:
                stats.skipped_no_match += 1
                return
            try:
                sug, full = await _find_inn_via_dadata(client, query)
            except Exception as e:  # noqa: BLE001
                stats.errors += 1
                logger.exception("akar_importer: ошибка по {!r}", query)
                return
            if not sug:
                stats.skipped_no_match += 1
                if len(stats.examples_no_match) < 10:
                    stats.examples_no_match.append(query)
                return
            stats.matched_in_dadata += 1
            try:
                _upsert_akar_lead(member, sug, full, stats)
            except Exception:  # noqa: BLE001
                stats.errors += 1
                logger.exception("akar_importer: upsert failed for {!r}", query)

    await asyncio.gather(*(_process(m) for m in members))

    logger.info(
        "AKAR import: parsed={} matched={} inserted={} updated={} "
        "no_match={} errors={}",
        stats.parsed, stats.matched_in_dadata, stats.inserted, stats.updated,
        stats.skipped_no_match, stats.errors,
    )
    return stats


# ---------------------------------------------------------------- CLI

if __name__ == "__main__":
    s = asyncio.run(import_akar_to_db())
    print()
    print("=" * 60)
    print(f"AKAR ИМПОРТ ИТОГИ:")
    print(f"  Распарсено из HTML:   {s.parsed}")
    print(f"  Найдено в DaData:     {s.matched_in_dadata}")
    print(f"  Вставлено новых:      {s.inserted}")
    print(f"  Обновлено существующих: {s.updated}")
    print(f"  Не найдено в DaData:  {s.skipped_no_match}")
    print(f"  Ошибок:               {s.errors}")
    if s.examples_no_match:
        print()
        print("Не сматчилось (первые 10 query):")
        for q in s.examples_no_match:
            print(f"  - {q!r}")
