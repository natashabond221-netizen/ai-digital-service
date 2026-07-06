"""Нормализация источника трафика (utm_source) в канон-метку.

Все webhook'и приёма заявок (roi-tilda, audit-tilda, audit-site) зовут
normalize_source, чтобы показать оператору и в Inbox, откуда пришёл лид:
витрина / холодная рассылка / соцсети. Чистая функция — без БД и сети.
"""
from __future__ import annotations

# raw utm_source (lowercase) → канон-метка. Неизвестный источник не теряем —
# возвращаем как есть (см. normalize_source), чтобы новый канал был виден.
_CANON: dict[str, str] = {
    "": "site",
    "site": "site",
    "direct": "site",
    "ai_sdr": "email",       # письма Pain-Mapper проставляют utm_source=ai_sdr
    "tiktok": "tiktok",
    "instagram": "instagram",
    "vk": "vk",
}


def normalize_source(utm: dict, *, fallback_utm: dict | None = None) -> str:
    """Вернуть канон-метку источника по utm.

    Args:
        utm: словарь utm-полей заявки (ключи utm_source, utm_medium, ...).
        fallback_utm: utm первоисточника (для roi_redirect — utm письма/канала,
            проброшенный через ROI→audit переход). Используется только когда
            utm_source == 'roi_redirect'.

    Returns:
        Канон-метка: 'site' | 'email' | 'tiktok' | 'instagram' | 'vk' |
        либо сырой utm_source для неизвестного канала.
    """
    raw = (utm.get("utm_source") or "").strip().lower()

    # roi_redirect — не канал, а внутренний переход ROI→audit. Берём
    # первоисточник из fallback_utm, иначе считаем прямым заходом на витрину.
    if raw == "roi_redirect":
        if fallback_utm:
            return normalize_source(fallback_utm)
        return "site"

    if raw in _CANON:
        return _CANON[raw]
    return raw  # неизвестный источник — не теряем, показываем как есть
