"""Проверка баланса KIE до первой платной сцены."""
import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.media_clients import (OutOfCreditsError,
                                                          fetch_credits)
from backend.agents.content.factory.clip_pipeline import (
    CREDITS_PER_SCENE, ensure_budget, scene_cost)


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

    Сборщик кадра убран 08.09.2026 — статьи «кадр» больше нет. Сцена идёт
    в `bytedance/seedance-2-mini` на 480p по 3.8 кр/с (живой прайс
    kie.ai). Тариф посекундный, поэтому факт считается от фактической
    длины сцены. Заниженная смета опаснее завышенной: она ПРОПУСКАЕТ
    прогон, которому не хватит денег, а недособранный клип бесполезен
    целиком (прод 13.08.2026 — 370 кр. впустую).
    """
    fact_per_scene = cfg.CLIP_SCENE_SEC * 3.8   # живой прайс kie.ai 08.09.2026
    for scenes in (5, 7, 10, 16):
        assert scene_cost(scenes) >= fact_per_scene * scenes, (
            f"смета {scene_cost(scenes)} ниже факта "
            f"{fact_per_scene * scenes:.0f} на {scenes} сценах")


def test_scene_cost_has_margin_but_not_absurd():
    """Запас есть, но смета не раздута в разы — иначе откажем зря."""
    bare = 10 * CREDITS_PER_SCENE
    assert bare < scene_cost(10) <= bare * 1.5


def test_scene_cost_grows_with_scenes():
    """Больше сцен — дороже: линейность цены никто не отменял."""
    assert scene_cost(5) < scene_cost(7) < scene_cost(10)


def test_full_clip_price_at_hard_max():
    """Цена полного клипа при потолке в 14 сцен — 612 кредитов.

    Число зашито НАМЕРЕННО, в отличие от теста отказа выше: на нём стоит
    тариф (курс 0.5 ₽/кредит), и молчаливый рост сметы ломает юнит-
    экономику. Меняется цена — меняется и тариф, а не только этот тест.

    Было 590 при девяти сценах по 15 с. Сцена укоротилась до 10 с, сцен
    стало 14 — тариф посекундный, поэтому цена почти не сдвинулась: +22
    кредита (~11 ₽) за 2.5 лишние секунды картинки. Сторожит она вот что:
    `CREDITS_PER_SCENE` обязан считаться из `CLIP_SCENE_SEC`, а не быть
    зашитым числом. Зашитые 57 (цена 15-секундной сцены) дали бы 918.
    """
    assert scene_cost(cfg.CLIP_SCENES_HARD_MAX) == 612
