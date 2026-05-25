"""Re-engagement cron-agent — Sprint 12.

Раз в час: SELECT кандидатов в окне 48-72ч → render_followup →
safe_send_email → пометка enrichment.reengagement_log.

Запуск:
    python -m backend.agents.re_engagement.runner             # один тик
    python -m backend.agents.re_engagement.runner --dry-run   # без отправки

См. docs/superpowers/specs/2026-05-25-re-engagement-agent-design.md.
"""
from __future__ import annotations

from typing import Iterable, Literal

# Допустимые значения trigger_event, которые мы кладём в
# enrichment.reengagement_log.trigger_event для последующей аналитики.
TriggerEvent = Literal["opened", "clicked", "no_event"]


def _classify_trigger(events: Iterable[dict]) -> TriggerEvent:
    """Возвращает trigger_event для записи в reengagement_log.

    ЭТА ФУНКЦИЯ НЕ ВЛИЯЕТ НА РЕШЕНИЕ "ДОЖИМАТЬ ИЛИ НЕТ" — это решает
    SQL-фильтр в _select_candidates. _classify_trigger используется
    только для телеметрии.

    Приоритет: clicked > opened > no_event. delivered/bounced/etc игнорим.
    """
    seen_opened = False
    for ev in events:
        if ev.get("event_type") == "clicked":
            return "clicked"
        if ev.get("event_type") == "opened":
            seen_opened = True
    return "opened" if seen_opened else "no_event"
