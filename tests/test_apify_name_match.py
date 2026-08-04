"""Task 1 spec §5.3 — normalizatsiya nazvaniy + fazzi-matching + pravilo seti.

V proekte gotovoy funktsii sravneniya nazvaniy NET (audit B4), pishem s nulya.
Zavisimost' — difflib iz stdlib.
"""
from __future__ import annotations

from backend.sources.name_match import (
    Candidate,
    MatchOutcome,
    match_candidates,
    normalize_company_name,
    similarity,
)


# ---------------------------------------------------------------- normalize

def test_normalize_strips_opf_and_quotes():
    assert normalize_company_name('ООО "Фиера"') == "фиера"
    assert normalize_company_name("ОАО «Лимонцев и Партнёры»") == "лимонцев и партнёры"
    assert normalize_company_name("ИП Иванов И.И.") == "иванов и.и."


def test_normalize_collapses_spaces_and_case():
    assert normalize_company_name("  АО   ПРАВОВОЕ   агентство  ") == "правовое агентство"


def test_normalize_strips_bracket_tail():
    assert normalize_company_name("ООО Адвайс (юридические услуги)") == "адвайс"


def test_normalize_handles_opf_only_name():
    """Nazvanie iz odnoy OPF ne dolzhno schlopnut'sya v pustuyu stroku."""
    assert normalize_company_name("ООО") == "ооо"


def test_normalize_empty():
    assert normalize_company_name("") == ""
    assert normalize_company_name(None) == ""


def test_similarity_identical_and_different():
    assert similarity("фиера", "фиера") == 1.0
    assert similarity("фиера", "фиерра") >= 0.85
    assert similarity("фиера", "рога и копыта") < 0.5


# ---------------------------------------------------------------- matching

def _c(**kw) -> Candidate:
    base = dict(name="ООО Фиера", inn=None, city="Пермь", address="ул. Ленина, 1")
    base.update(kw)
    return Candidate(**base)


def test_inn_exact_wins():
    out = match_candidates(
        target_name="ООО Ромашка",  # nazvanie ne sovpadaet vovse
        target_city="Пермь",
        target_inn="5902000001",
        target_address=None,
        candidates=[_c(name="ООО Фиера", inn="5902000001")],
    )
    assert out.matched is True
    assert out.score == 1.0
    assert out.match_reason == "inn_exact"


def test_name_and_city_exact_accepted():
    out = match_candidates(
        target_name='ООО "Фиера"',
        target_city="Пермь",
        target_inn="5902000001",
        target_address=None,
        candidates=[_c(name="Фиера", inn=None, city="Пермь")],
    )
    assert out.matched is True
    assert out.score == 0.8
    assert out.match_reason == "name_city"


def test_city_mismatch_rejected():
    out = match_candidates(
        target_name="ООО Фиера",
        target_city="Пермь",
        target_inn="5902000001",
        target_address=None,
        candidates=[_c(name="ООО Фиера", inn=None, city="Москва")],
    )
    assert out.matched is False
    assert out.score < 0.8


def test_fuzzy_needs_address_hint():
    """similarity >= 0.85 + gorod bez podskazki adresa — nedostatochno."""
    out = match_candidates(
        target_name="ООО Фиера",
        target_city="Пермь",
        target_inn="5902000001",
        target_address=None,
        candidates=[_c(name="ООО Фиерра", inn=None)],
    )
    assert out.matched is False

    out2 = match_candidates(
        target_name="ООО Фиера",
        target_city="Пермь",
        target_inn="5902000001",
        target_address="г Пермь, ул Ленина, д 1",
        candidates=[_c(name="ООО Фиерра", inn=None, address="ул. Ленина, 1")],
    )
    assert out2.matched is True
    assert out2.match_reason == "name_city"


def test_network_rule_rejects_branch_in_same_city():
    """Realnyy intsident «ФИЕРА»: filial toy zhe seti v tom zhe gorode.

    Dva kandidata s odinakovym normalizovannym nazvaniem i bez podtverzhdyonnogo
    INN — otboy, a ne vybor luchshego.
    """
    out = match_candidates(
        target_name='ООО "Фиера"',
        target_city="Пермь",
        target_inn="5902000001",
        target_address=None,
        candidates=[
            _c(name='ООО "Фиера"', inn=None, address="ул. Ленина, 1"),
            _c(name="Фиера", inn=None, address="ул. Мира, 55"),
        ],
    )
    assert out.matched is False
    assert out.match_reason == "rejected_network"


def test_network_rule_does_not_block_confirmed_inn():
    """Esli INN podtverzhdyon — set' ne pomeha, my tochno znaem, kto nash."""
    out = match_candidates(
        target_name='ООО "Фиера"',
        target_city="Пермь",
        target_inn="5902000001",
        target_address=None,
        candidates=[
            _c(name='ООО "Фиера"', inn="5902000001"),
            _c(name="Фиера", inn="5902000099"),
        ],
    )
    assert out.matched is True
    assert out.match_reason == "inn_exact"


def test_no_candidates_not_found():
    out = match_candidates(
        target_name="ООО Фиера",
        target_city="Пермь",
        target_inn="5902000001",
        target_address=None,
        candidates=[],
    )
    assert isinstance(out, MatchOutcome)
    assert out.matched is False
    assert out.match_reason == "not_found"
    assert out.candidate is None


def test_matched_candidate_returned():
    winner = _c(name="Фиера", inn="5902000001")
    out = match_candidates(
        target_name="ООО Фиера",
        target_city="Пермь",
        target_inn="5902000001",
        target_address=None,
        candidates=[_c(name="Ромашка", inn=None), winner],
    )
    assert out.candidate is winner


def test_missing_city_uses_stricter_rule():
    """Bez goroda (batch bez locationQuery) prinimaem tol'ko po INN."""
    out = match_candidates(
        target_name="ООО Фиера",
        target_city=None,
        target_inn="5902000001",
        target_address=None,
        candidates=[_c(name="ООО Фиера", inn=None, city=None)],
    )
    assert out.matched is False
