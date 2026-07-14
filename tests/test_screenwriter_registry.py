"""Тесты реестра режимов Сценариста."""
import pytest

from backend.agents.content.factory.mode_registry import MODES, get_mode, ScriptMode


def test_all_six_modes_present():
    assert set(MODES) == {
        "sales_reels", "ad_custom", "music_clip", "promo", "cartoon", "short_film"
    }


def test_sales_reels_uses_icp_pain():
    m = get_mode("sales_reels")
    assert m.pain_source == "icp"
    assert m.default_aspect == "9:16"
    assert m.has_dialogue is True


def test_music_clip_no_dialogue_no_pain():
    m = get_mode("music_clip")
    assert m.pain_source == "none"
    assert m.has_dialogue is False


def test_get_mode_unknown_raises_valueerror_listing_valid():
    with pytest.raises(ValueError) as e:
        get_mode("tiktok_dance")
    assert "sales_reels" in str(e.value)


def test_sales_reels_formula_is_monolog():
    formula = get_mode("sales_reels").formula
    assert "рассказчик" in formula.lower() or "монолог" in formula.lower()
    assert "боль" in formula.lower()


def test_sales_reels_has_dialogue_unchanged():
    # has_dialogue НЕ трогаем (не читается потребителями; music_clip=False реально без речи)
    assert get_mode("sales_reels").has_dialogue is True
