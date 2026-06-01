"""Регрессия Sprint 15.1: DaData httpx-клиент-синглтон и event loop.

Баг: get_dadata_client() кэшировал httpx.AsyncClient, созданный в первом
event loop от asyncio.run(). asyncio.run() закрывает loop в конце, а синглтон
переживал его — повторный run_hunter получал клиент с пулом, привязанным к
закрытому loop → RuntimeError('Event loop is closed') / тихий fetched=0.

Корень и доказательства: см. логи backend (CLOSED AsyncHTTP11Connection,
_UnixSelectorEventLoop closed=True).
"""
from __future__ import annotations

import asyncio

import httpx
import pytest

import backend.sources.dadata as dadata_module
from backend.sources.dadata import DaDataClient, get_dadata_client


@pytest.fixture(autouse=True)
def _reset_singleton_and_key(monkeypatch):
    """Сбрасываем синглтон до и после теста + подсовываем фейковый ключ."""
    from backend.core import settings as settings_module

    # has_dadata — property от (dadata_api_key AND dadata_secret_key);
    # патчим оба поля, property сам вернёт True.
    monkeypatch.setattr(settings_module.settings, "dadata_api_key", "test-key", raising=False)
    monkeypatch.setattr(settings_module.settings, "dadata_secret_key", "test-secret", raising=False)
    dadata_module._singleton = None
    yield
    dadata_module._singleton = None


def test_client_recreated_when_event_loop_changes():
    """Корень бага: get_dadata_client() в новом loop возвращал ТОТ ЖЕ
    httpx.AsyncClient, созданный в первом (уже закрытом) loop → его пул
    привязан к мёртвому loop → 'Event loop is closed' при запросе.

    Инвариант фикса: при смене running loop внутренний httpx.AsyncClient
    пересоздаётся, т.е. всегда привязан к текущему живому loop.
    """
    captured: dict[str, int] = {}

    async def first_run() -> None:
        client = get_dadata_client()
        captured["loop1_httpx_id"] = id(client._client)

    asyncio.run(first_run())  # loop №1 создан и закрыт

    async def second_run() -> None:
        client = get_dadata_client()
        captured["loop2_httpx_id"] = id(client._client)
        # httpx-клиент должен быть привязан к ТЕКУЩЕМУ живому loop —
        # косвенно проверяем, что он не закрыт и пригоден к работе.
        assert not client._client.is_closed

    asyncio.run(second_run())  # loop №2 — отдельный от №1

    assert captured["loop1_httpx_id"] != captured["loop2_httpx_id"], (
        "httpx.AsyncClient должен пересоздаваться при смене event loop, "
        "иначе он остаётся привязан к закрытому loop первого asyncio.run()"
    )


def test_client_reused_within_same_event_loop():
    """В рамках ОДНОГО loop клиент переиспользуется (пул соединений не
    пересоздаётся на каждый вызов) — фикс не должен сломать переиспользование."""
    async def run() -> None:
        c1 = get_dadata_client()
        c2 = get_dadata_client()
        assert c1 is c2, "в одном loop должен быть один и тот же клиент"

    asyncio.run(run())
