"""Картинки доезжают до Anthropic Messages API в ЕГО формате.

Прод 10.09.2026: кнопка «Описать по фото» вернула «Error: цепочка моделей
исчерпана для task_type=vision», и эта строка легла В ПОЛЕ описания героя
как готовый портрет. Две причины, обе закрыты здесь:

1. `acomplete` собирает картинки по OpenAI-схеме (`image_url` + data-URI),
   а Messages API ждёт `{"type": "image", "source": {...}}` — на проде
   claude идёт нативным маршрутом ProxyAPI, и запрос отбивался 400;
2. роутер при исчерпании цепочки не бросает исключение, а ВОЗВРАЩАЕТ
   строку «Error: …» — `except` в портрете её не ловил.
"""
from __future__ import annotations

import asyncio

from backend.core.llm_router import _to_anthropic_content


def test_data_uri_becomes_base64_source() -> None:
    """data-URI разбирается на media_type и голый base64."""
    msg = {"role": "user", "content": [
        {"type": "text", "text": "кто на фото"},
        {"type": "image_url",
         "image_url": {"url": "data:image/png;base64,AAAB"}},
    ]}
    out = _to_anthropic_content(msg)
    assert out["content"][0] == {"type": "text", "text": "кто на фото"}
    assert out["content"][1] == {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "AAAB"},
    }


def test_jpeg_media_type_preserved() -> None:
    """media_type берётся из самого data-URI, а не прибивается к png."""
    msg = {"role": "user", "content": [
        {"type": "image_url",
         "image_url": {"url": "data:image/jpeg;base64,XYZ"}},
    ]}
    src = _to_anthropic_content(msg)["content"][0]["source"]
    assert src["media_type"] == "image/jpeg"
    assert src["data"] == "XYZ"


def test_plain_url_becomes_url_source() -> None:
    """Обычная ссылка тоже переводится, а не уезжает как image_url."""
    msg = {"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "https://e.com/a.jpg"}},
    ]}
    assert _to_anthropic_content(msg)["content"][0] == {
        "type": "image", "source": {"type": "url", "url": "https://e.com/a.jpg"},
    }


def test_text_only_message_untouched() -> None:
    """Обычная текстовая реплика не меняется — это горячий путь всех песен."""
    msg = {"role": "user", "content": "просто текст"}
    assert _to_anthropic_content(msg) is msg


def test_role_survives() -> None:
    """Роль не теряется при переводе контента."""
    msg = {"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,Q"}},
    ]}
    assert _to_anthropic_content(msg)["role"] == "user"


def test_portrait_returns_empty_on_error_string(tmp_path) -> None:
    """Строка «Error: …» от роутера не уходит в описание героя.

    Регресс на прод 10.09: текст ошибки показался пользователю как портрет.
    """
    from PIL import Image

    from backend.agents.content.factory.photo_portrait import describe_person

    photo = tmp_path / "hero.png"
    Image.new("RGB", (300, 300), "gray").save(photo)

    class ErrRouter:
        async def acomplete(self, *a, **kw):
            return "Error: цепочка моделей исчерпана для task_type=vision"

    assert asyncio.run(describe_person(str(photo), router=ErrRouter())) == ""
