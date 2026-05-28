"""Contact-Finder orchestrator for Hunter (Sprint 14).

Chain (sequential, fail-soft, short-circuit on personal/executive):
  DaData emails -> 2GIS -> hh.ru (website) -> Perplexity -> http_probe(website)
No DB: takes lead data, returns ContactSearchResult. Hunter decides what to do
(DROP / DISCOVERED / LOW_CONTACT_QUALITY).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

from backend.agents.hunter.email_classifier import ClassifyAllResult, EmailClass, classify_all
from backend.sources import http_probe, llm_contact_search, two_gis
from backend.sources import hh_ru

_GOOD_ENOUGH = (EmailClass.PERSONAL, EmailClass.EXECUTIVE)


@dataclass
class ContactSearchResult:
    inn: str
    chosen_email: str | None = None
    chosen_class: EmailClass | None = None
    chosen_score: int = 0
    is_low_quality: bool = False
    is_public_provider: bool = False
    email_source: str | None = None
    website: str | None = None
    chosen_phone: str | None = None
    skip_reason: str | None = None
    elapsed_ms: int = 0
    sources_tried: list[str] = field(default_factory=list)
    sources_results: dict[str, Any] = field(default_factory=dict)
    email_classified: dict[str, list[str]] = field(default_factory=dict)

    def to_enrichment_dict(self) -> dict[str, Any]:
        return {
            "chosen_email_class": self.chosen_class.value if self.chosen_class else None,
            "chosen_email_score": self.chosen_score,
            "is_public_provider": self.is_public_provider,
            "email_source": self.email_source,
            "sources_tried": self.sources_tried,
            "sources_results": self.sources_results,
            "email_classified": self.email_classified,
        }


def _emails_from_dadata_raw(emails_raw: list) -> list[str]:
    out = []
    for e in emails_raw or []:
        v = e.get("value") if isinstance(e, dict) else e
        if v:
            out.append(v)
    return out


async def find_contacts(
    inn: str,
    name: str,
    okved: str | None,
    region_kladr: str | None,
    website_from_dadata: str | None,
    emails_from_dadata: list,
) -> ContactSearchResult:
    started = time.monotonic()
    res = ContactSearchResult(inn=inn)
    all_emails: list[str] = []
    # email -> источник, который первым его дал (для точной телеметрии email_source)
    email_source_map: dict[str, str] = {}
    website = website_from_dadata
    phone: str | None = None

    res.sources_tried.append("dadata")
    dd_emails = _emails_from_dadata_raw(emails_from_dadata)
    res.sources_results["dadata"] = {"website": website_from_dadata, "emails": dd_emails}
    _add_emails(all_emails, email_source_map, dd_emails, "dadata")
    if _try_finish(res, all_emails, email_source_map, website, phone, started=started):
        return res

    res.sources_tried.append("2gis")
    try:
        tg = await two_gis.lookup(inn, name, region_kladr)
        res.sources_results["2gis"] = tg.to_dict()
        if tg.inn_verified:
            _add_emails(all_emails, email_source_map, tg.emails, "2gis")
            website = website or tg.website
            phone = phone or (tg.phones[0] if tg.phones else None)
    except Exception:
        logger.exception("contact_finder: 2gis failed for {}", inn)
        res.sources_results["2gis"] = {"error": "exception"}
    if _try_finish(res, all_emails, email_source_map, website, phone, started=started):
        return res

    res.sources_tried.append("hh_ru")
    try:
        hh = await hh_ru.find_sales_vacancies(name=name)
        res.sources_results["hh_ru"] = {"website": hh.employer_site_url}
        website = website or hh.employer_site_url
    except Exception:
        logger.exception("contact_finder: hh.ru failed for {}", inn)
        res.sources_results["hh_ru"] = {"error": "exception"}

    if not website or not all_emails:
        res.sources_tried.append("perplexity")
        try:
            p = await llm_contact_search.search_contacts(inn, name, okved)
            res.sources_results["perplexity"] = p.to_dict()
            # Email берём ТОЛЬКО при found=True (страховка от тёзок: чужой email
            # из стороннего каталога мы получить не хотим). А вот website/phone —
            # даже при found=False/low: бывает, что Perplexity нашла сайт и
            # сверила ИНН на нём, но сама пометила confidence=low. http_probe
            # дальше сам подтвердит сайт и достанет с него email.
            if p.found and p.email:
                _add_emails(all_emails, email_source_map, [p.email], "perplexity")
            if p.website:
                website = website or p.website
            if p.phone:
                phone = phone or p.phone
        except Exception:
            logger.exception("contact_finder: perplexity failed for {}", inn)
            res.sources_results["perplexity"] = {"error": "exception"}
    else:
        res.sources_results["perplexity"] = {"skipped": True, "reason": "found_earlier"}
    if _try_finish(res, all_emails, email_source_map, website, phone, started=started):
        return res

    if website:
        res.sources_tried.append("http_probe")
        try:
            probe = await http_probe.probe(website)
            res.sources_results["http_probe"] = {"emails": probe.emails, "phones": probe.phones}
            _add_emails(all_emails, email_source_map, probe.emails, "http_probe")
            phone = phone or (probe.phones[0] if probe.phones else None)
        except Exception:
            logger.exception("contact_finder: http_probe failed for {}", inn)
            res.sources_results["http_probe"] = {"error": "exception"}

    res.website = website
    res.chosen_phone = phone
    _finalize(res, all_emails, email_source_map)
    if res.chosen_email is None:
        res.skip_reason = _skip_reason(website, all_emails)
    res.elapsed_ms = int((time.monotonic() - started) * 1000)
    return res


def _add_emails(
    all_emails: list[str],
    email_source_map: dict[str, str],
    emails: list[str],
    source: str,
) -> None:
    """Добавить email'ы в общий список, запомнив источник первого появления каждого."""
    for e in emails:
        all_emails.append(e)
        email_source_map.setdefault(e, source)


def _try_finish(
    res: ContactSearchResult,
    all_emails: list[str],
    email_source_map: dict[str, str],
    website: str | None,
    phone: str | None,
    started: float,
) -> bool:
    cls = classify_all(all_emails)
    if cls.chosen_email and cls.chosen_class in _GOOD_ENOUGH:
        res.website = website
        res.chosen_phone = phone
        _apply(res, cls, email_source_map)
        res.elapsed_ms = int((time.monotonic() - started) * 1000)
        return True
    return False


def _finalize(
    res: ContactSearchResult,
    all_emails: list[str],
    email_source_map: dict[str, str],
) -> None:
    cls = classify_all(all_emails)
    if cls.chosen_email:
        _apply(res, cls, email_source_map)


def _apply(
    res: ContactSearchResult,
    cls: ClassifyAllResult,
    email_source_map: dict[str, str],
) -> None:
    res.chosen_email = cls.chosen_email
    res.chosen_class = cls.chosen_class
    res.chosen_score = cls.chosen_score
    res.is_public_provider = cls.chosen_is_public_provider
    res.email_source = email_source_map.get(cls.chosen_email) if cls.chosen_email else None
    res.is_low_quality = (
        cls.chosen_class == EmailClass.ROLE_COLD
        or (cls.chosen_is_public_provider and cls.chosen_score < 80)
    )
    res.email_classified = {k.value: v for k, v in cls.classified.items() if v}


def _skip_reason(website: str | None, all_emails: list[str]) -> str:
    if not website:
        return "no_website"
    if not all_emails:
        return "no_emails_on_site"
    return "all_channels_dry"
