"""_classify_trigger — приоритет clicked > opened > no_event."""
from __future__ import annotations

from datetime import datetime, timezone

from backend.agents.re_engagement.runner import _classify_trigger


def _ev(event_type: str) -> dict:
    return {"event_type": event_type, "event_at": datetime.now(timezone.utc)}


def test_no_events_returns_no_event() -> None:
    assert _classify_trigger([]) == "no_event"


def test_only_opened_returns_opened() -> None:
    assert _classify_trigger([_ev("opened")]) == "opened"


def test_only_clicked_returns_clicked() -> None:
    assert _classify_trigger([_ev("clicked")]) == "clicked"


def test_opened_and_clicked_returns_clicked() -> None:
    """Приоритет clicked > opened."""
    assert _classify_trigger([_ev("opened"), _ev("clicked")]) == "clicked"


def test_delivered_only_returns_no_event() -> None:
    """delivered ≠ интерес. opened/clicked — да, delivered — нет."""
    assert _classify_trigger([_ev("delivered")]) == "no_event"


def test_ignores_bounces_and_unsubscribed() -> None:
    """Эти лиды отсечены SQL-фильтром раньше, но _classify должен быть устойчив."""
    assert _classify_trigger([_ev("bounced"), _ev("unsubscribed")]) == "no_event"
