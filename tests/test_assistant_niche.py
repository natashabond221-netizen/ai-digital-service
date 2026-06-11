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


from backend.agents.briefer import runner as briefer


def test_assistant_in_valid_niche_types():
    assert "assistant" in briefer.VALID_NICHE_TYPES


def test_dispatch_routes_assistant():
    """calculate_score с niche_type='assistant' → ветка assistant, пакет Авто-Помощник."""
    answers = {
        "qa1_routine_hours": "5+ часов",
        "qa2_main_routine": "отвечаю в трёх чатах одновременно",
        "qa3_channels": "мессенджеры; почта; звонки",
        "qa4_team_size": "4",
        "qa5_tools": "Excel",
    }
    result = briefer.calculate_score(answers, niche_type="assistant")
    assert result["recommended_package"] == "Авто-Помощник"
    assert result["score"] > 0
    assert result["urgency"] == "high"  # 5ч+ рутины


def test_assistant_low_signal_low_score():
    """Мало рутины + соло → низкий score, не созрел."""
    answers = {
        "qa1_routine_hours": "до 1 часа",
        "qa2_main_routine": "ничего особо",
        "qa3_channels": "почта",
        "qa4_team_size": "0",
        "qa5_tools": "CRM",
    }
    result = briefer.calculate_score(answers, niche_type="assistant")
    assert result["recommended_package"] == "Авто-Помощник"
    assert result["urgency"] == "low"


def test_assistant_free_text_not_scored():
    """qa2 (свободный текст) не влияет на числовой score — только в raw_answers."""
    base = {
        "qa1_routine_hours": "1–3 часа", "qa3_channels": "почта",
        "qa4_team_size": "2", "qa5_tools": "Excel",
    }
    r1 = briefer.calculate_score({**base, "qa2_main_routine": "короткий текст"}, niche_type="assistant")
    r2 = briefer.calculate_score({**base, "qa2_main_routine": "очень длинный текст про боль боль боль рутина"}, niche_type="assistant")
    assert r1["score"] == r2["score"]
    assert "qa2_main_routine" in r1["raw_answers"]


def test_assistant_bucket_4_5_hours_high_not_overcounted():
    """Корзина «4–5 часов» → high, но НЕ путается с «5+» (текст боли про 4–5)."""
    answers = {
        "qa1_routine_hours": "4–5 часов",
        "qa2_main_routine": "рутина",
        "qa3_channels": "почта",
        "qa4_team_size": "0",
        "qa5_tools": "CRM",
    }
    result = briefer.calculate_score(answers, niche_type="assistant")
    assert result["urgency"] == "high"
    assert any("4–5" in p for p in result["key_pains"])
    assert not any("5+" in p for p in result["key_pains"])
