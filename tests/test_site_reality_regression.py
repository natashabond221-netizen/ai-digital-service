"""
REGRESSION: ТЕСТ НА СЕМАНТИЧЕСКОЕ СООТВЕТСТВИЕ ОКВЭД 70.22 → НИША LEGAL.

Защищает от случайной поломки логики «семантика > коды» при изменении
промпта Reality Check, парсера, или final_stage_decision. См. Sprint 15
spec §1 «Критерии успеха» и §9.3.

Сценарий: лид с ОКВЭД 70.22 («консультирование по вопросам коммерческой
деятельности и управления») — но на сайте написано «юридические услуги
для бизнеса». При niche=legal в Hunter-кампании этот лид ДОЛЖЕН пройти
как DISCOVERED, а не попасть в REALITY_CHECK_FAILED. Семантика > коды.

ЭТОТ ТЕСТ НЕ УДАЛЯЕТСЯ при будущих рефакторингах Sprint 15+.
"""
from __future__ import annotations

from backend.agents.hunter.contact_finder import ContactSearchResult
from backend.agents.hunter.email_classifier import EmailClass
from backend.agents.hunter.runner import final_stage_decision
from backend.agents.site_reality.parser import parse_response
from backend.db.models import LeadStage


# Тестовый «ответ Perplexity» для компании с ОКВЭД 70.22, чей сайт
# про юр.услуги. is_matched=True (соответствует нише legal), confidence
# высокий — модель уверена в семантическом соответствии.
PERPLEXITY_RESPONSE_70_22_LEGAL = (
    '{"site_summary": "Юридическое сопровождение бизнеса: договоры, споры с ФНС,'
    ' представительство в судах. Более 10 лет на рынке.",'
    ' "network_type": "hq", "branch_of_name": null,'
    ' "is_matched": true, "confidence": 0.85,'
    ' "evidence": ["Юридическое сопровождение бизнеса"]}'
)


def test_regression_70_22_with_legal_site_goes_to_discovered() -> None:
    # 1. Parser pravil'no chitaet otvet Perplexity.
    reality = parse_response(
        PERPLEXITY_RESPONSE_70_22_LEGAL,
        inn="7707083893",
        elapsed_ms=500,
        prompt_version="v1.0",
    )
    assert reality.skip_reason is None
    assert reality.is_matched is True
    assert reality.confidence == 0.85

    # 2. final_stage_decision otpravlyaet lid v DISCOVERED, NE v REALITY_CHECK_FAILED.
    contact = ContactSearchResult(
        inn="7707083893",
        chosen_email="director@urexpert.example",
        chosen_class=EmailClass.PERSONAL,
        chosen_score=80,
        is_low_quality=False,
        is_public_provider=False,
        email_source="dadata",
        website="https://urexpert.example",
    )
    stage = final_stage_decision(contact, reality)
    assert stage == LeadStage.DISCOVERED, (
        "REGRESSION: lid s OKVED 70.22 i sajtom pro yur.uslugi pri niche=legal "
        "DOLZHEN byt' DISCOVERED. Esli etot test upal -- semantika i kody "
        "perepustalis' v promtpe ili decision-loop. Sm. spec Sprint 15 §1."
    )
