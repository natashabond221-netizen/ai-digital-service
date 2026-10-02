"""Метрика песни: жанровые каркасы размера и счётчик слогов.

Зачем. Прод-жалоба 2026-08-13: текст выходит «суховатым» — LLM пишет
рифмованную прозу с рваной длиной строк, и она не ложится на бит. Промпт
просил «текст песни», но не задавал НИ размера, НИ схемы рифмовки.

Что здесь. Каркас на жанр (сколько строк в куплете, сколько слогов в строке
куплета и припева, схема рифм) + счётчик слогов, которым мы ПРОВЕРЯЕМ, что
LLM каркас выдержал.

Два решения, за которые стоит держаться:

1. Припев НЕ равен куплету по размеру. Единый размер на всю песню (частый
   совет «выровняй всё в 11 слогов») даёт ровный, но монотонный текст: куплет
   и припев звучат одинаково, подъёма нет. Контраст размеров и есть подъём.
2. Слоги — не единственное, что держит ритм; ударный каркас важнее. Две строки
   по 11 слогов поются по-разному, если ударения падают в разных местах.
   Поэтому каркас задаёт И размер, И тип стопы (где ударения), а счётчик слогов
   ловит лишь грубые выбросы — строки, которые не влезут ни в какую укладку.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Слог в русском = гласная, счёт точный. Латиница НЕ включена намеренно: там
# гласная ≠ слог (немая «e» в Love, «y» в Story), и её счёт по русскому правилу
# завышал бы длину строки. Англицизмы в текстах редки, эвристики под них не
# окупаются — такая строка просто считается чуть короче.
_VOWELS = set("аеёиоуыэюяАЕЁИОУЫЭЮЯ")

# Строки, которые не являются текстом песни: Suno-теги и словесные метки.
_STRUCTURAL = re.compile(
    r"^\s*(\[.*\]|куплет|припев|бридж|аутро|интро|verse|chorus|intro|outro|bridge|drop)",
    re.I)

# Допуск по слогам: ±1 слог певец «проглатывает» без ущерба для укладки,
# больше — уже спотыкание.
METER_TOLERANCE = 1


@dataclass(frozen=True)
class Meter:
    """Ритмический каркас куплета и припева под жанр.

    Attributes:
        verse_lines: строк в куплете.
        verse_syllables: слогов в строке куплета.
        chorus_lines: строк в припеве.
        chorus_syllables: слогов в строке припева (намеренно ≠ куплету).
        rhyme_verse: схема рифмовки куплета ("ABAB"/"AABB"/...).
        rhyme_chorus: схема рифмовки припева.
        foot: тип стопы словами — куда падают ударения.
    """

    verse_lines: int
    verse_syllables: int
    chorus_lines: int
    chorus_syllables: int
    rhyme_verse: str
    rhyme_chorus: str
    foot: str


# Каркасы под жанры UI (ключи = GENRE_STYLES в media_config).
# Логика подбора: чем быстрее и плотнее жанр, тем длиннее строка куплета;
# припев везде КОРОЧЕ куплета — короткая строка поётся шире и запоминается.
_BALLAD = Meter(
    verse_lines=4, verse_syllables=11, chorus_lines=4, chorus_syllables=9,
    rhyme_verse="ABAB", rhyme_chorus="AABB",
    foot="трёхсложная стопа (амфибрахий): ударения на 2-м, 5-м, 8-м, 11-м слоге",
)
_POP = Meter(
    verse_lines=4, verse_syllables=10, chorus_lines=4, chorus_syllables=8,
    rhyme_verse="ABAB", rhyme_chorus="AABB",
    foot="двусложная стопа (хорей): ударения на нечётных слогах — 1, 3, 5, 7, 9",
)
_DANCE = Meter(
    verse_lines=4, verse_syllables=8, chorus_lines=4, chorus_syllables=6,
    rhyme_verse="AABB", rhyme_chorus="AABB",
    foot="ровный хорей под бит: ударения на 1, 3, 5, 7 слоге — строка ложится на 4 доли",
)
_RAP = Meter(
    verse_lines=8, verse_syllables=14, chorus_lines=4, chorus_syllables=8,
    rhyme_verse="AABB", rhyme_chorus="AABB",
    foot="ударения на 1, 4, 7, 10, 13 слоге — 4 сильные доли на строку, между ними речитатив",
)
_GROOVE = Meter(
    verse_lines=4, verse_syllables=12, chorus_lines=4, chorus_syllables=9,
    rhyme_verse="ABAB", rhyme_chorus="AABB",
    foot="ударения на 1, 4, 7, 10 слоге — синкопа, доля чуть сдвинута назад",
)
_ROCK = Meter(
    verse_lines=4, verse_syllables=10, chorus_lines=4, chorus_syllables=7,
    rhyme_verse="AABB", rhyme_chorus="AABB",
    foot="ямб: ударения на чётных слогах — 2, 4, 6, 8, 10, строка бьёт в долю",
)
_CHILL = Meter(
    verse_lines=4, verse_syllables=9, chorus_lines=4, chorus_syllables=7,
    rhyme_verse="ABAB", rhyme_chorus="AABB",
    foot="мягкий хорей, ударения на нечётных слогах, без резких акцентов",
)

METERS: dict[str, Meter] = {
    "chanson": _BALLAD,
    "jazz":    _GROOVE,
    "rnb":     _GROOVE,
    "pop":     _POP,
    "rock":    _ROCK,
    "rap":     _RAP,
    "phonk":   _RAP,
    "club":    _DANCE,
    "techno":  _DANCE,
    "house":   _DANCE,
    "trance":  _DANCE,
    "lofi":    _CHILL,
    # Жанры 02.10.2026: баллада и гитара — длинная напевная строка,
    # эстрада — поп, танцевальная поп и детская — короткая строка под бит.
    "ballad":    _BALLAD,
    "acoustic":  _BALLAD,
    "estrada80": _POP,
    "dancepop":  _DANCE,
    "kids":      _DANCE,
}
METER_FALLBACK = _POP


def meter_for(genre: str | None) -> Meter:
    """Возвращает каркас под жанр, с фолбэком в поп.

    Args:
        genre: id жанра из UI ("chanson", "rap", ...); может быть пустым.

    Returns:
        Meter — каркас жанра либо METER_FALLBACK.
    """
    return METERS.get((genre or "").strip().lower(), METER_FALLBACK)


def count_syllables(line: str) -> int:
    """Считает слоги в строке: в русском слог = гласная.

    Args:
        line: строка текста песни.

    Returns:
        Число слогов (0 для пустой строки или строки без гласных).
    """
    return sum(1 for ch in (line or "") if ch in _VOWELS)


def scan_lyrics(lyrics: str) -> list[tuple[str, int]]:
    """Замеряет каждую содержательную строку текста.

    Пропускает пустые строки и структурные метки ([verse], «Припев:»).

    Args:
        lyrics: текст песни (чистый или с тегами).

    Returns:
        Список (строка, число слогов) в порядке следования.
    """
    out: list[tuple[str, int]] = []
    for raw in (lyrics or "").splitlines():
        line = raw.strip()
        if not line or _STRUCTURAL.match(line):
            continue
        out.append((line, count_syllables(line)))
    return out


def off_meter_lines(
    scanned: list[tuple[str, int]], *, target: int, tolerance: int = METER_TOLERANCE,
) -> list[tuple[str, int]]:
    """Отбирает строки, выбившиеся из размера больше допуска.

    Args:
        scanned: результат scan_lyrics.
        target: целевое число слогов в строке.
        tolerance: допустимое отклонение в слогах.

    Returns:
        Подсписок строк, отклонившихся сильнее допуска.
    """
    return [(line, n) for line, n in scanned if abs(n - target) > tolerance]
