import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from backend.sources.llm_contact_search import _inn_on_page, verify_via_url


def test_inn_on_page_present():
    html = "<footer>ООО Ромашка, ИНН 6600000001, ОГРН ...</footer>"
    assert _inn_on_page(html, "6600000001") is True


def test_inn_on_page_absent():
    html = "<footer>ООО Ромашка, ОГРН 123</footer>"
    assert _inn_on_page(html, "6600000001") is False


def test_inn_on_page_other_inn():
    html = "<footer>ИНН 9999999999</footer>"
    assert _inn_on_page(html, "6600000001") is False


# verify_via_url: главная защита от тёзок. Проект не использует pytest-asyncio —
# async-тесты гоняем через asyncio.run, как в tests/test_domain_health.py.


def test_verify_empty_url_returns_false():
    assert asyncio.run(verify_via_url(None, "6600000001")) is False


def test_verify_inn_present_returns_true():
    resp = type("R", (), {"text": "ИНН 6600000001"})()
    with patch("httpx.AsyncClient.get", new=AsyncMock(return_value=resp)):
        assert asyncio.run(verify_via_url("https://x.ru", "6600000001")) is True


def test_verify_network_error_returns_false():
    with patch("httpx.AsyncClient.get", new=AsyncMock(side_effect=httpx.ConnectError("boom"))):
        assert asyncio.run(verify_via_url("https://x.ru", "6600000001")) is False
