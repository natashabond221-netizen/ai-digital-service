"""Сборка пословных таймкодов Suno в строки субтитров.

Данные — РЕАЛЬНЫЙ ответ живой пробы 2026-08-04 (88 слов): вокал идёт с
14.362 по 95.027 с, а код ставил первый титр на 0.000 и делил хронометраж
клипа равными кусками.
"""
import math

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.clip_pipeline import (subtitle_lines,
                                                          timings_to_lines)
from tests.test_suno_timings import real_response


def aligned() -> list[dict]:
    """Пословные тайминги живой пробы."""
    return real_response()["data"]["alignedWords"]


def test_first_line_starts_at_vocal_not_zero():
    """Первая строка начинается с ВОКАЛА (~14.4 с), а не с нуля.

    Ровно та прод-жалоба, ради которой всё делается: 14 секунд интро титры
    ехали по пустому проигрышу.
    """
    lines = timings_to_lines(aligned())

    assert lines
    assert lines[0]["start"] == 14.362
    assert lines[-1]["end"] == 95.027


def test_lines_carry_word_timings_for_karaoke():
    """Строка несёт СЛОВА с их таймингами — под караоке-подсветку.

    Ревью 2026-08-13: Михаил просил бегущую строку, где слово гаснет по
    мере пропевания. Suno отдаёт тайминги на каждое слово, но они
    схлопывались в строку и пословная разбивка терялась.
    """
    aligned = [
        {"word": "Четырнадцать ", "startS": 1.0, "endS": 1.6},
        {"word": "лет ", "startS": 1.6, "endS": 2.0},
        {"word": "наш\n", "startS": 2.0, "endS": 2.4},
    ]

    lines = timings_to_lines(aligned)

    assert len(lines) == 1
    words = lines[0]["words"]
    assert [w["text"] for w in words] == ["Четырнадцать", "лет", "наш"]
    assert words[0]["start"] == 1.0 and words[0]["end"] == 1.6
    assert words[2]["end"] == 2.4


def test_service_markers_do_not_reach_subtitles():
    """Разметка Suno в титры не попадает.

    Метки приезжают ДВУМЯ способами: приклеенной к слову
    (`'[intro]\\nДогорал '`) и разорванной между словами (`'...\\n\\n['` +
    `'drop]\\n\\n\\n('`). Чистка по одному слову ловит только первый.
    """
    lines = timings_to_lines(aligned())
    joined = " ".join(ln["text"] for ln in lines)

    for marker in ("intro", "verse", "chorus", "bridge", "drop", "outro"):
        assert marker not in joined.lower(), f"метка {marker} утекла в титры"
    assert "[" not in joined and "]" not in joined


def test_marker_debris_does_not_become_a_subtitle():
    """После вырезанной метки не остаётся титра из одних скобок.

    В живых данных `[drop]` стоит между скобками: `'летит...\\n\\n['` +
    `'drop]\\n\\n\\n('`. Уберёшь метку — строка `'('` останется титром и
    вылезет на экран видимым мусором.
    """
    lines = timings_to_lines(aligned())

    for ln in lines:
        assert any(ch.isalnum() for ch in ln["text"]), \
            f"титр без единой буквы: {ln['text']!r}"


def test_real_song_text_survives():
    """Слова песни на месте — чистка меток не съела содержимое."""
    lines = timings_to_lines(aligned())
    joined = " ".join(ln["text"] for ln in lines)

    assert "Догорал" in joined
    assert "Последний" in joined


def test_lines_follow_actual_singing():
    """Строки идут по возрастанию, не перекрываются, длина у всех разная.

    Равномерная раскладка давала всем строкам одинаковый span — здесь
    длинная строка обязана висеть дольше короткой.
    """
    lines = timings_to_lines(aligned())

    for ln in lines:
        assert ln["start"] < ln["end"]
    for prev, nxt in zip(lines, lines[1:]):
        assert prev["start"] <= nxt["start"]
        assert prev["end"] <= nxt["start"], "субтитры наложились друг на друга"

    spans = {round(ln["end"] - ln["start"], 3) for ln in lines}
    assert len(spans) > 1, "все строки одной длины — это равномерная раскладка"


def test_words_out_of_order_are_sorted():
    """Порядок слов в массиве не гарантирован — сортируем по startS."""
    words = aligned()
    shuffled = list(reversed(words))

    lines = timings_to_lines(shuffled)

    assert lines[0]["start"] == 14.362
    for prev, nxt in zip(lines, lines[1:]):
        assert prev["start"] <= nxt["start"]


