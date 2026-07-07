"""`_plain_to_html` должна делать URL кликабельными в HTML-версии письма.

Контекст (2026-06-29): голый URL в HTML оставался текстом — почтовик
получателя сам «угадывал» ссылку и при переносе/склейке угадывал неверно
(лид Салават не смог открыть рабочую ссылку). Plain-text версия письма
по-прежнему содержит голый URL (наш принцип plain-first не нарушается),
но HTML-рендер теперь оборачивает URL в <a href>.
"""
from __future__ import annotations

from backend.channels.email_unisender import _plain_to_html


def test_url_becomes_clickable_anchor() -> None:
    html = _plain_to_html("Ссылка: https://api.aidigitalservice.ru/r/DUsUvW2h\nконец")
    assert '<a href="https://api.aidigitalservice.ru/r/DUsUvW2h"' in html
    # текст ссылки = сам URL (без украшательств)
    assert ">https://api.aidigitalservice.ru/r/DUsUvW2h</a>" in html


def test_plain_text_without_url_unchanged() -> None:
    html = _plain_to_html("Просто текст без ссылок")
    assert "<a " not in html
    assert "<p>Просто текст без ссылок</p>" in html


def test_url_with_query_and_signature_fully_wrapped() -> None:
    """URL с &exp=&sig= должен попасть в href целиком, не обрезаясь на &."""
    url = "https://api.aidigitalservice.ru/f/roi?type=assistant&exp=123&sig=AbC-_d"
    html = _plain_to_html(f"вот: {url}")
    assert f'href="{url}"' in html


def test_trailing_punctuation_not_swallowed() -> None:
    """Точка/запятая после URL не должна попасть внутрь href."""
    html = _plain_to_html("Смотрите https://api.aidigitalservice.ru/r/abc.")
    assert 'href="https://api.aidigitalservice.ru/r/abc"' in html
    # точка осталась снаружи ссылки
    assert "</a>." in html


def test_escapes_html_special_chars() -> None:
    """User-controlled текст (utm_source/email/niche) не должен внедрять HTML."""
    html = _plain_to_html("<script>alert(1)</script>")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_escapes_ampersand_in_plain_text() -> None:
    """Голый `&` в не-URL тексте должен экранироваться в `&amp;`."""
    html = _plain_to_html("Rock & Roll")
    assert "&amp;" in html
    assert "Rock & Roll" not in html


def test_linkify_still_works_after_escape() -> None:
    """Экранирование не должно ломать кликабельность ссылок."""
    html = _plain_to_html("см https://api.aidigitalservice.ru/r/abc")
    assert '<a href="https://api.aidigitalservice.ru/r/abc"' in html


def test_url_with_query_params_survives() -> None:
    """URL с `&` в query не должен быть разорван экранированием."""
    url = "https://x.ru/a?b=1&c=2"
    html = _plain_to_html(f"вот: {url}")
    assert f'href="{url}"' in html
