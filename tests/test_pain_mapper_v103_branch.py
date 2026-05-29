"""Sprint 15: Pain-Mapper v10.3 -- site_summary v promtpe + branch-vetka.

Vetka 1 (normal lid, site_summary est'): promtp soderzhit blok
"РЕАЛЬНЫЙ БИЗНЕС С САЙТА" i niche-blok ostaetsya.
Vetka 2 (filial seti): vmesto niche-bloka -- branch-blok s prosb'oy
pereslat' v HQ. Standartnyy niche-blok DOLZHEN otsutstvovat'.
Vetka 3 (fail-soft, site_summary pust): blok "РЕАЛЬНЫЙ БИЗНЕС С САЙТА"
otsutstvuet, promtp rabotaet kak v10.2 v chasti niche-bloka.
Vetka 4 (evidence): tsitaty popadayut v promtp tol'ko esli ne pusty.
"""
from __future__ import annotations

from backend.agents.pain_mapper.prompts import build_user_prompt
from backend.agents.pain_mapper.runner import PAIN_MAPPER_VERSION


def test_pain_mapper_version_bumped_to_v103() -> None:
    """Sprint 15 bump dlya site_reality kontexta -- invalidiruet kesh pain_verdict."""
    assert PAIN_MAPPER_VERSION == "v10.3"


def _enrichment_with_reality(**overrides) -> dict:
    base = {
        "http_probe": {"site_alive": True},
        "site_reality": {
            "site_summary": "Юридическое сопровождение бизнеса, более 10 лет на рынке.",
            "network_type": "hq",
            "is_matched": True,
            "confidence": 0.85,
            "branch_of_name": None,
            "evidence": ["Юр. сопровождение бизнеса"],
            "skip_reason": None,
            "prompt_version": "v1.0",
        },
    }
    base["site_reality"].update(overrides)
    return base


def test_v103_normal_lead_with_site_summary_inserts_block() -> None:
    """site_summary present -> blok 'РЕАЛЬНЫЙ БИЗНЕС С САЙТА' v promtpe."""
    p = build_user_prompt(
        name="АО Юр-Эксперт",
        okved_main="69.10",
        revenue_rub=50_000_000,
        employees=20,
        features={"has_website": True},
        enrichment=_enrichment_with_reality(),
        relax_threshold=False,
        fio_director="Иванов Иван Иванович",
    )
    assert "РЕАЛЬНЫЙ БИЗНЕС С САЙТА" in p
    assert "Юридическое сопровождение бизнеса" in p
    # niche-blok ostaetsya (eto NE filial) -- esli LeadStage perevedet na site_reality_block,
    # to dolzhen prokontrolirovat' chto niche-blok est'
    assert "НИША АДРЕСАТА" in p


def test_v103_branch_office_replaces_niche_block() -> None:
    """is_branch_office=True -> branch-blok zameshchaet niche-blok."""
    enrichment = _enrichment_with_reality(
        network_type="branch",
        branch_of_name="ФИЕРА",
    )
    p = build_user_prompt(
        name='АО "ФИЕРА-ЕКБ"',
        okved_main="46.74",
        revenue_rub=200_000_000,
        employees=15,
        features={"has_website": True},
        enrichment=enrichment,
        relax_threshold=False,
        fio_director="Петров Петр Петрович",
    )
    # Branch-blok prisutstvuet
    assert "ФИЛИАЛ" in p.upper()  # case-insensitive na sluchay raznogo case'a
    assert "ФИЕРА" in p
    # Klyuchevye signaly branch-vetki: pereslat'/HQ/ne polnotsennyy pitch
    assert (
        "перешлите" in p.lower()
        or "переслать" in p.lower()
        or "коллегам" in p.lower()
        or "головн" in p.lower()
    )
    # Standartnyy niche-blok DOLZHEN otsutstvovat' -- zashchita ot regressii
    # esli if/else mutual-exclusion sluchayno slomayetsya pravkoy.
    assert "НИША АДРЕСАТА" not in p


def test_v103_fail_soft_when_no_site_reality_block() -> None:
    """Esli site_reality otsutstvuet v enrichment -- promtp = v10.2 (bez site-bloka)."""
    p = build_user_prompt(
        name="X",
        okved_main="69.10",
        revenue_rub=10_000_000,
        employees=5,
        features={"has_website": True},
        enrichment={"http_probe": {"site_alive": True}},  # bez site_reality
        relax_threshold=False,
        fio_director=None,
    )
    assert "РЕАЛЬНЫЙ БИЗНЕС С САЙТА" not in p
    assert "ФИЛИАЛ" not in p.upper()
    assert "НИША АДРЕСАТА" in p  # standartnyy niche-blok rabotaet


def test_v103_evidence_block_inserted_only_when_non_empty() -> None:
    """Tsitaty s sayta v promtpe -- tol'ko esli evidence != []."""
    # S evidence:
    p1 = build_user_prompt(
        name="X",
        okved_main="69.10",
        revenue_rub=10_000_000,
        employees=5,
        features={},
        enrichment=_enrichment_with_reality(),
        relax_threshold=False,
        fio_director=None,
    )
    assert "Цитаты с сайта" in p1 or "цитаты" in p1.lower()

    # Bez evidence (pustoy spisok):
    p2 = build_user_prompt(
        name="X",
        okved_main="69.10",
        revenue_rub=10_000_000,
        employees=5,
        features={},
        enrichment=_enrichment_with_reality(evidence=[]),
        relax_threshold=False,
        fio_director=None,
    )
    assert "Цитаты с сайта" not in p2
    # Pustoy spisok ne dolzhen renderitsya kak "Цитаты с сайта: -"
