"""Немая сцена должна сохранять лицо героя: image→image с референсом."""
import asyncio
from unittest.mock import AsyncMock, patch

from backend.agents.content.factory import media_nodes as mn
from backend.agents.content.factory import media_config as cfg


class _Client:
    def __init__(self):
        self.calls = []

    async def create_and_wait(self, *, model, input, **kw):
        self.calls.append({"model": model, "input": input})
        return "http://x/frame.png", "task-1"


def test_silent_frame_uses_reference_when_given():
    """С ref_path кадр идёт через image→image модель и несёт image_url."""
    c = _Client()
    with patch.object(mn, "upload_file",
                      new=AsyncMock(return_value="http://x/ref.png")), \
         patch.object(mn, "_download", new=AsyncMock(return_value="/m/f.png")):
        asyncio.run(mn._silent_start_frame(
            c, "герой у окна", "music_clip", 3, ref_path="/m/ref_hero.png"))

    assert c.calls[0]["model"] == cfg.KIE_SCENE_FRAME_MODEL
    assert c.calls[0]["input"]["image_url"] == "http://x/ref.png"


def test_silent_frame_without_reference_is_text_to_image():
    """Без ref_path поведение прежнее — не ломаем существующие ролики."""
    c = _Client()
    # upload_file мокается ради финальной публикации кадра: без референса
    # он всё равно зовётся в конце функции и иначе упрётся в реальный диск.
    with patch.object(mn, "_download", new=AsyncMock(return_value="/m/f.png")), \
         patch.object(mn, "upload_file",
                      new=AsyncMock(return_value="http://x/out.png")):
        asyncio.run(mn._silent_start_frame(c, "закат", "sales_reels", 1))

    assert "image_url" not in c.calls[0]["input"]
    assert c.calls[0]["model"] == cfg.KIE_REF_MODEL


def test_openrouter_branch_ignores_reference():
    """Ветка OpenRouter не трогается правкой: контракт image→image там не
    выверен, а закадровый формат в проде ходит именно через неё.

    Решение Михаила 2026-07-20: развилку ref_path добавляем ТОЛЬКО в KIE.
    Клип всегда идёт через KIE, поэтому ничего не теряет.
    """
    calls = []

    async def fake_or(*, model, input, **kw):
        calls.append(input)
        return None, None

    # upload_file мокается и как загрузчик референса, и как финальная
    # публикация готового кадра — иначе тест упрётся в реальный диск.
    with patch.object(mn.openrouter_client, "create_and_wait", new=fake_or), \
         patch.object(mn, "upload_file",
                      new=AsyncMock(return_value="http://x/out.png")):
        asyncio.run(mn._silent_start_frame(
            _Client(), "закат", "sales_reels", 1,
            image_provider="openrouter", ref_path="/m/ref_hero.png"))

    assert calls, "ветка OpenRouter должна была отработать"
    assert "image_url" not in calls[0], "OpenRouter-путь остаётся text→image"
