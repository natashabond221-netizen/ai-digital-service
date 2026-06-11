"""Тесты ниши «Авто-Помощник» (горизонтальный fallback, тип assistant)."""
from backend.agents.pain_mapper import prompts


def test_package_to_type_assistant():
    assert prompts.PACKAGE_TO_TYPE["Авто-Помощник"] == "assistant"


def test_niche_intro_has_assistant():
    assert "Авто-Помощник" in prompts.NICHE_INTRO
    assert "помощник" in prompts.NICHE_INTRO["Авто-Помощник"].lower()


def test_niche_questions_assistant_has_five():
    qs = prompts.NICHE_QUESTIONS["assistant"]
    assert len(qs) == 5
    keys = [k for k, _ in qs]
    assert keys == [
        "qa1_routine_hours",
        "qa2_main_routine",
        "qa3_channels",
        "qa4_team_size",
        "qa5_tools",
    ]


def test_pain_hint_and_desc_present():
    assert "Авто-Помощник" in prompts.NICHE_PAIN_HINT
    assert "Авто-Помощник" in prompts.NICHE_PRODUCT_DESC


def test_no_whatsapp_in_accountant_pain_hint():
    """WhatsApp вычищен из Авто-Бухгалтера (Meta запрещена в РФ)."""
    assert "whatsapp" not in prompts.NICHE_PAIN_HINT["Авто-Бухгалтер"].lower()


def test_no_whatsapp_in_assistant_content():
    for text in (
        prompts.NICHE_PAIN_HINT["Авто-Помощник"],
        prompts.NICHE_PRODUCT_DESC["Авто-Помощник"],
        prompts.NICHE_INTRO["Авто-Помощник"],
    ):
        assert "whatsapp" not in text.lower()
