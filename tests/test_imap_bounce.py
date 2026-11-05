"""Отказ доставки (MAILER-DAEMON) в ящике агента ответов → «❌ Не доставлено» у разбора.

Отказ приходит отправителю — на m.gorbunov@; фильтр в его почте пересылает такие
письма на a.inbox@, который читает агент. Отказ — не ответ клиента: LLM его не видит.
"""
from __future__ import annotations

import asyncio
from email.message import EmailMessage

import backend.agents.replies.imap_listener as il
from backend.core.settings import settings


def _bounce(subject="Undelivered Mail Returned to Sender", sender="MAILER-DAEMON@smtp.mail.ru"):
    m = EmailMessage()
    m["From"], m["Subject"], m["Message-ID"] = sender, subject, "<b1@mail.ru>"
    m.set_content("This is the mail system. Your message could not be delivered.")
    m.add_attachment("Final-Recipient: rfc822; mr.mebel@mail.ru\nStatus: 5.1.1\n",
                     filename="details.txt")
    return m.as_bytes()


def _reply():
    m = EmailMessage()
    m["From"], m["Subject"], m["Message-ID"] = "mr.mebel@mail.ru", "Re: вопрос", "<r1@mail.ru>"
    m.set_content("Да, звоните")
    return m.as_bytes()


class _Box:
    def __init__(self, raws):
        self.raws, self.seen = raws, []

    def login(self, *a): pass
    def select(self, *a): pass
    def close(self): pass
    def logout(self): pass

    def search(self, *a):
        return "OK", [b" ".join(str(i + 1).encode() for i in range(len(self.raws)))]

    def fetch(self, i, *a):
        return "OK", [(b"", self.raws[int(i) - 1])]

    def store(self, i, *a):
        self.seen.append(i); return "OK", None


def _run(monkeypatch, raws, matched):
    box, bounced, replies = _Box(raws), [], []
    monkeypatch.setattr(settings, "imap_user", "a.inbox@x.ru")
    monkeypatch.setattr(settings, "imap_password", "p")
    monkeypatch.setattr(il.imaplib, "IMAP4_SSL", lambda *a: box)

    def _mark(raw):
        bounced.append(raw); return matched
    monkeypatch.setattr(il, "mark_prospect_bounced", _mark)

    async def _process(**kw):
        replies.append(kw["email"])
        class R: final_stage = final_class = "x"
        return R()
    monkeypatch.setattr(il, "process_reply", _process)
    asyncio.run(il.tick())
    return box, bounced, replies


def test_отказ_по_разбору_не_идёт_в_агента_ответов(monkeypatch):
    box, bounced, replies = _run(monkeypatch, [_bounce(), _reply()], ["Золотой мебельщик"])
    assert len(bounced) == 1 and "mr.mebel@mail.ru" in bounced[0]  # адрес из вложения-отчёта виден
    assert replies == ["mr.mebel@mail.ru"]  # обычный ответ — как раньше
    assert box.seen == [b"1", b"2"]


def test_отказ_по_чужому_письму_как_раньше(monkeypatch):
    _, bounced, replies = _run(monkeypatch, [_bounce()], [])
    assert len(bounced) == 1 and replies == ["mailer-daemon@smtp.mail.ru"]


def test_признаки_отказа():
    import email
    assert il._is_bounce(email.message_from_bytes(_bounce()))
    assert il._is_bounce(email.message_from_bytes(_bounce(subject="Не доставлено: вопрос",
                                                           sender="m.gorbunov@aidigitalservice.ru")))
    assert not il._is_bounce(email.message_from_bytes(_reply()))
