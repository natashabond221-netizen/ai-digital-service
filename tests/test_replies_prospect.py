"""Ответ заказчика на письмо по разбору (prospects) → Telegram, а не «без привязки»."""
from __future__ import annotations

import asyncio

import backend.agents.replies.runner as rr
import backend.services.prospect_telegram as pt


def test_ответ_по_разбору_уходит_в_telegram(monkeypatch):
    got = []
    monkeypatch.setattr(rr, "_find_lead_by_contact", lambda *a, **k: None)

    async def _notify(email, text):
        got.append((email, text)); return True
    monkeypatch.setattr(pt, "notify_prospect_reply", _notify)
    res = asyncio.run(rr.process_reply("Да, звоните", channel="email",
                                       provider_message_id="m1", email="mr.mebel2014@mail.ru"))
    assert res.final_class == "PROSPECT_REPLY" and res.error is None
    assert got == [("mr.mebel2014@mail.ru", "Да, звоните")]


def test_неизвестный_отправитель_как_раньше(monkeypatch):
    monkeypatch.setattr(rr, "_find_lead_by_contact", lambda *a, **k: None)

    async def _none(email, text):
        return False
    monkeypatch.setattr(pt, "notify_prospect_reply", _none)
    res = asyncio.run(rr.process_reply("?", channel="email", provider_message_id="m2", email="x@y.ru"))
    assert res.error == "lead_not_found"
