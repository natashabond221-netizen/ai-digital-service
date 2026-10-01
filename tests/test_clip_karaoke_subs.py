"""Караоке-титры клипа: слово подсвечивается в момент, когда его поют.

Ревью Михаила 2026-08-13: «нужно сделать их караоке, чтобы они пропадали
с каждым прочитанным словом» — строка целиком в такт песни не бежит.
"""
from backend.agents.content.factory.assembler import build_karaoke_ass

LINE = {
    "start": 1.0, "end": 2.4, "text": "Четырнадцать лет наш",
    "words": [
        {"text": "Четырнадцать", "start": 1.0, "end": 1.6},
        {"text": "лет", "start": 1.6, "end": 2.0},
        {"text": "наш", "start": 2.0, "end": 2.4},
    ],
}


def test_karaoke_tags_match_word_durations():
    """Каждое слово получает \\k в сотых долях секунды.

    ASS-тег `{\\kNN}` держит подсветку NN сотых. 0.6 с → 60.
    """
    ass = build_karaoke_ass([LINE])

    assert r"{\k60}Четырнадцать" in ass
    assert r"{\k40}лет" in ass
    assert r"{\k40}наш" in ass


def test_gap_before_first_word_is_padded():
    """Пауза между началом строки и первым словом — тоже \\k.

    Иначе подсветка стартует раньше вокала и уезжает на всю строку.
    """
    line = dict(LINE, start=0.5)
    ass = build_karaoke_ass([line])

    # 1.0 - 0.5 = 0.5 c → пустой слог на 50 сотых перед первым словом.
    assert r"{\k50}{\k60}Четырнадцать" in ass


def test_line_without_words_falls_back_to_plain_text():
    """Строка без пословных таймингов остаётся обычным титром.

    Старые песни идут без alignedWords: клип обязан собраться и для них,
    просто без караоке.
    """
    ass = build_karaoke_ass([{"start": 1.0, "end": 2.0, "text": "Просто строка"}])

    assert "Просто строка" in ass
    assert r"\k" not in ass


def test_karaoke_style_defines_both_colours():
    """Стиль задаёт цвет спетого и неспетого — иначе подсветки не видно.

    SecondaryColour — «ещё не спето», PrimaryColour — «уже спето».
    """
    ass = build_karaoke_ass([LINE])

    assert "SecondaryColour" in ass
    assert "Karaoke" in ass


def test_empty_input_still_valid_ass():
    """Пустой список не должен давать битый файл — ffmpeg отверг бы клип."""
    ass = build_karaoke_ass([])

    assert "[Script Info]" in ass
    assert "[Events]" in ass


def test_assemble_clip_writes_karaoke_subs(tmp_path):
    """Клип прожигает КАРАОКЕ-титры, а не обычные.

    Сквозная проверка: тайминги Suno с пословной разбивкой доходят от
    assemble_clip до .ass с тегами \\k.
    """
    import asyncio
    from unittest.mock import AsyncMock, patch

    from backend.agents.content.factory import clip_pipeline as cp

    written = {}
    real_write = __import__("pathlib").Path.write_text

    def spy_write(self, data, **kw):
        if self.suffix == ".ass":
            written["ass"] = data
        return real_write(self, data, **kw)

    videos = [{"index": 0, "path": "http://v/0.mp4", "status": "done"}]
    timings = [dict(LINE)]

    with patch.object(cp, "_run_ffmpeg", new=lambda cmd: None), \
         patch.object(cp, "_download", new=AsyncMock(side_effect=lambda u, d: d)), \
         patch.object(__import__("pathlib").Path, "write_text", spy_write):
        asyncio.run(cp.assemble_clip(videos, music_path="/m/song.mp3",
                                     lyrics="Четырнадцать лет наш",
                                     job_id="job-k", timings=timings))

    assert r"\k" in written.get("ass", ""), "титры должны быть караоке"


# --- Ударение заглавной гласной не утекает в титры (прод 2026-10-01) ---

def _stress_line(words: list[str]) -> dict:
    """Строка караоке из слов с равными таймингами по 0.5 с."""
    return {
        "start": 0.0, "end": 0.5 * len(words), "text": " ".join(words),
        "words": [{"text": w, "start": 0.5 * i, "end": 0.5 * (i + 1)}
                  for i, w in enumerate(words)],
    }


def test_stress_capitals_are_lowered_in_karaoke_words():
    """«ТОня», «пирОги» — пометка ударения, на экране «Тоня», «пироги».

    Михаил ставит ударение заглавной гласной в тексте песни: Suno так
    поёт правильно, но в титрах «ТОня» выглядит опечаткой.
    """
    ass = build_karaoke_ass([_stress_line(["Мама", "ТОня,", "пирОги"])])

    assert "}Тоня," in ass and "}пироги" in ass
    assert "ТОня" not in ass and "пирОги" not in ass


def test_stress_capitals_are_lowered_in_plain_line():
    """Строка без пословных таймингов (фолбэк) чистится так же."""
    ass = build_karaoke_ass([{"start": 1.0, "end": 2.0,
                              "text": "Мама ТОня, пирОги на стол"}])

    assert "Мама Тоня, пироги на стол" in ass


def test_abbreviations_and_single_letters_untouched():
    """Слово целиком из заглавных (≥2) — аббревиатура или крик, не ударение.

    «ТОНЯ» в припеве ударения не несёт (неизвестно, какая гласная), а
    «ДР», «МЧС», «ООО» испортить нельзя. Однобуквенные «В», «Я» — как есть.
    """
    ass = build_karaoke_ass([{"start": 1.0, "end": 2.0,
                              "text": "С ДР от МЧС и ООО, ТОНЯ! В Я"}])

    assert "С ДР от МЧС и ООО, ТОНЯ! В Я" in ass


def test_hyphen_and_apostrophe_parts_normalized_separately():
    """Дефис и апостроф делят слово: каждая часть чистится сама."""
    ass = build_karaoke_ass([{"start": 1.0, "end": 2.0,
                              "text": "Ростов-нА-Дону, ТОня-ТОнечка, д'АртаньЯн"}])

    assert "Ростов-на-Дону, Тоня-Тонечка, д'Артаньян" in ass
