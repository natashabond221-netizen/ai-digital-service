"""
Конфиг скоринга для пакета «Авто-Сейлз», версия V1.

Источник: .claude/icp/auto-sales.md §4.

Каждый сигнал — это (key, label_ru, weight, category).
Конфиг живёт в Python (а не в БД), чтобы менять веса без миграций.
В каждом Lead сохраняется `weights_version` — видно, какой версией
конфига считался скор при сборе.

Архитектурное правило: в БД храним сырые признаки в JSONB,
score вычисляется на лету (см. scorer.py). Это позволяет менять
веса в любой момент и не пересчитывать историю.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Category = Literal["behavior", "digital", "contact", "qualification"]


@dataclass(frozen=True)
class Signal:
    key: str
    label_ru: str
    weight: int
    category: Category


WEIGHTS_VERSION = "v1"

# Sprint 2 вводит v2 (см. SIGNALS_V2 ниже). Старые лиды остаются на v1 —
# это видно через `Lead.weights_version`. Переключение Researcher/Pain-Mapper
# на v2 — `WEIGHTS_VERSION_V2` в их runner-ах.
WEIGHTS_VERSION_V2 = "v2"

# Порядок намеренный: сверху — самые сильные сигналы. Удобно читать в Inbox.
SIGNALS_V1: tuple[Signal, ...] = (
    # 4.1 Поведенческие маркеры (главные)
    Signal("has_active_vacancy_sales",
           "Открытая вакансия менеджера/оператора",
           20, "behavior"),
    Signal("paid_ads_active",
           "Активен в РСЯ/Директ за 30 дней",
           10, "behavior"),

    # 4.2 Digital-инфраструктура (готовность к интеграции)
    Signal("has_jivosite",
           "Чат JivoSite/Envybox/Talk-Me на сайте",
           15, "digital"),
    Signal("site_alive",
           "Сайт живой, обновлялся за 90 дней",
           15, "digital"),
    Signal("has_whatsapp_button",
           "Кнопка WhatsApp/Telegram на сайте",
           10, "digital"),
    Signal("has_form",
           "Tilda-форма / CRM-форма на сайте",
           10, "digital"),
    Signal("has_acquiring",
           "Подключён онлайн-эквайринг",
           5, "digital"),

    # 4.3 Контактная зрелость
    Signal("tenchat_active",
           "TenChat/VK активен за 30 дней",
           10, "contact"),
    Signal("reviews_2gis_10plus",
           "Отзывы на 2GIS ≥ 10",
           10, "contact"),
    Signal("corp_email",
           "Корпоративный email на своём домене",
           5, "contact"),
    Signal("phone_present",
           "Указан телефон",
           5, "contact"),

    # 4.4 Базовая квалификация
    Signal("okved_high_priority",
           "ОКВЭД в высоком приоритете",
           15, "qualification"),
    Signal("revenue_in_range",
           "Выручка в целевом диапазоне",
           10, "qualification"),
    Signal("employees_in_range",
           "5-50 сотрудников",
           5, "qualification"),
)


def max_possible_score(signals: tuple[Signal, ...] = SIGNALS_V1) -> int:
    """Сумма весов всех сигналов — теоретический максимум."""
    return sum(s.weight for s in signals)


def signal_by_key(key: str, signals: tuple[Signal, ...] = SIGNALS_V1) -> Signal | None:
    return next((s for s in signals if s.key == key), None)


# ---------------------------------------------------------------- v2 (Sprint 2)
#
# v2 = v1 + сигналы, которые умеет ставить только Researcher (не DaData).
# Лиды Sprint 1 остаются на v1; новые лиды после прогона Researcher
# переезжают на v2. Старые скоры в БД не пересчитываются — это намеренно.

SIGNALS_V2: tuple[Signal, ...] = SIGNALS_V1 + (
    # Кросс-валидация рубрик Yandex Maps ↔ ОКВЭД DaData.
    # Сигнал «компания не пустышка» — заявленный ОКВЭД совпадает
    # с фактической рубрикой на Яндекс.Картах.
    Signal("okved_yandex_match",
           "Рубрика Yandex Maps совпадает с ОКВЭД DaData",
           10, "qualification"),

    # sitemap.xml найден и распарсен — компания держит сайт «по уму».
    # Слабый, но честный сигнал на digital-зрелость.
    Signal("sitemap_present",
           "Найден sitemap.xml",
           5, "digital"),
)


def signals_for_version(weights_version: str) -> tuple[Signal, ...]:
    """Вернуть набор сигналов для указанной версии конфига.

    Используется для пересчёта скора лидов Sprint 1 (v1) и Sprint 2+ (v2)
    одной функцией `compute_score`, см. scorer.py.
    """
    if weights_version == WEIGHTS_VERSION_V2:
        return SIGNALS_V2
    return SIGNALS_V1
