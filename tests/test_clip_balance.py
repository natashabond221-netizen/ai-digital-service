"""Проверка баланса KIE до первой платной сцены."""
import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from backend.agents.content.factory.media_clients import (OutOfCreditsError,
                                                          fetch_credits)
from backend.agents.content.factory.clip_pipeline import (
    CREDITS_PER_FRAME, CREDITS_PER_VIDEO, ensure_budget, scene_cost)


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
    # Сумма берётся из scene_cost, а не зашита числом: цены KIE меняются
    # (03.09 кадр подорожал с 8 до 13, видео с 45 до 67.5), и тест не должен
    # краснеть на каждом пересчёте — он про ТЕКСТ отказа, а не про цену.
    assert str(scene_cost(7)) in str(exc.value)


def test_unreadable_balance_does_not_block_run():
    """Баланс не прочитался — прогон НЕ останавливается.

    Проверка баланса это удобство, а не гарантия: сбой чтения не должен
    отбирать у пользователя клип, за который он готов заплатить. Настоящая
    защита от перерасхода — остановка по 402 в render_scenes.
    """
    with patch("backend.agents.content.factory.clip_pipeline.fetch_credits",
               new=AsyncMock(side_effect=RuntimeError("сеть"))):
        asyncio.run(ensure_budget(scenes=7))


# --- Стоимость прогона (цены KIE) ---


def test_scene_cost_matches_kie_prices_with_margin():
    """Смета не ниже фактического расхода KIE.

    Прод 03.09.2026: `ensure_budget` обещал 530 кр. на 10 сцен, списалось
    791 — константы остались с июльской выверки (8 и 45), а по кабинету KIE
    кадр `qwen3/pro-image-to-image` стоит 13 кр., видео
    `grok-imagine-video-1-5-preview` (15 с, 9:16) — 67.5 кр. Заниженная
    смета опаснее завышенной: она ПРОПУСКАЕТ прогон, которому не хватит
    денег, а недособранный клип бесполезен целиком.
    """
    fact_per_scene = 13 + 67.5          # из кабинета KIE, живой прогон
    for scenes in (5, 7, 10, 16):
        assert scene_cost(scenes) >= fact_per_scene * scenes, (
            f"смета {scene_cost(scenes)} ниже факта "
            f"{fact_per_scene * scenes:.0f} на {scenes} сценах")


def test_scene_cost_has_margin_but_not_absurd():
    """Запас есть, но смета не раздута в разы — иначе откажем зря."""
    bare = 10 * (CREDITS_PER_FRAME + CREDITS_PER_VIDEO)
    assert bare < scene_cost(10) <= bare * 1.5


def test_scene_cost_grows_with_scenes():
    """Больше сцен — дороже: линейность цены никто не отменял."""
    assert scene_cost(5) < scene_cost(7) < scene_cost(10)
