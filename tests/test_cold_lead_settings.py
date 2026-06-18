from backend.core.settings import settings


def test_cold_lead_settings_defaults():
    assert settings.cold_lead_dedup_window_seconds == 120
    assert settings.cold_lead_rate_limit_per_min == 5
    assert settings.cold_lead_notify_email == "m.gorbunov@aidigitalservice.ru"
