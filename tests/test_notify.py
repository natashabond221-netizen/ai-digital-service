import asyncio
from unittest.mock import AsyncMock, patch
from backend.services import notify


def test_send_telegram_alert_no_tokens_returns_false():
    with patch.object(notify.settings, "alerts_telegram_bot_token", None), \
         patch.object(notify.settings, "alerts_telegram_chat_id", None):
        assert asyncio.run(notify.send_telegram_alert("hi")) is False


def test_notify_operator_calls_both_channels():
    with patch.object(notify, "send_telegram_alert", new=AsyncMock(return_value=True)) as tg, \
         patch("backend.services.notify.EmailUnisenderChannel") as EmailCls:
        EmailCls.return_value.send = AsyncMock()
        asyncio.run(notify.notify_operator("subj", "body"))
        tg.assert_awaited_once()
        EmailCls.return_value.send.assert_awaited_once()


def test_notify_operator_email_failure_does_not_block_telegram():
    with patch.object(notify, "send_telegram_alert", new=AsyncMock(return_value=True)) as tg, \
         patch("backend.services.notify.EmailUnisenderChannel") as EmailCls:
        EmailCls.return_value.send = AsyncMock(side_effect=RuntimeError("smtp down"))
        # не должно бросить
        asyncio.run(notify.notify_operator("subj", "body"))
        tg.assert_awaited_once()  # telegram всё равно вызван