def test_broken_numbers_are_dropped_not_crash():
    """Битые числа отбраковываются, остальные строки едут.

    startS/endS идут прямо в тайм-код ASS: отрицательное, NaN или
    end <= start дают невалидный файл, и клип падает на ПОСЛЕДНЕМ шаге —
    после всех оплаченных генераций.
    """
    good = [{"word": "Хорошая строка\n", "startS": 10.0, "endS": 12.0}]
    broken = [
        [{"word": "Отрицательная\n", "startS": -5.0, "endS": 2.0}],
        [{"word": "Не число\n", "startS": "рано", "endS": 2.0}],
        [{"word": "Пусто\n", "startS": None, "endS": 2.0}],
        [{"word": "NaN\n", "startS": float("nan"), "endS": 2.0}],
        [{"word": "Бесконечность\n", "startS": 1.0, "endS": float("inf")}],
        [{"word": "Обратный интервал\n", "startS": 9.0, "endS": 3.0}],
        [{"word": "Нулевой интервал\n", "startS": 4.0, "endS": 4.0}],
    ]

    for bad in broken:
        lines = timings_to_lines(bad + good)
        texts = [ln["text"] for ln in lines]
        assert texts == ["Хорошая строка"], f"брак пролез: {bad}"
        for ln in lines:
            assert math.isfinite(ln["start"]) and math.isfinite(ln["end"])
            assert ln["start"] >= 0


def test_all_lines_broken_gives_none():
    """Ни одной годной строки → None, вызывающий уйдёт в фолбэк целиком."""
    assert timings_to_lines([{"word": "плохо\n", "startS": -1.0,
                              "endS": -2.0}]) is None
    assert timings_to_lines([]) is None
    assert timings_to_lines([{"word": "[intro]\n", "startS": 1.0,
                              "endS": 2.0}]) is None, "остались одни метки"


def test_garbage_input_does_not_crash():
    """Неузнаваемая структура не роняет сборку — возвращается None."""
    assert timings_to_lines([{"нет": "ключей"}]) is None
    assert timings_to_lines(["строка вместо словаря"]) is None
    assert timings_to_lines([{"word": None, "startS": 1.0, "endS": 2.0}]) is None


# --- Задача 6: subtitle_lines с таймкодами и обрезкой по длине клипа ---

LYRICS = "\n".join(["Первая строка", "Вторая строка", "Третья строка"])


def test_subtitle_lines_uses_timings_when_given():
    """С таймкодами субтитры идут по ПЕНИЮ, а не с нуля равными кусками."""
    timings = timings_to_lines(aligned())

    subs = subtitle_lines(LYRICS, scenes=8, timings=timings)

    assert subs[0]["start"] == 14.362, "первый титр ждёт начала вокала"
    assert subs[0]["text"] == "Догорал третий день,"
    # Текст берётся из таймкодов: это то, что реально спето.
    assert "Первая строка" not in [s["text"] for s in subs]


def test_subtitle_lines_falls_back_without_timings():
    """Без таймкодов — прежняя равномерная раскладка, байт в байт."""
    assert subtitle_lines(LYRICS, scenes=6, timings=None) == \
        subtitle_lines(LYRICS, scenes=6)

    subs = subtitle_lines(LYRICS, scenes=6, timings=None)
    assert subs[0]["start"] == 0
    assert subs[-1]["end"] == 6 * cfg.CLIP_SCENE_SEC


def test_subtitle_lines_trims_tail_beyond_clip():
    """Хвост песни за границей клипа отбрасывается, а не пропадает молча.

    Шкала таймкодов — по ПЕСНЕ, шкала клипа — сцены*15. Замерено на пробе:
    вокал идёт до 95.027 с, клип из 6 сцен длится 90 с — 7 слов за
    границей. Раскадровку даёт LLM (6-8 сцен), так что случай реальный.
    """
    timings = timings_to_lines(aligned())
    limit = 6 * cfg.CLIP_SCENE_SEC

    subs = subtitle_lines(LYRICS, scenes=6, timings=timings)

    assert subs, "обрезка не должна съедать всё"
    for s in subs:
        assert s["start"] < limit, "титр начинается за концом клипа"
        assert s["end"] <= limit, "титр висит за концом клипа"
        assert s["start"] < s["end"]
    # При 8 сценах (120 с) обрезать нечего — хвост на месте.
    full = subtitle_lines(LYRICS, scenes=8, timings=timings)
    assert len(full) > len(subs)


