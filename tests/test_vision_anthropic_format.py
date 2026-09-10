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


def test_jpeg_bytes_detected_as_jpeg() -> None:
    """media_type читается из БАЙТОВ, а не назначается вслепую.

    Прод 10.09.2026: тип был жёстко прибит к image/png, и фото с телефона
    отбивалось Anthropic — «specified using the image/png media type, but
    the image appears to be a image/jpeg image». QA-судья кадров этого не
    ловил: он шлёт настоящие PNG.
    """
    import base64 as _b64
    import io

    from PIL import Image

    from backend.core.llm_router import _media_type

    def encoded(fmt: str) -> str:
        buf = io.BytesIO()
        Image.new("RGB", (40, 40), "gray").save(buf, format=fmt)
        return _b64.b64encode(buf.getvalue()).decode()

    assert _media_type(encoded("JPEG")) == "image/jpeg"
    assert _media_type(encoded("PNG")) == "image/png"
    assert _media_type(encoded("WEBP")) == "image/webp"
    assert _media_type(encoded("GIF")) == "image/gif"


def test_broken_base64_falls_back_to_png() -> None:
    """Битый base64 не роняет сборку запроса — отобьёт сам провайдер."""
    from backend.core.llm_router import _media_type

    assert _media_type("!!!не base64!!!") == "image/png"


def test_portrait_keeps_all_sentences() -> None:
    """Описание не режется до первого предложения.

    Ревью Михаила 10.09.2026: «описание что-то мало, в Gemini фактов
    больше». Причина была здесь: `_to_phrase` брал только первое
    предложение, и от материала для песни оставался огрызок.
    """
    from backend.agents.content.factory.photo_portrait import _to_phrase

    text = ("Мужчина на берегу озера с удочкой. Раннее утро, туман над водой. "
            "Спокойный и сосредоточенный.")
    out = _to_phrase(text)
    assert "удочкой" in out and "туман" in out and "сосредоточенный" in out


def test_portrait_long_answer_cut_on_sentence() -> None:
    """Слишком длинный ответ режется по границе предложения, не по слову."""
    from backend.agents.content.factory.photo_portrait import MAX_LEN, _to_phrase

    out = _to_phrase("Он рыбак. " * 200)
    assert len(out) <= MAX_LEN
    assert out.endswith(".")
