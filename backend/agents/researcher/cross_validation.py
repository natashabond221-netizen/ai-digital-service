"""
Кросс-валидация рубрик Yandex Maps ↔ ОКВЭД DaData.

Сигнал: компания заявила в реестре ОКВЭД 73.11 «Реклама», и на Яндекс.Картах
у неё рубрика «Рекламное агентство» — значит, бизнес реально работает
в заявленной нише, а не пустышка под маткапитал.

В SIGNALS_V2 это `okved_yandex_match`, +10 баллов.

Решение хранится в `OKVED_TO_YANDEX_RUBRICS` (см. backend/sources/yandex_maps.py).
Совпадение — substring-матч по нижнему регистру, чтобы «Рекламное агентство»,
«Реклама» и «Маркетинговое агентство» все засчитывались для 73.11.
"""
from __future__ import annotations

from dataclasses import dataclass

from backend.sources.yandex_maps import OKVED_TO_YANDEX_RUBRICS


@dataclass(frozen=True)
class CrossValidationResult:
    matched: bool
    okved_main: str | None
    matched_rubric: str | None  # рубрика, которая дала совпадение (для breakdown)
    reason: str                  # человекочитаемое объяснение


def validate_okved_against_rubrics(
    okved_main: str | None,
    yandex_rubrics: list[str],
) -> CrossValidationResult:
    """Сравнить ОКВЭД из DaData с рубриками Yandex Maps.

    Args:
        okved_main: ОКВЭД из `lead.okved_main` (например, "73.11.1").
        yandex_rubrics: список рубрик из YandexMapsResult.rubrics.

    Returns:
        CrossValidationResult с матчем + объяснением.
    """
    if not okved_main:
        return CrossValidationResult(False, None, None, "no_okved_in_lead")
    if not yandex_rubrics:
        return CrossValidationResult(False, okved_main, None, "no_yandex_rubrics")

    # Ищем подходящий префикс ОКВЭД в маппинге (73.11.1 матчится как 73.11)
    matching_prefix: str | None = None
    expected_substrings: tuple[str, ...] = ()
    for prefix, substrings in OKVED_TO_YANDEX_RUBRICS.items():
        if okved_main.startswith(prefix):
            matching_prefix = prefix
            expected_substrings = substrings
            break

    if not matching_prefix:
        return CrossValidationResult(
            False, okved_main, None,
            f"okved_{okved_main}_not_in_mapping",
        )

    rubrics_lower = [r.lower() for r in yandex_rubrics]
    for rubric in rubrics_lower:
        for sub in expected_substrings:
            if sub in rubric:
                return CrossValidationResult(
                    True, okved_main, rubric,
                    f"matched_{matching_prefix}_via_{sub!r}",
                )

    return CrossValidationResult(
        False, okved_main, None,
        f"rubrics_{rubrics_lower}_dont_match_{matching_prefix}",
    )