def test_subtitle_lines_clips_line_straddling_the_edge():
    """Строка на стыке: end подрезан, start < end сохраняется."""
    # Строка начинается внутри клипа из одной сцены и кончается за ним.
    inside = cfg.CLIP_SCENE_SEC - 5.0
    timings = [{"start": inside, "end": cfg.CLIP_SCENE_SEC + 5.0,
                "text": "через край"}]

    subs = subtitle_lines(LYRICS, scenes=1, timings=timings)

    assert len(subs) == 1
    assert subs[0]["start"] == inside
    assert subs[0]["end"] == float(cfg.CLIP_SCENE_SEC), \
        "конец подрезан по длине клипа"
    assert subs[0]["start"] < subs[0]["end"]


def test_subtitle_lines_empty_timings_fall_back():
    """Пустой список таймкодов — не повод остаться без субтитров."""
    subs = subtitle_lines(LYRICS, scenes=6, timings=[])

    assert [s["text"] for s in subs] == ["Первая строка", "Вторая строка",
                                         "Третья строка"]


def test_subtitle_lines_all_timings_beyond_clip_fall_back():
    """Все строки за границей клипа → равномерный фолбэк, не пустота.

    Иначе клип из одной сцены по длинной песне остался бы вообще без
    титров — хуже, чем рассинхрон.
    """
    timings = [{"start": 100.0, "end": 110.0, "text": "далеко за клипом"}]

    subs = subtitle_lines(LYRICS, scenes=1, timings=timings)

    assert [s["text"] for s in subs] == ["Первая строка", "Вторая строка",
                                         "Третья строка"]


# --- Первое слово секции не отрывается от строки (прод 2026-10-01) ---

def test_section_first_word_stays_with_its_line():
    """Метка секции несёт перенос ПЕРЕД словом — строку он не обрывает.

    Suno приклеивает метку к первому слову секции: `'[chorus]\\nПоследний '`.
    Перенос стоит ДО слова, а строка резалась ПОСЛЕ него — первое слово
    каждой секции висело отдельным титром ~0.5 с. В живых данных так
    отрывались «Догорал», «Танцуем», «Последний», «Танцы».
    """
    texts = [ln["text"] for ln in timings_to_lines(aligned())]

    assert "Догорал третий день," in texts
    assert "Танцуем под бит ночи," in texts
    assert "Последний день лета, последний рассвет," in texts
    assert "Танцы до утра," in texts
    for lone in ("Догорал", "Танцуем", "Последний", "Танцы"):
        assert lone not in texts, f"«{lone}» оторвалось отдельной строкой"


def test_chorus_line_with_address_is_not_split():
    """«Мама ТОня, пироги на стол» в начале припева — одна строка.

    Реконструкция прод-жалобы по форме живых данных: сами alignedWords
    того клипа в репозиторий не сохранены.
    """
    aligned_words = [
        {"word": "домой.\n\n", "startS": 10.0, "endS": 11.0},
        {"word": "[chorus]\nМама ", "startS": 11.2, "endS": 11.7},
        {"word": "ТОня, ", "startS": 11.8, "endS": 12.3},
        {"word": "пироги ", "startS": 12.4, "endS": 12.9},
        {"word": "на ", "startS": 13.0, "endS": 13.1},
        {"word": "стол\n", "startS": 13.2, "endS": 14.0},
    ]

    lines = timings_to_lines(aligned_words)

    assert [ln["text"] for ln in lines] == ["домой.",
                                            "Мама ТОня, пироги на стол"]
    assert lines[1]["start"] == 11.2
    assert [w["text"] for w in lines[1]["words"]][0] == "Мама"


def test_punctuation_only_word_sticks_to_next_word():
    """«(» после `[drop]` прилипает к следующему слову и его таймингу.

    В живых данных `'drop]\\n\\n\\n('` — отдельное «слово» из одной скобки
    со своим таймингом на проигрыше. Отдельным словом караоке оно давало
    «( Пусть» и поднимало строку на ~0.7 с раньше вокала.
    """
    lines = timings_to_lines(aligned())
    line = next(ln for ln in lines if ln["text"].startswith("(Пусть"))

    first = line["words"][0]
    assert first["text"] == "(Пусть"
    assert line["start"] == first["start"] == 89.218
    assert all(any(ch.isalnum() for ch in w["text"]) for w in line["words"])
