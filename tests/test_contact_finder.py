import asyncio
from unittest.mock import AsyncMock, patch

from backend.agents.hunter.contact_finder import find_contacts, ContactSearchResult
from backend.sources.two_gis import TwoGisResult
from backend.sources.hh_ru import HhRuResult
from backend.sources.http_probe import HttpProbeResult
from backend.agents.hunter.email_classifier import EmailClass


def _now():
    return "2026-05-27T00:00:00+00:00"


def _empty_perplexity():
    from backend.sources.llm_contact_search import ContactSearchResult as PResult
    return PResult(inn="x", name="x", found=False)


def test_email_from_dadata_short_circuits():
    res = asyncio.run(find_contacts(
        inn="6600000001", name="OOO Romashka", okved="31.0",
        region_kladr="6600000000000", website_from_dadata=None,
        emails_from_dadata=["s.ivanov@romashka.ru"]))
    assert res.chosen_email == "s.ivanov@romashka.ru"
    assert res.is_low_quality is False
    assert res.email_source == "dadata"


def test_email_from_2gis():
    tg = TwoGisResult(fetched_at=_now(), found=True, inn_verified=True,
                      website="https://romashka.ru", emails=["petrov@romashka.ru"])
    with patch("backend.agents.hunter.contact_finder.two_gis.lookup",
               new=AsyncMock(return_value=tg)):
        res = asyncio.run(find_contacts(
            inn="6600000001", name="OOO Romashka", okved="31.0",
            region_kladr="6600000000000", website_from_dadata=None,
            emails_from_dadata=[]))
    assert res.chosen_email == "petrov@romashka.ru"
    assert res.email_source == "2gis"
    assert res.website == "https://romashka.ru"


def test_info_email_marked_low_quality():
    tg = TwoGisResult(fetched_at=_now(), found=True, inn_verified=True,
                      website="https://x.ru", emails=["info@x.ru"])
    with patch("backend.agents.hunter.contact_finder.two_gis.lookup",
               new=AsyncMock(return_value=tg)):
        res = asyncio.run(find_contacts(
            inn="6600000002", name="OOO Iks", okved="31.0",
            region_kladr="6600000000000", website_from_dadata=None,
            emails_from_dadata=[]))
    assert res.chosen_email == "info@x.ru"
    assert res.is_low_quality is True


def test_all_channels_dry_returns_none():
    tg = TwoGisResult(fetched_at=_now(), found=False)
    hh = HhRuResult(fetched_at=_now())
    probe = HttpProbeResult(fetched_at=_now(), base_url="")
    with patch("backend.agents.hunter.contact_finder.two_gis.lookup", new=AsyncMock(return_value=tg)), \
         patch("backend.agents.hunter.contact_finder.hh_ru.find_sales_vacancies", new=AsyncMock(return_value=hh)), \
         patch("backend.agents.hunter.contact_finder.llm_contact_search.search_contacts", new=AsyncMock(return_value=_empty_perplexity())), \
         patch("backend.agents.hunter.contact_finder.http_probe.probe", new=AsyncMock(return_value=probe)):
        res = asyncio.run(find_contacts(
            inn="6600000003", name="OOO Pusto", okved="31.0",
            region_kladr="6600000000000", website_from_dadata=None,
            emails_from_dadata=[]))
    assert res.chosen_email is None
    assert res.skip_reason in ("all_channels_dry", "no_website", "no_emails_on_site")


def test_role_cold_email_source_not_overwritten_by_http_probe():
    # 2ГИС дал info@ (role_cold, не short-circuit), http_probe пуст.
    # email_source должен остаться "2gis", а НЕ "http_probe".
    tg = TwoGisResult(fetched_at=_now(), found=True, inn_verified=True,
                      website="https://x.ru", emails=["info@x.ru"])
    hh = HhRuResult(fetched_at=_now())
    probe = HttpProbeResult(fetched_at=_now(), base_url="https://x.ru", emails=[])
    with patch("backend.agents.hunter.contact_finder.two_gis.lookup", new=AsyncMock(return_value=tg)), \
         patch("backend.agents.hunter.contact_finder.hh_ru.find_sales_vacancies", new=AsyncMock(return_value=hh)), \
         patch("backend.agents.hunter.contact_finder.http_probe.probe", new=AsyncMock(return_value=probe)):
        res = asyncio.run(find_contacts(
            inn="6600000005", name="OOO Iks", okved="31.0",
            region_kladr="6600000000000", website_from_dadata=None,
            emails_from_dadata=[]))
    assert res.chosen_email == "info@x.ru"
    assert res.email_source == "2gis"


def test_two_gis_exception_is_fail_soft():
    hh = HhRuResult(fetched_at=_now())
    probe = HttpProbeResult(fetched_at=_now(), base_url="")
    with patch("backend.agents.hunter.contact_finder.two_gis.lookup",
               new=AsyncMock(side_effect=RuntimeError("boom"))), \
         patch("backend.agents.hunter.contact_finder.hh_ru.find_sales_vacancies", new=AsyncMock(return_value=hh)), \
         patch("backend.agents.hunter.contact_finder.llm_contact_search.search_contacts", new=AsyncMock(return_value=_empty_perplexity())), \
         patch("backend.agents.hunter.contact_finder.http_probe.probe", new=AsyncMock(return_value=probe)):
        res = asyncio.run(find_contacts(
            inn="6600000006", name="OOO Krash", okved="31.0",
            region_kladr="6600000000000", website_from_dadata=None,
            emails_from_dadata=[]))
    assert res.sources_results["2gis"] == {"error": "exception"}
    assert res.chosen_email is None


