"""Link-shortener для подписанных Tilda-URL'ов (Sprint 11).

Длинные ссылки вида
  https://start-nascent-ram.tilda.ws?utm_inn=...&type=...&exp=...&sig=...
выглядят пугающе в холодном письме и снижают click-rate. Сокращаем до
  https://api.aidigitalservice.ru/r/aB3xK9p2

Архитектура:
- `generate_slug()` — 8 символов base62, без лидирующей цифры.
- `create_short_link(target_url, inn, pain_mapper_version)` — пишет
  строку в `short_links` и возвращает slug. Коллизии разрешаются
  ретраем (до 5 раз).
- `_is_bot_preview(user_agent)` — отсекает превью-агенты Outlook,
  YandexBot, WhatsApp, Telegram и т.п., чтобы они не засоряли link_clicks.
- Endpoint `/r/{slug}` (в `backend/api/redirects.py`) делает 302 и
  пишет клик (если не бот).

HMAC-подпись Tilda-URL'а остаётся в target_url. Финальный редирект
ведёт на оригинальную подписанную ссылку — webhook-защита не ослабляется.
"""
from __future__ import annotations

import secrets

from loguru import logger


# base62 без 'l', 'I', '0', 'O' — чтобы не путались визуально.
# Достаточно широкий алфавит для 8-символьного слага: ~218 трлн вариантов.
SLUG_ALPHABET = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ123456789"
SLUG_LENGTH = 8

# Буквы для первого символа — без цифр (чтобы slug нельзя было спутать
# с числом, например с обрезком ИНН).
SLUG_FIRST_CHARS = "".join(c for c in SLUG_ALPHABET if not c.isdigit())

# Маркеры превью-агентов в User-Agent. Подбор эмпирический:
# нам важно отсечь "ботов почтового клиента", которые открывают ссылку
# для preview, не для человеческого клика.
_BOT_UA_MARKERS: tuple[str, ...] = (
    "bot",
    "crawler",
    "spider",
    "preview",
    "safelinks",  # Microsoft 365 SafeLinks
    "outlook",    # iOS/Android Outlook делает HEAD на ссылки
    "microsoft office",
    "whatsapp",   # link preview
    "telegram",
    "facebookexternalhit",
    "linkedinbot",
    "skype",
    "googlebot",
    "mail.ru",  # Mail.Ru link checker
    "vkshare",    # превью ссылок ВКонтакте (06.11: проходило как клик)
    "viber",
    "slack",
    "discord",
    "embedly",
    "iframely",
    "headless",
)


def generate_slug() -> str:
    """8-символьный base62 слаг, не начинается с цифры.

    Использует `secrets.choice` (cryptographically secure RNG) — на случай,
    если кто-то решит перебирать slug'и. С 218 триллионами вариантов
    перебор всё равно нереалистичен, но запас идёт бесплатно.

    Returns:
        Слаг вида "aB3xK9p2".
    """
    first = secrets.choice(SLUG_FIRST_CHARS)
    rest = "".join(secrets.choice(SLUG_ALPHABET) for _ in range(SLUG_LENGTH - 1))
    return first + rest


def _is_bot_preview(user_agent: str) -> bool:
    """True, если user-agent похож на email-preview/превью-бот.

    Цель — отфильтровать «тех. клики» от Outlook SafeLinks, YandexBot,
    Telegram-превью и т.п., чтобы в `link_clicks` оставались только
    реальные действия человека.

    Пустой UA не считаем ботом — лучше учесть клик, чем потерять.
    """
    if not user_agent:
        return False
    ua_lower = user_agent.lower()
    return any(marker in ua_lower for marker in _BOT_UA_MARKERS)


def create_short_link(
    target_url: str,
    inn: str,
    pain_mapper_version: str | None = None,
    max_collision_retries: int = 5,
) -> str:
    """Создать короткую ссылку и записать в `short_links`. Вернуть slug.

    При коллизии (астрономически маловероятной) ретраит до 5 раз.
    Если и через 5 попыток коллизия — кидает RuntimeError (это сигнал,
    что либо RNG сломан, либо таблица переполнена).

    Args:
        target_url: Полный URL, на который будет редирект (с HMAC).
        inn: ИНН лида — для денормализации и аналитики.
        pain_mapper_version: Версия Pain-Mapper'а, выпустившая ссылку.

    Returns:
        Сгенерированный slug.

    Raises:
        RuntimeError: если 5 ретраев не помогли.
    """
    from sqlalchemy.exc import IntegrityError

    from backend.db.models import ShortLink
    from backend.db.session import SessionLocal

    for attempt in range(max_collision_retries):
        slug = generate_slug()
        try:
            with SessionLocal() as session:
                session.add(
                    ShortLink(
                        slug=slug,
                        inn=inn,
                        target_url=target_url,
                        pain_mapper_version=pain_mapper_version,
                    )
                )
                session.commit()
            return slug
        except IntegrityError:
            logger.warning(
                "link_shortener: slug-коллизия {!r} (попытка {}/{}), ретрай",
                slug, attempt + 1, max_collision_retries,
            )
            continue

    raise RuntimeError(
        f"link_shortener: {max_collision_retries} коллизий подряд — "
        "RNG сломан или короткая таблица?"
    )
