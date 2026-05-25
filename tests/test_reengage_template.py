"""Re-engagement template — smoke. Логика будет в Task 3."""
from __future__ import annotations


def test_module_imports() -> None:
    from backend.agents.re_engagement import templates
    assert templates.REENGAGEMENT_VERSION == "v1"


def test_new_settings_defaults() -> None:
    from backend.core.settings import settings
    assert settings.unisender_webhook_header_name == "X-Sender-Signature"
    assert settings.reengagement_enabled is False
    assert settings.reengagement_hourly_limit == 50