def test_perplexity_skipped_when_dadata_has_website_and_email():
    # DaData дал website И role_cold email -> short-circuit не сработает (role_cold),
    # но дойдя до Perplexity-ветки: website есть И emails есть -> skip.
    with patch("backend.agents.hunter.contact_finder.two_gis.lookup",
               new=AsyncMock(return_value=TwoGisResult(fetched_at=_now(), found=False))), \
         patch("backend.agents.hunter.contact_finder.hh_ru.find_sales_vacancies",
               new=AsyncMock(return_value=HhRuResult(fetched_at=_now()))), \
         patch("backend.agents.hunter.contact_finder.http_probe.probe",
               new=AsyncMock(return_value=HttpProbeResult(fetched_at=_now(), base_url="https://x.ru", emails=[]))):
        res = asyncio.run(find_contacts(
            inn="6600000007", name="OOO Iks", okved="31.0",
            region_kladr="6600000000000", website_from_dadata="https://x.ru",
            emails_from_dadata=["info@x.ru"]))
    assert res.sources_results["perplexity"] == {"skipped": True, "reason": "found_earlier"}


def test_email_classified_in_enrichment():
    tg = TwoGisResult(fetched_at=_now(), found=True, inn_verified=True,
                      website="https://x.ru", emails=["info@x.ru", "s.ivanov@x.ru"])
    with patch("backend.agents.hunter.contact_finder.two_gis.lookup",
               new=AsyncMock(return_value=tg)):
        res = asyncio.run(find_contacts(
            inn="6600000010", name="OOO X", okved="31.0",
            region_kladr="6600000000000", website_from_dadata=None,
            emails_from_dadata=[]))
    blob = res.to_enrichment_dict()
    assert "email_classified" in blob
    classified = blob["email_classified"]
    assert "s.ivanov@x.ru" in classified.get("personal", [])
    assert "info@x.ru" in classified.get("role_cold", [])


def test_perplexity_low_confidence_website_still_used():
    # Кейс ГНИВЦ (реальный e2e 2026-05-28): Perplexity нашла сайт и сверила
    # ИНН на нём, но сама пометила found=False/confidence=low. Раньше мы
    # выбрасывали website, теперь — берём (email при found=False всё равно
    # не берём, страховка от тёзок). http_probe потом достанет email с сайта.
    from backend.sources.llm_contact_search import ContactSearchResult as PResult
    p_low = PResult(
        inn="7733284010", name="ГНИВЦ",
        found=False, confidence="low",
        website="https://www.gnivc.ru", phone="+74959130700",
        email="leaked@otheroffice.ru",  # email при found=False — игнорируем
    )
    probe = HttpProbeResult(
        fetched_at=_now(), base_url="https://www.gnivc.ru",
        emails=["press@gnivc.ru"],
    )
    with patch("backend.agents.hunter.contact_finder.two_gis.lookup",
               new=AsyncMock(return_value=TwoGisResult(fetched_at=_now(), found=False))), \
         patch("backend.agents.hunter.contact_finder.hh_ru.find_sales_vacancies",
               new=AsyncMock(return_value=HhRuResult(fetched_at=_now()))), \
         patch("backend.agents.hunter.contact_finder.llm_contact_search.search_contacts",
               new=AsyncMock(return_value=p_low)), \
         patch("backend.agents.hunter.contact_finder.http_probe.probe",
               new=AsyncMock(return_value=probe)):
        res = asyncio.run(find_contacts(
            inn="7733284010", name="ГНИВЦ", okved="62.09",
            region_kladr="7700000000000", website_from_dadata=None,
            emails_from_dadata=[]))
    # website взяли от Perplexity, http_probe запустился и достал email
    assert res.website == "https://www.gnivc.ru"
    assert res.chosen_email == "press@gnivc.ru"
    assert res.email_source == "http_probe"
    # email из Perplexity при found=False НЕ должен попасть в результат
    assert "leaked@otheroffice.ru" not in (res.email_classified.get("personal") or [])


def test_http_probe_used_when_website_found():
    tg = TwoGisResult(fetched_at=_now(), found=True, inn_verified=True,
                      website="https://probe-me.ru", emails=[])
    hh = HhRuResult(fetched_at=_now())
    probe = HttpProbeResult(fetched_at=_now(), base_url="https://probe-me.ru",
                            emails=["a.sidorov@probe-me.ru"])
    with patch("backend.agents.hunter.contact_finder.two_gis.lookup", new=AsyncMock(return_value=tg)), \
         patch("backend.agents.hunter.contact_finder.hh_ru.find_sales_vacancies", new=AsyncMock(return_value=hh)), \
         patch("backend.agents.hunter.contact_finder.http_probe.probe", new=AsyncMock(return_value=probe)):
        res = asyncio.run(find_contacts(
            inn="6600000004", name="OOO Proba", okved="31.0",
            region_kladr="6600000000000", website_from_dadata=None,
            emails_from_dadata=[]))
    assert res.chosen_email == "a.sidorov@probe-me.ru"
    assert res.email_source == "http_probe"
