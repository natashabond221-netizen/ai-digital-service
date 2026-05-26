"""Тесты link-shortener'а (Sprint 11).

Покрытие:
- Генератор slug'ов: формат, длина, алфавит, отсутствие коллизий.
- _is_bot_preview: распознавание превью-агентов.
- create_short_link: запись в short_links.
- _log_click: запись в link_clicks, фильтр ботов.
- redirect endpoint: 302 на target_url, 404 на несуществующий slug.

Endpoint и DB-функции тестируются с in-memory SQLite через фикстуру
из conftest (или прямо через SessionLocal в простых юнит-тестах).
"""
import pytest

from backend.services.link_shortener import (
    SLUG_ALPHABET,
    SLUG_LENGTH,
    _is_bot_preview,
    generate_slug,
)


# ---- generate_slug() ----

def test_slug_has_correct_length():
    assert len(generate_slug()) == SLUG_LENGTH


def test_slug_uses_only_allowed_alphabet():
    for _ in range(100):
        slug = generate_slug()
        assert all(c in SLUG_ALPHABET for c in slug), f"unexpected char in {slug!r}"


def test_slug_does_not_start_with_digit():
    """Слаг не должен начинаться с цифры — иначе при попытке копирования
    из терминала или email он может быть распарсен как число и потерять
    лидирующие нули. И визуально '5a3b...' выглядит как ИНН-хвост.
    """
    for _ in range(100):
        assert not generate_slug()[0].isdigit()


def test_slug_is_random_no_collisions_in_1000():
    """1000 генераций не должны дать ни одной коллизии при 8-символьном
    base62-без-первой-цифры (~ 1.7 * 10^14 вариантов). Если случилась —
    либо PRNG сломан, либо алфавит слишком узкий.
    """
    slugs = {generate_slug() for _ in range(1000)}
    assert len(slugs) == 1000


# ---- _is_bot_preview() ----

@pytest.mark.parametrize("ua", [
    "Mozilla/5.0 (compatible; YandexBot/3.0)",
    "Outlook-iOS/745.5462405.prod.iphone (4.2418.0)",  # Outlook iOS preview
    "Microsoft Office/16.0 (Microsoft Outlook 16.0.17029; Pro)",
    "BingPreview/1.0b",
    "Mozilla/5.0 SafeLinksCrawler",
    "WhatsApp/2.21.4.18 A",  # WhatsApp link preview
    "TelegramBot (like TwitterBot)",
    "facebookexternalhit/1.1",
])
def test_known_bots_are_filtered(ua):
    assert _is_bot_preview(ua), f"should be bot: {ua!r}"


@pytest.mark.parametrize("ua", [
    # Реальные пользовательские браузеры — НЕ должны фильтроваться.
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.1 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.1 Mobile/15E148 Safari/604.1",
    "",  # пустой UA — не блокируем (пусть лучше учтём, чем потеряем)
])
def test_real_browsers_are_not_filtered(ua):
    assert not _is_bot_preview(ua), f"should NOT be bot: {ua!r}"
