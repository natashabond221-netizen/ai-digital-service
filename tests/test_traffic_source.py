from backend.services.traffic_source import normalize_source


def test_empty_utm_is_site():
    assert normalize_source({}) == "site"
    assert normalize_source({"utm_source": ""}) == "site"


def test_known_channels_canon():
    assert normalize_source({"utm_source": "ai_sdr"}) == "email"
    assert normalize_source({"utm_source": "tiktok"}) == "tiktok"
    assert normalize_source({"utm_source": "instagram"}) == "instagram"
    assert normalize_source({"utm_source": "vk"}) == "vk"
    assert normalize_source({"utm_source": "site"}) == "site"
    assert normalize_source({"utm_source": "direct"}) == "site"


def test_case_insensitive():
    assert normalize_source({"utm_source": "TikTok"}) == "tiktok"
    assert normalize_source({"utm_source": "AI_SDR"}) == "email"


def test_unknown_source_kept_raw():
    assert normalize_source({"utm_source": "telegram_ads"}) == "telegram_ads"


def test_roi_redirect_inherits_fallback():
    assert normalize_source(
        {"utm_source": "roi_redirect"},
        fallback_utm={"utm_source": "ai_sdr"},
    ) == "email"


def test_roi_redirect_without_fallback_is_site():
    assert normalize_source({"utm_source": "roi_redirect"}) == "site"
    assert normalize_source(
        {"utm_source": "roi_redirect"}, fallback_utm={},
    ) == "site"
