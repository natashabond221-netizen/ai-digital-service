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


# ============================================================
# Task 6.5 (блокер доставки): webhook whitelist пропускает "assistant"
# Без этого фикса анкета ?type=assistant обнуляется (niche_type=None) →
# уходит в wholesale-скоринг минуя нашу ветку, а Audit-webhook даёт 403.
# ============================================================


def _make_roi_data_assistant() -> dict:
    return {"inn": "1234567890", "type": "assistant", "submitted_at": "2026-06-11T10:00:00+00:00"}


def _make_audit_data_assistant() -> dict:
    return {"utm_inn": "1234567890", "type": "assistant", "submitted_at": "2026-06-11T10:00:00+00:00"}


def test_extract_submission_assistant_not_nulled():
    """ROI-webhook: niche_type='assistant' остаётся 'assistant', не None."""
    from backend.api.webhooks import _extract_submission

    result = _extract_submission(_make_roi_data_assistant())
    assert result["niche_type"] == "assistant"


def test_extract_audit_submission_assistant_not_nulled():
    """Audit-webhook: niche_type='assistant' остаётся 'assistant' (иначе 403)."""
    from backend.api.webhooks import _extract_audit_submission

    _inn, _submitted_at, _raw, niche_type = _extract_audit_submission(_make_audit_data_assistant())
    assert niche_type == "assistant"


def test_whitelist_synced_with_valid_niche_types():
    """Регресс-страховка: whitelist в webhooks больше не хардкод — он берёт
    типы из briefer.VALID_NICHE_TYPES, поэтому новые ниши подхватываются сами."""
    from backend.agents.briefer.runner import VALID_NICHE_TYPES
    from backend.api.webhooks import _extract_submission

    for niche in VALID_NICHE_TYPES:
        result = _extract_submission({"inn": "1234567890", "type": niche})
        assert result["niche_type"] == niche, f"Ниша {niche!r} занулилась — whitelist рассинхронён"


# ============================================================
# Task 7: PackageName Literal содержит все 7 пакетов
# (заодно синхрон отставших Авто-Селлер/Авто-Бухгалтер — schema.py отстал от main)
# ============================================================


def test_package_name_literal_has_all_seven():
    import typing
    from backend.agents.sow_architect.schema import PackageName

    allowed = set(typing.get_args(PackageName))
    assert allowed == {
        "Авто-Сейлз", "Авто-Юрист", "Авто-Сервис", "Авто-Пилорама",
        "Авто-Селлер", "Авто-Бухгалтер", "Авто-Помощник",
    }


# ============================================================
# Task 8: pricing.yaml содержит пакет Авто-Помощник (двухступенчатый)
# ============================================================


def test_pricing_has_assistant():
    from pathlib import Path

    import yaml

    cfg = yaml.safe_load(Path("backend/config/pricing.yaml").read_text(encoding="utf-8"))
    pkgs = cfg["packages"]
    assert "Авто-Помощник" in pkgs
    p = pkgs["Авто-Помощник"]
    assert p["base_price"] == 50000  # цена входа (land-ступень)
    blob = (p.get("short_description", "") + p.get("description", "")).lower()
    assert "помощник" in blob
