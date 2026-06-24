"""Состояние графа AI-Консультанта."""
from __future__ import annotations

from typing import TypedDict

from backend.agents.consultant.config import TenantConfig


class ConsultantState(TypedDict):
    session_id: str
    tenant_id: str
    messages: list[dict]          # [{"role": "user"/"assistant", "content": str}]
    returning_summary: str | None
    user_msg: str
    intent: str
    reply: str
    is_hot_lead: bool
    guard_verdict: str
    lead_id: str | None
    cfg: TenantConfig
    message_count: int
