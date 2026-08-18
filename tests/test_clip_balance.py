"""Проверка баланса KIE до первой платной сцены."""
import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from backend.agents.content.factory.media_clients import (OutOfCreditsError,
                                                          fetch_credits)
from backend.agents.content.factory.clip_pipeline import ensure_budget


def _client_returning(payload: dict, status: int = 200):
    """httpx-клиент, отвечающий заданным телом на запрос баланса."""
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/chat/credit"
        return httpx.Response(status, json=payload)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_fetch_credits_reads_number():
    """Остаток читается из data — контракт KIE: там число, не объект."""
    with patch("backend.agents.content.factory.media_clients._client",
               lambda *a, **kw: _client_returning(
                   {"code": 200, "msg": "success", "data": 375})):
        assert asyncio.run(fetch_credits()) == 375


def test_enough_credits_passes():
    """Денег хватает — прогон идёт, лишних вопросов не задаётся."""
    with patch("backend.agents.content.factory.clip_pipeline.fetch_credits",
               new=AsyncMock(return_value=1000)):
        asyncio.run(ensure_budget(scenes=7))


def test_not_enough_credits_stops_before_paying():
    """Денег не хватает — падаем ДО первой платной сцены.

    Прод 13.08.2026: баланса хватило на 5 сцен из 7. Заплатили ~370
    кредитов и получили ноль — недособранный клип бесполезен. Дешевле
    отказать сразу и сказать, сколько нужно.
    """
    with patch("backend.agents.content.factory.clip_pipeline.fetch_credits",
               new=AsyncMock(return_value=100)):
        with pytest.raises(OutOfCreditsError) as exc:
            asyncio.run(ensure_budget(scenes=7))
    # Текст называет и остаток, и потребность — иначе непонятно, сколько
    # пополнять.
    assert "100" in str(exc.value)
    assert "371" in str(exc.value)


def test_unreadable_balance_does_not_block_run():
    """Баланс не прочитался — прогон НЕ останавливается.

    Проверка баланса это удобство, а не гарантия: сбой чтения не должен
    отбирать у пользователя клип, за который он готов заплатить. Настоящая
    защита от перерасхода — остановка по 402 в render_scenes.
    """
    with patch("backend.agents.content.factory.clip_pipeline.fetch_credits",
               new=AsyncMock(side_effect=RuntimeError("сеть"))):
        asyncio.run(ensure_budget(scenes=7))
