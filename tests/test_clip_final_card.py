"""Финальная карточка клипа: поздравление поверх размытого кадра.

Идея Михаила 24.09.2026: вместо застывшего последнего кадра показать
титр с поводом и именами — «как карточка-напоминание, о чём это». Ею же
закрывается хвост длинной песни, когда сцены кончились.

Рисуем СВОИМИ силами через ffmpeg: видеомодель читаемых букв не даёт
(проба 20.07.2026 — UI телефона выходил размытыми плашками), а текст в
кадре от неё считается браком.
"""
import pytest

from backend.agents.content.factory import clip_pipeline as cp


# --- Текст карточки ----------------------------------------------------


@pytest.mark.parametrize("event,names,expected", [
    ("день рождения", ["Сергей"], "С днём рождения, Сергей!"),
    ("юбилей", ["Анна"], "С юбилеем, Анна!"),
    ("годовщина свадьбы", ["Анна", "Максим"],
     "С годовщиной свадьбы, Анна и Максим!"),
])
def test_card_text_is_a_greeting(event, names, expected):
    """Повод превращается в поздравление, имена подставляются.

    Повод приходит свободным текстом из анкеты («день рождения»), а на
    карточке должно стоять обращение — «С днём рождения, Сергей!».
    """
    assert cp.build_card_text(event, names) == expected


def test_card_text_without_names():
    """Без имён — только повод, без висящей запятой."""
    assert cp.build_card_text("день рождения", []) == "С днём рождения!"


def test_card_text_lists_many_names():
    """Трое и больше: перечисление через запятую, последний через «и»."""
    got = cp.build_card_text("новый год", ["Аня", "Максим", "Лена"])
    assert "Аня, Максим и Лена" in got


def test_unknown_event_falls_back_to_neutral():
    """Незнакомый повод не ломает карточку.

    Повод пишет человек, и там бывает что угодно («наш поход на Эльбрус»).
    Склонять это нельзя, поэтому уходим в нейтральное поздравление —
    пустая карточка была бы хуже.
    """
    got = cp.build_card_text("наш поход на Эльбрус", ["Сергей"])
    assert "Сергей" in got
    assert got.strip()
    # Кривого «С наш поход на Эльбрус, Сергей!» быть не должно.
    assert not got.startswith("С наш ")


def test_card_text_is_short_enough_for_screen():
    """Текст влезает в кадр 720×1280: длинный повод обрезается."""
    got = cp.build_card_text("годовщина свадьбы", ["Александра", "Владислав"])
    assert len(got) <= 70, f"строка не влезет в кадр: {got}"


def test_card_text_escapes_ass_specials():
    """Спецсимволы ASS экранируются — иначе титр разъедется.

    Имя приходит от пользователя, и фигурная скобка в ASS открывает
    управляющий блок: текст после неё просто исчезнет с экрана.
    """
    got = cp.build_card_text("день рождения", ["Сер{gey}"])
    assert "{" not in got and "}" not in got


# --- Сборка карточки ---------------------------------------------------


def test_card_cmd_blurs_background(tmp_path):
    """Фон — размытый кадр из клипа, а не чёрная заливка."""
    cmd = cp.build_final_card_cmd("frame.png", "С праздником!", 6.0,
                                  str(tmp_path / "out.mp4"))
    joined = " ".join(cmd)
    assert "boxblur" in joined or "gblur" in joined


def test_card_cmd_draws_the_text(tmp_path):
    """Текст действительно попадает в титр.

    Печатается он через ASS (фильтр `subtitles=`), а не drawtext: этим
    фильтром уже прожигаются титры каждого клипа, значит он в образе
    заведомо есть, а drawtext собран не во всякой сборке ffmpeg.
    """
    dest = str(tmp_path / "out.mp4")
    cmd = cp.build_final_card_cmd("frame.png", "С праздником!", 6.0, dest)
    joined = " ".join(cmd)
    assert "subtitles=" in joined
    ass = tmp_path / "out.ass"
    assert ass.exists(), "ASS-файл карточки не создан"
    assert "С праздником!" in ass.read_text(encoding="utf-8")


def test_card_cmd_has_duration(tmp_path):
    """Длительность карточки задана явно."""
    cmd = cp.build_final_card_cmd("frame.png", "Текст", 6.0,
                                  str(tmp_path / "out.mp4"))
    assert "6.0" in " ".join(cmd) or "-t" in cmd


def test_card_cmd_is_silent(tmp_path):
    """Карточка немая: звук даёт трек песни, идущий поверх всего клипа."""
    cmd = cp.build_final_card_cmd("frame.png", "Текст", 6.0,
                                  str(tmp_path / "out.mp4"))
    joined = " ".join(cmd)
    assert "anullsrc" in joined, "нет звуковой дорожки — concat развалится"


def test_no_event_means_no_card():
    """Без повода карточки нет вовсе.

    «С праздником!» ни о чём не напоминает, а смысл карточки как раз в
    том, чтобы назвать повод. Пустой повод возвращает пустую строку, и
    хвост уходит в прежний наезд по кадру.
    """
    assert cp.build_card_text("", ["Сергей"]) == ""
    assert cp.build_card_text("   ", []) == ""
    assert cp.build_card_text(None, ["Сергей"]) == ""


def test_card_cmd_escapes_ass_path(tmp_path):
    """Путь к ASS экранируется внутри filtergraph.

    Двоеточие там разделяет параметры фильтра, запятая — сами фильтры:
    путь с ними развалил бы цепочку, и клип упал бы на последнем шаге,
    после всех оплаченных генераций.
    """
    weird = tmp_path / "a,b" / "out.mp4"
    weird.parent.mkdir()
    cmd = cp.build_final_card_cmd("frame.png", "Текст", 6.0, str(weird))
    vf = cmd[cmd.index("-vf") + 1]
    # Запятая пути не должна выглядеть как разделитель фильтров.
    assert "\\," in vf, f"запятая в пути не экранирована: {vf}"
