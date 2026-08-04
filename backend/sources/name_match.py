"""Сравнение названий компаний для источников, ищущих по имени, а не по ИНН.

Нужно для Apify/2ГИС: актор ищет по названию, ИНН в карточке отдаёт не всегда.
Верификацию делаем сами (спека §5.3). Зависимость — `difflib` из stdlib.

Правила по убыванию силы:
  1. ИНН в карточке совпал                          -> score 1.0, принять
  2. норм. название точно совпало + город совпал    -> score 0.8, принять
  3. similarity >= 0.85 + город + подсказка адреса  -> score 0.8, принять
  4. иначе                                          -> отбой

Правило сети: если ИНН не подтверждён и в выдаче несколько кандидатов с
одинаковым нормализованным названием — отбой (`rejected_network`). Несколько
одинаковых имён — признак сети/филиалов, не повод брать первый (реальный
инцидент «ФИЕРА»).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

# Порог принятия совпадения (settings.apify_min_match_score дублирует значение).
MIN_MATCH_SCORE = 0.8
# Порог похожести названий для правила 3.
FUZZY_THRESHOLD = 0.85

# Организационно-правовые формы: вырезаются как отдельные слова.
_OPF_TOKENS = (
    "ооо", "оао", "зао", "ао", "пао", "нао", "ип", "нко", "ано", "нп", "гуп",
    "муп", "фгуп", "чоу", "ноу", "тсж", "снт", "пк", "спк", "кфх", "фгбу",
    "общество", "с", "ограниченной", "ответственностью",
    "акционерное", "публичное", "непубличное", "закрытое", "открытое",
    "индивидуальный", "предприниматель",
)
_QUOTES = '"«»“”„‘’\''
_BRACKET_TAIL_RE = re.compile(r"\([^)]*\)")
_NON_WORD_RE = re.compile(r"[^\w\s.\-]", flags=re.UNICODE)
_SPACES_RE = re.compile(r"\s+")


def normalize_company_name(raw: str | None) -> str:
    """Привести название компании к сравнимому виду.

    Снимает ОПФ, кавычки-ёлочки, скобочные хвосты, приводит к нижнему регистру,
    схлопывает пробелы.

    Args:
        raw: исходное название («ООО "Фиера"»).

    Returns:
        Нормализованная строка («фиера»). Пустая строка, если на входе пусто.
        Если после снятия ОПФ ничего не осталось — возвращается исходный
        нормализованный текст (название из одной ОПФ — тоже название).
    """
    if not raw:
        return ""
    text = _BRACKET_TAIL_RE.sub(" ", str(raw))
    for ch in _QUOTES:
        text = text.replace(ch, " ")
    text = _NON_WORD_RE.sub(" ", text)
    text = _SPACES_RE.sub(" ", text).strip().lower()
    if not text:
        return ""
    tokens = [t for t in text.split(" ") if t]
    kept = [t for t in tokens if t not in _OPF_TOKENS]
    if not kept:
        # Название целиком состояло из ОПФ — отдаём как есть, иначе потеряем всё.
        return text
    return " ".join(kept)


def similarity(a: str, b: str) -> float:
    """Похожесть двух нормализованных строк в диапазоне 0..1.

    Args:
        a: первая строка.
        b: вторая строка.

    Returns:
        Коэффициент SequenceMatcher; 0.0, если любая из строк пуста.
    """
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


_CITY_NOISE = ("г", "город", "пгт", "с", "село", "п", "посёлок", "поселок", "д", "деревня")


def _normalize_city(raw: str | None) -> str:
    """Город без типа населённого пункта («г Пермь» -> «пермь»)."""
    if not raw:
        return ""
    text = _NON_WORD_RE.sub(" ", str(raw)).lower()
    tokens = [t for t in _SPACES_RE.sub(" ", text).split(" ") if t and t not in _CITY_NOISE]
    return " ".join(tokens)


def _city_matches(target_city_norm: str, candidate_city: str | None) -> bool:
    """True, если город лида найден в поле города/адреса кандидата.

    В выдаче справочника отдельного поля «город» может не быть — тогда сюда
    приходит адрес целиком («Котельники, ул. Мира, 5»), и точное сравнение
    строк не годится: ищем город среди токенов.
    """
    if not target_city_norm or not candidate_city:
        return False
    cand_norm = _normalize_city(candidate_city)
    if cand_norm == target_city_norm:
        return True
    return target_city_norm in set(cand_norm.split(" "))


_ADDRESS_NOISE = (
    "г", "город", "ул", "улица", "пр", "просп", "проспект", "пер", "переулок",
    "д", "дом", "стр", "строение", "к", "корп", "корпус", "оф", "офис",
    "литера", "лит", "пом", "помещение", "ш", "шоссе", "б", "бул", "бульвар",
    "наб", "набережная", "пл", "площадь", "обл", "область", "р-н", "район",
)


def _address_tokens(raw: str | None) -> set[str]:
    """Значимые токены адреса: названия улиц и номера домов, без «ул»/«д»."""
    if not raw:
        return set()
    text = _NON_WORD_RE.sub(" ", str(raw)).lower().replace(".", " ")
    return {
        t for t in _SPACES_RE.sub(" ", text).split(" ")
        # Номер дома («1») значим, поэтому цифры короче двух символов оставляем.
        if t and t not in _ADDRESS_NOISE and (len(t) > 1 or t.isdigit())
    }


def _address_hint_matches(target: str | None, candidate: str | None) -> bool:
    """True, если адреса делят хотя бы два значимых токена (улица + дом)."""
    a = _address_tokens(target)
    b = _address_tokens(candidate)
    return len(a & b) >= 2


@dataclass
class Candidate:
    """Карточка-кандидат из выдачи внешнего справочника."""
    name: str
    inn: str | None = None
    city: str | None = None
    address: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class MatchOutcome:
    """Итог сопоставления лида с выдачей."""
    matched: bool = False
    score: float = 0.0
    match_reason: str = "not_found"
    candidate: Candidate | None = None


def match_candidates(
    target_name: str,
    target_city: str | None,
    target_inn: str,
    target_address: str | None,
    candidates: list[Candidate],
    min_score: float = MIN_MATCH_SCORE,
) -> MatchOutcome:
    """Выбрать карточку, которая точно принадлежит нашему лиду.

    Args:
        target_name: название компании из DaData.
        target_city: город лида (None для батча без `locationQuery`).
        target_inn: ИНН лида — единственный железный признак.
        target_address: адрес лида из DaData (подсказка для правила 3).
        candidates: карточки из выдачи актора.
        min_score: порог принятия (по умолчанию 0.8).

    Returns:
        MatchOutcome. `matched=False` по умолчанию: молчаливого «взять первый»
        не бывает — либо совпадение доказано, либо контакты не берём.
    """
    if not candidates:
        return MatchOutcome()

    # Правило 1: ИНН — сильнее всего, правило сети на него не распространяется.
    for cand in candidates:
        if cand.inn and str(cand.inn) == str(target_inn):
            return MatchOutcome(
                matched=True, score=1.0, match_reason="inn_exact", candidate=cand
            )

    target_norm = normalize_company_name(target_name)
    if not target_norm:
        return MatchOutcome(match_reason="rejected_low_score")

    # Правило сети: несколько кандидатов с одинаковым нормализованным
    # названием при неподтверждённом ИНН — филиалы, отбой.
    same_name = [
        c for c in candidates
        if normalize_company_name(c.name) == target_norm
    ]
    if len(same_name) > 1:
        return MatchOutcome(match_reason="rejected_network")

    target_city_norm = _normalize_city(target_city)

    # «Похожий кандидат вообще был» — чтобы отличить «не нашли» от «нашли, но
    # не наш»: в батче выдача общая на всю пачку, и у чужих лидов в ней
    # родственных карточек нет вовсе.
    seen_similar = any(
        similarity(normalize_company_name(c.name), target_norm) >= FUZZY_THRESHOLD
        for c in candidates
    )

    best: MatchOutcome = MatchOutcome(
        match_reason="rejected_low_score" if seen_similar else "not_found"
    )
    for cand in candidates:
        cand_norm = normalize_company_name(cand.name)
        if not cand_norm:
            continue
        city_ok = _city_matches(target_city_norm, cand.city)
        if not city_ok:
            # Без совпадения города имя ничего не доказывает (тёзки в разных городах).
            continue
        if cand_norm == target_norm:
            score = 0.8
        elif (
            similarity(cand_norm, target_norm) >= FUZZY_THRESHOLD
            and _address_hint_matches(target_address, cand.address)
        ):
            score = 0.8
        else:
            continue
        if score > best.score:
            best = MatchOutcome(
                matched=score >= min_score,
                score=score,
                match_reason="name_city" if score >= min_score else "rejected_low_score",
                candidate=cand,
            )
    return best
