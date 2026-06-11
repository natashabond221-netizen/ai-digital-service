"""
Pain-Mapper runner — Sprint 2.

Поток для одного лида (stage=ENRICHED, weights_version=v2):

    1. Читаем lead.enrichment + features
    2. КЭШ: если pain_verdict.digital_fingerprint_hash совпадает с текущим
            и (now - verdict_at) < CACHE_TTL_DAYS — возвращаем кэш, LLM не зовём
    3. THRESHOLD: если score < min_score и НЕ relax_threshold — verdict без LLM
       (rationale="below_threshold"), pitch не генерится
    4. LLM: формируем промпт, дёргаем `router.acomplete(task_type="analyst")`
    5. Парсим JSON, валидируем структуру
    6. Сохраняем pain_verdict в enrichment, переводим stage=QUALIFIED если is_qualified

Принципы:
- Pain-Mapper НЕ переписывает чужие ключи enrichment; добавляет/обновляет
  только `pain_verdict`.
- При сбое LLM — verdict с `error`, stage не меняется. Pitch=null.
- Параллелизм по лидам = 2 (LLM-запросы дороже сетевых, не давим провайдера).
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.agents.hunter.scorer import compute_score
from backend.agents.hunter.scoring_config import WEIGHTS_VERSION_V2
from backend.agents.pain_mapper.prompts import (
    PACKAGE_TO_TYPE,
    SYSTEM_PROMPT,
    build_user_prompt,
    okved_to_package,
)
from backend.services.niche_router import VALID_PACKAGES  # noqa: E402
from backend.core.audit_signing import sign as sign_audit_url
from backend.core.llm_router import router as llm_router
from backend.core.settings import settings
from backend.db.models import Lead, LeadStage
from backend.db.session import SessionLocal

CACHE_TTL_DAYS = 7
# Если score < этого порога — LLM не зовём (экономим токены), is_qualified=false.
# Демо-режим (`relax_threshold=True`) обходит этот порог.
LLM_SKIP_THRESHOLD = 30
# v6 (2026-05-08): шаблонные постпроцессинг-вставки — security note
# перед URL и signature в конец каждого варианта (через _decorate_body).
# Гарантия одинаковой формулировки независимо от LLM.
# v7 (2026-05-08): персональный utm_inn в ROI-ссылке (`_personalize_url`),
# чтобы Tilda-вебхук привязывал заявку к лиду. Кэш v6 инвалидируется —
# иначе у старых лидов в pitch URL без inn-параметра.
# v8 (2026-05-12): подключён реальный Tilda-калькулятор по адресу
# https://start-nascent-ram.tilda.ws — задаётся через ROI_CALCULATOR_URL в .env.
# Кэш v7 инвалидируется, иначе старые pitch'и шлют клиента на placeholder.
# v9 (2026-05-19): «живой голос» — письмо подписано человеком, не компанией.
# Один вариант angle='personal' вместо трёх. Структура: приветствие → одна
# фраза «меня зовут … я автоматизирую <ниша>» → эмпатия → описание продукта
# → 2-шаговый CTA → подпись. Постпроцессинг _decorate_body больше НЕ лепит
# security-note и signature: их роль перешла в LLM-промпт + подпись.
# 4 ниши (production/legal/wholesale/services) определяются по package_hint.
# Кэш v8 инвалидируется — старые pitch'и в стиле «На связи Михаил…».
# v9.1 (2026-05-19): ROI-URL получает дополнительный параметр
# `&type=<niche>` (manufacturing/legal/wholesale/services) — Tilda-страница
# по этому параметру показывает блок вопросов под конкретную нишу. Без
# параметра клиент видит дефолтные продажные вопросы — недопустимо для
# производственника. Кэш v9 инвалидируется только из-за изменения URL.
# v9.2 (2026-05-19): к ROI-URL добавлены &exp=<unix-ts>&sig=<hmac-sha256>.
# Раньше webhook защищался статическим audit_webhook_secret в ?token=,
# который пришлось бы публиковать в HTML-блоке Tilda → утечка через
# view-source. Теперь pitch подписывает (inn, type, exp) HMAC-секретом,
# который живёт только на backend. Tilda-форма передаёт exp+sig дальше,
# webhook проверяет подпись и TTL. Кэш v9.1 инвалидируется — старые
# ссылки без подписи webhook откажется принимать.
# v10.0 (2026-05-22): niche routing вынесен в backend.services.niche_router;
# VALID_PACKAGES — единый источник истины из niche_router; _validate_verdict_payload
# теперь требует `name` как обязательный параметр (без дефолта = None).
# v10.4 (2026-06-11): седьмая ниша «Авто-Помощник» (горизонтальный fallback)
# + чистка WhatsApp из текста Авто-Бухгалтера. Bump инвалидирует кэш вердиктов.
PAIN_MAPPER_VERSION = "v10.4"
DEFAULT_TOP_N = 5
DEFAULT_CONCURRENCY = 2
LLM_TASK_TYPE = "analyst"
# v5: подняли с 0.5 до 0.75 — при низкой температуре LLM сваливается
# в шаблоны «Автоматизация квалификации», нужна разговорная вариативность.
LLM_TEMPERATURE = 0.75


@dataclass
class PainVerdict:
    """Результат Pain-Mapper-а — кладётся в enrichment.pain_verdict.

    С v4: `variants` — массив из 3 углов атаки (vacancy_focus / pain_focus /
    soft_pitch). `pitch_subject`/`pitch_body` — первый вариант для backwards-
    compat со старыми API/UI.
    """
    is_qualified: bool
    package: str | None
    pain: str | None
    pitch_subject: str | None
    pitch_body: str | None
    rationale: str
    verdict_at: str
    digital_fingerprint_hash: str
    model_used: str | None
    score_at_verdict: int
    weights_version: str
    pain_mapper_version: str
    variants: list[dict[str, str]] = field(default_factory=list)
    cache_hit: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PainMapperStats:
    processed: int = 0
    llm_calls: int = 0
    cache_hits: int = 0
    qualified: int = 0
    below_threshold: int = 0
    errors: int = 0


# ---------------------------------------------------------------- helpers

def _parse_llm_json(raw: str) -> dict[str, Any] | None:
    """Распарсить ответ модели в JSON.

    Модели иногда оборачивают в ```json ... ``` или добавляют префикс.
    Ищем первый '{' и последний '}' и пытаемся распарсить срез.
    """
    if not raw:
        return None
    # удалить markdown-обёртку, если есть
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return None


# v9: один угол 'personal' (письмо коллеги-предпринимателя). Старые углы
# vacancy_focus/pain_focus/soft_pitch оставлены в списке только для того,
# чтобы валидатор не отбросил кэш-вердикты v8 при чтении из БД (downstream
# код всё равно проверяет pain_mapper_version и не использует устаревшие
# варианты). При новой генерации модель возвращает только 'personal'.
VALID_ANGLES = ("personal", "vacancy_focus", "pain_focus", "soft_pitch")


def _personalize_url(body: str, inn: str, package: str | None = None) -> str:
    """Добавить персонализированные параметры к ROI- и AUDIT-ссылкам.

    Каждый URL в теле получает 5 параметров:
    - `utm_inn` — привязка submission к лиду в БД.
    - `utm_source=ai_sdr` — для аналитики Tilda.
    - `type=<niche>` (v9.1) — Tilda-страница показывает блок вопросов
      под нишу (manufacturing/legal/wholesale/services).
    - `exp` и `sig` (v9.2, 2026-05-19) — HMAC-подпись. Webhook
      `/webhooks/audit-tilda` не принимает submission без валидной
      подписи. Секрет подписи живёт только на backend.

    v9.3 (2026-05-20): теперь в pitch две РАЗНЫЕ ссылки — ROI на корне
    landing'а (Шаг 1) и /audit (Шаг 2). Обе подписываются ОДНОЙ парой
    exp/sig (подпись по (inn, niche_type), TTL общий — клиент пройдёт
    оба шага в одной сессии).

    Тонкость: roi_calculator_url является строковым префиксом audit_url
    (https://x.ws и https://x.ws/audit). Наивный str.replace порождает
    re-entrancy: первая замена audit добавляет `?...&sig=...` после /audit;
    вторая замена roi затем находит свой префикс уже-заменённого audit-URL
    и снова туда вставляет suffix → получается битая ссылка вида
    `https://x.ws?sig=.../audit?sig=...`. Поэтому используем placeholder-
    замену: сначала меняем оба URL на уникальные плейсхолдеры, потом
    плейсхолдеры разворачиваем в финальные подписанные ссылки.

    Поведение:
    - Если `package` неизвестен → `type` НЕ добавляется, подпись пропускается
      (без type клиент попадёт на default-блок).
    - Если `audit_hmac_secret` не задан — sign() кидает RuntimeError; ловим
      и пропускаем подпись с warning'ом. Это сознательно: лучше ошибка
      на pilot-этапе, чем тихая публикация неподписанных ссылок.
    - Идемпотентно: если `utm_inn=` уже присутствует — body не меняется.
    """
    roi_url = settings.roi_calculator_url.strip()
    audit_url = settings.audit_url.strip()
    if not roi_url or not inn:
        return body
    if "utm_inn=" in body:
        return body
    if roi_url not in body and audit_url not in body:
        return body

    # Общий suffix — одна пара exp/sig для ROI и AUDIT, type из ниши.
    base_suffix = f"utm_inn={inn}&utm_source=ai_sdr"
    niche_type = PACKAGE_TO_TYPE.get(package or "")
    if niche_type:
        base_suffix += f"&type={niche_type}"
        try:
            exp, sig = sign_audit_url(inn, niche_type)
            base_suffix += f"&exp={exp}&sig={sig}"
        except RuntimeError as exc:
            logger.error(
                "Pain-Mapper: не подписал audit-URL для {} ({}): {}",
                inn, niche_type, exc,
            )

    def _personalize(url: str) -> str:
        sep = "&" if "?" in url else "?"
        return f"{url}{sep}{base_suffix}"

    def _shorten(full_url: str) -> str:
        """Заменить длинный подписанный URL на короткую /r/{slug}.

        Best-effort: если short-link создать не удалось (нет БД, нет
        api_base_url) — возвращаем оригинальный длинный URL. Письмо
        в любом случае рабочее, просто без сокращения.
        """
        api_base = (settings.api_base_url or "").rstrip("/")
        if not api_base:
            return full_url
        try:
            from backend.services.link_shortener import create_short_link

            slug = create_short_link(
                target_url=full_url,
                inn=inn,
                pain_mapper_version=PAIN_MAPPER_VERSION,
            )
            return f"{api_base}/r/{slug}"
        except Exception as exc:  # noqa: BLE001 — fallback на длинную ссылку
            logger.error(
                "link_shortener: не сократил URL для ИНН {}: {!r}. "
                "Fallback на длинный URL.",
                inn, exc,
            )
            return full_url

    # Placeholder-замена: используем непечатные маркеры, чтобы не пересечься
    # ни с body, ни с URL'ами. Audit заменяем первым (он суперстрока roi)
    # — после этого в body не остаётся ни одного исходного audit_url,
    # и замена roi уже не затронет ничего внутри audit-placeholder'а.
    PH_AUDIT = "\x00AUDIT_URL_PH\x00"
    PH_ROI = "\x00ROI_URL_PH\x00"
    if audit_url and audit_url in body and audit_url != roi_url:
        body = body.replace(audit_url, PH_AUDIT)
    if roi_url in body:
        body = body.replace(roi_url, PH_ROI)
    body = body.replace(PH_AUDIT, _shorten(_personalize(audit_url)))
    body = body.replace(PH_ROI, _shorten(_personalize(roi_url)))
    return body


def _decorate_body(body: str) -> str:
    """Постпроцессинг тела pitch.

    С v9 (2026-05-19) этот шаг no-op: LLM сама пишет подпись и закрывающую
    фразу по новой структуре (см. prompts.py), а штамп «ссылка прямая и
    безопасная» и лозунг «с заботой о вашем бизнесе» убраны.

    Функция оставлена для двух целей:
    1) Сохранить точку расширения, если в будущем понадобится снова
       единая постобработка (например, UTM-теги или дисклеймер 152-ФЗ).
    2) Не ломать вызовы _validate_variants — он вызывает эту функцию
       для каждого варианта и для кэшированных v8-вердиктов тоже.
    """
    return (body or "").strip()


def _validate_variants(
    raw: Any, inn: str, package: str | None = None,
) -> list[dict[str, str]]:
    """Нормализовать массив вариантов: только валидные углы, чистые строки.

    Тело каждого варианта проходит `_decorate_body` (с v9 no-op) и
    `_personalize_url` (вшивает `?utm_inn=<inn>&type=<niche>` в ROI-ссылку).
    Параметр `type` берётся из `package` через PACKAGE_TO_TYPE — нужен,
    чтобы Tilda показала клиенту вопросы своей ниши.
    """
    if not isinstance(raw, list):
        return []
    cleaned: list[dict[str, str]] = []
    seen_angles: set[str] = set()
    for v in raw:
        if not isinstance(v, dict):
            continue
        angle = v.get("angle")
        subject = (v.get("subject") or "").strip()
        body = (v.get("body") or "").strip()
        if angle not in VALID_ANGLES or not subject or not body:
            continue
        if angle in seen_angles:
            continue  # модель дала дубль угла — берём только первый
        seen_angles.add(angle)
        decorated = _decorate_body(body)
        cleaned.append({
            "angle": angle,
            "subject": subject,
            "body": _personalize_url(decorated, inn, package=package),
        })
    return cleaned


def _validate_verdict_payload(
    payload: dict[str, Any], inn: str, okved_main: str | None,
    name: str | None,
) -> dict[str, Any]:
    """Привести payload к ожидаемой схеме (с дефолтами вместо None-фолбэков).

    С v4: schema принимает `variants` — массив углов. Первый вариант кладём
    в pitch_subject/pitch_body для backwards-compat. Старые модели (без
    variants) тоже принимаются — тогда variants=[].

    С v9.5 (2026-05-21): поле `package` определяется ДЕТЕРМИНИРОВАННО по
    ОКВЭДу через `okved_to_package`, а не из LLM-ответа. Это defense-in-depth:
    даже если модель ослушалась инструкции в промпте и вернула не тот
    пакет (как было с ТЕХНОПРОФ — ОКВЭД 70.22, LLM выбрала Авто-Пилораму),
    мы перезаписываем package и type=<niche> в URL на корректные.
    """
    package = okved_to_package(okved_main, name, inn=inn)
    llm_package = payload.get("package")
    if llm_package and llm_package != package:
        logger.warning(
            "Pain-Mapper: LLM вернула package={!r} для ИНН {} (ОКВЭД {!r}), "
            "переписываю на детерминированный {!r}.",
            llm_package, inn, okved_main, package,
        )

    # package передаём в _validate_variants — оттуда в _personalize_url
    # подмешает &type=<niche> к Tilda-URL.
    variants = _validate_variants(payload.get("variants"), inn, package=package)

    # Для UI/API совместимости: первый вариант (vacancy_focus в идеале) →
    # в плоские pitch_subject/pitch_body. Старые поля от модели (если она
    # их вернула параллельно) используем как fallback при пустых variants.
    first_subject = variants[0]["subject"] if variants else (payload.get("pitch_subject") or None)
    first_body = variants[0]["body"] if variants else (payload.get("pitch_body") or None)

    return {
        "is_qualified": bool(payload.get("is_qualified", False)),
        "package": package,
        "pain": (payload.get("pain") or None),
        "pitch_subject": first_subject,
        "pitch_body": first_body,
        "rationale": (payload.get("rationale") or "no_rationale_returned"),
        "variants": variants,
    }


def _is_cache_fresh(
    cached: dict[str, Any] | None,
    current_fingerprint: str,
    ttl_days: int = CACHE_TTL_DAYS,
) -> bool:
    """True, если кэш актуален: тот же fingerprint, не старше TTL и без error.

    Ошибочные вердикты (LLM упал, JSON не распарсился) НЕ считаются валидным
    кэшем — иначе временный сбой провайдера блокирует пересчёт на 7 дней.
    """
    if not cached:
        return False
    if cached.get("error"):
        return False
    if cached.get("digital_fingerprint_hash") != current_fingerprint:
        return False
    # Bump PAIN_MAPPER_VERSION инвалидирует все вердикты предыдущей версии.
    # Иначе изменения в промпте/логике не отражаются на уже сохранённых лидах.
    if cached.get("pain_mapper_version") != PAIN_MAPPER_VERSION:
        return False
    verdict_at = cached.get("verdict_at")
    if not verdict_at:
        return False
    try:
        ts = datetime.fromisoformat(verdict_at)
    except ValueError:
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - ts) < timedelta(days=ttl_days)


def _below_threshold_verdict(
    fingerprint: str,
    score: int,
) -> PainVerdict:
    return PainVerdict(
        is_qualified=False,
        package=None,
        pain=None,
        pitch_subject=None,
        pitch_body=None,
        rationale=f"below_threshold: score={score} < {LLM_SKIP_THRESHOLD}",
        verdict_at=datetime.now(timezone.utc).isoformat(),
        digital_fingerprint_hash=fingerprint,
        model_used=None,
        score_at_verdict=score,
        weights_version=WEIGHTS_VERSION_V2,
        pain_mapper_version=PAIN_MAPPER_VERSION,
    )


def _enforce_qualification(verdict_payload: dict[str, Any], score: int) -> dict[str, Any]:
    """Жёсткое правило: score >= settings.qualify_score_threshold → is_qualified=true.

    Не доверяем модели — она может ошибиться. Если она сказала false при
    score >= порога — переопределяем. Если сказала true при score ниже —
    тоже переопределяем (вниз), чтобы воронка не сдвигала слабых лидов.
    """
    threshold = settings.qualify_score_threshold
    actual_qualified = score >= threshold
    if verdict_payload.get("is_qualified") != actual_qualified:
        verdict_payload["is_qualified"] = actual_qualified
        # Дополним rationale пометкой про override — для прозрачности в Inbox.
        old_rationale = verdict_payload.get("rationale") or ""
        verdict_payload["rationale"] = (
            f"{old_rationale} [code-override: is_qualified={actual_qualified} "
            f"by score={score} vs threshold={threshold}]"
        ).strip()
    return verdict_payload


# ---------------------------------------------------------------- core

async def map_pain(
    inn: str,
    relax_threshold: bool = False,
    use_cache: bool = True,
    stats: PainMapperStats | None = None,
) -> PainVerdict | None:
    """Прогнать Pain-Mapper для одного лида.

    Args:
        inn: ИНН лида (должен быть в стадии ENRICHED).
        relax_threshold: True — игнорировать порог 50 (демо-режим).
        use_cache: False — заставить пересчёт даже при свежем кэше.
        stats: если передан, обновляется атомарными прибавлениями.

    Returns:
        PainVerdict или None, если лид не найден / нет enrichment.
    """
    stats = stats or PainMapperStats()

    with SessionLocal() as session:
        lead = session.get(Lead, inn)
        if lead is None:
            logger.warning("Pain-Mapper: лид {} не найден", inn)
            return None
        if not lead.enrichment:
            logger.warning("Pain-Mapper: у лида {} нет enrichment, прогоните Researcher", inn)
            return None
        snapshot = {
            "inn": lead.inn,
            "name": lead.name,
            "okved_main": lead.okved_main,
            "revenue_rub": lead.revenue_rub,
            "employees": lead.employees,
            "fio_director": lead.fio_director,
            "features": dict(lead.features or {}),
            "enrichment": dict(lead.enrichment or {}),
        }

    fingerprint = snapshot["enrichment"].get("digital_fingerprint_hash") or ""
    cached_verdict = snapshot["enrichment"].get("pain_verdict")
    score_result = compute_score(snapshot["features"], weights_version=WEIGHTS_VERSION_V2)
    score = score_result.score

    stats.processed += 1

    # 1. Кэш
    if use_cache and _is_cache_fresh(cached_verdict, fingerprint):
        logger.info("Pain-Mapper: cache hit для {} ({})", inn, snapshot["name"])
        stats.cache_hits += 1
        verdict = PainVerdict(**{**cached_verdict, "cache_hit": True})
        return verdict

    # 2. Threshold (только в боевом режиме): не зовём LLM на совсем слабые лиды
    if not relax_threshold and score < LLM_SKIP_THRESHOLD:
        logger.info(
            "Pain-Mapper: {} ({}) ниже порога score={}<{} — LLM не зовём",
            inn, snapshot["name"], score, LLM_SKIP_THRESHOLD,
        )
        verdict = _below_threshold_verdict(fingerprint, score)
        stats.below_threshold += 1
        _persist_verdict(inn, verdict, set_qualified=False)
        return verdict

    # 3. LLM
    user_prompt = build_user_prompt(
        name=snapshot["name"],
        okved_main=snapshot["okved_main"],
        revenue_rub=snapshot["revenue_rub"],
        employees=snapshot["employees"],
        features=snapshot["features"],
        enrichment=snapshot["enrichment"],
        relax_threshold=relax_threshold,
        fio_director=snapshot["fio_director"],
    )

    stats.llm_calls += 1
    logger.info("Pain-Mapper: LLM для {} ({}), score={}", inn, snapshot["name"], score)
    raw = await llm_router.acomplete(
        prompt=user_prompt,
        task_type=LLM_TASK_TYPE,
        system_prompt=SYSTEM_PROMPT,
        temperature=LLM_TEMPERATURE,
        max_tokens=900,
    )

    # 4. Parse + validate
    if raw.startswith("Error: цепочка"):
        stats.errors += 1
        verdict = PainVerdict(
            is_qualified=False, package=None, pain=None, pitch_subject=None,
            pitch_body=None, rationale="llm_chain_exhausted",
            verdict_at=datetime.now(timezone.utc).isoformat(),
            digital_fingerprint_hash=fingerprint, model_used=None,
            score_at_verdict=score, weights_version=WEIGHTS_VERSION_V2,
            pain_mapper_version=PAIN_MAPPER_VERSION, error=raw,
        )
        _persist_verdict(inn, verdict, set_qualified=False)
        return verdict

    parsed = _parse_llm_json(raw)
    if parsed is None:
        stats.errors += 1
        logger.warning("Pain-Mapper: не смог распарсить JSON от LLM для {}\n---raw---\n{}", inn, raw[:500])
        verdict = PainVerdict(
            is_qualified=False, package=None, pain=None, pitch_subject=None,
            pitch_body=None, rationale="llm_returned_non_json",
            verdict_at=datetime.now(timezone.utc).isoformat(),
            digital_fingerprint_hash=fingerprint, model_used=LLM_TASK_TYPE,
            score_at_verdict=score, weights_version=WEIGHTS_VERSION_V2,
            pain_mapper_version=PAIN_MAPPER_VERSION, error="non_json",
        )
        _persist_verdict(inn, verdict, set_qualified=False)
        return verdict

    clean = _validate_verdict_payload(parsed, inn, snapshot["okved_main"], snapshot["name"])
    clean = _enforce_qualification(clean, score)
    verdict = PainVerdict(
        **clean,
        verdict_at=datetime.now(timezone.utc).isoformat(),
        digital_fingerprint_hash=fingerprint,
        model_used=LLM_TASK_TYPE,
        score_at_verdict=score,
        weights_version=WEIGHTS_VERSION_V2,
        pain_mapper_version=PAIN_MAPPER_VERSION,
    )
    if verdict.is_qualified:
        stats.qualified += 1

    _persist_verdict(inn, verdict, set_qualified=verdict.is_qualified)
    return verdict


def _persist_verdict(inn: str, verdict: PainVerdict, set_qualified: bool) -> None:
    """Сохранить pain_verdict в enrichment + (опц.) перевести stage=QUALIFIED.

    Используем PG-нативный JSONB-merge `||`, чтобы не перезаписать соседние
    ключи enrichment (http_probe, yandex_maps, ...).
    """
    from sqlalchemy import update

    payload_jsonb = json.dumps({"pain_verdict": verdict.to_dict()}, ensure_ascii=False)

    with SessionLocal() as session:
        stmt = (
            update(Lead)
            .where(Lead.inn == inn)
            .values(
                enrichment=Lead.enrichment.op("||")(payload_jsonb),
            )
        )
        if set_qualified:
            stmt = stmt.values(stage=LeadStage.QUALIFIED)
        session.execute(stmt)
        session.commit()


# ---------------------------------------------------------------- batch

async def run_top_n(
    n: int = DEFAULT_TOP_N,
    relax_threshold: bool = True,
    use_cache: bool = True,
    concurrency: int = DEFAULT_CONCURRENCY,
) -> tuple[PainMapperStats, list[PainVerdict]]:
    """Топ-N лидов в стадии ENRICHED по убыванию score → Pain-Mapper.

    relax_threshold по умолчанию True — это «демо-режим», который
    пользователь явно попросил. Для боевой воронки передавать False.
    """
    stats = PainMapperStats()

    with SessionLocal() as session:
        rows = session.execute(
            select(Lead).where(Lead.stage.in_((LeadStage.ENRICHED, LeadStage.QUALIFIED)))
        ).scalars().all()

    # Сортируем в Python (score не материализован в БД, см. scorer.py).
    scored = sorted(
        rows,
        key=lambda l: compute_score(
            l.features or {}, weights_version=l.weights_version
        ).score,
        reverse=True,
    )[:n]

    if not scored:
        logger.info("Pain-Mapper: нет ENRICHED-лидов, прогоните Researcher")
        return stats, []

    inns = [l.inn for l in scored]
    sem = asyncio.Semaphore(concurrency)
    verdicts: list[PainVerdict] = []

    async def _bounded(inn: str) -> None:
        async with sem:
            try:
                v = await map_pain(
                    inn,
                    relax_threshold=relax_threshold,
                    use_cache=use_cache,
                    stats=stats,
                )
                if v:
                    verdicts.append(v)
            except Exception:  # noqa: BLE001
                stats.errors += 1
                logger.exception("Pain-Mapper: ошибка на {}", inn)

    await asyncio.gather(*(_bounded(inn) for inn in inns))

    logger.info(
        "Pain-Mapper top-{} завершён: processed={} llm_calls={} cache={} qualified={} below={} errors={}",
        n, stats.processed, stats.llm_calls, stats.cache_hits,
        stats.qualified, stats.below_threshold, stats.errors,
    )
    return stats, verdicts


# ---------------------------------------------------------------- CLI

if __name__ == "__main__":
    """Запуск из CLI:

      python -m backend.agents.pain_mapper.runner            # top-5 ENRICHED, demo (relax_threshold=True)
      python -m backend.agents.pain_mapper.runner <ИНН>      # один лид, demo
      python -m backend.agents.pain_mapper.runner --strict   # top-5 с порогом 50 (боевой режим)
    """
    args = sys.argv[1:]
    strict = "--strict" in args
    args = [a for a in args if not a.startswith("--")]

    if args:
        inn = args[0]
        v = asyncio.run(map_pain(inn, relax_threshold=not strict))
        if v is None:
            sys.exit(1)
        print(json.dumps(v.to_dict(), ensure_ascii=False, indent=2))
    else:
        stats, verdicts = asyncio.run(
            run_top_n(n=DEFAULT_TOP_N, relax_threshold=not strict)
        )
        print(json.dumps(
            [v.to_dict() for v in verdicts],
            ensure_ascii=False, indent=2,
        ))
