from __future__ import annotations

import asyncio


class _FakeRouter:
    async def acomplete(self, **kw):
        return "Расскажу про Авто-Сервис: держим клиента в курсе статуса."


def test_run_turn_product():
    from backend.agents.consultant.graph import run_turn
    out = asyncio.run(run_turn(
        session_id="s", tenant_id="ai_digital_service",
        user_msg="Что умеет Авто-Сервис?", messages=[], returning_summary=None,
        lead_id=None, message_count=0, router=_FakeRouter(),
    ))
    assert "Авто-Сервис" in out["reply"]
    assert out["intent"] == "product"
    assert out["is_hot_lead"] is False


def test_run_turn_hot_lead():
    from backend.agents.consultant.graph import run_turn
    out = asyncio.run(run_turn(
        session_id="s", tenant_id="ai_digital_service",
        user_msg="Сколько стоит, хочу заказать", messages=[], returning_summary=None,
        lead_id=None, message_count=0, router=_FakeRouter(),
    ))
    assert out["is_hot_lead"] is True
