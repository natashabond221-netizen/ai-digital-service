"""Субтитры по хронометражу сцен, а не по строке на сцену."""
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.clip_pipeline import subtitle_lines

LYRICS = """[verse]
Сегодня в доме шум и свет
Друзья приехали на праздник
Мы собрались не просто так
Сегодня твой особый день

[chorus]
С днём рождения, родной
Мы сегодня все с тобой
Пусть сбывается мечта
Впереди ещё года
"""


def test_every_lyric_line_reaches_subtitles():
    """Ни одна строка песни не теряется.

    Прежний `_subtitle_scenes` клал по строке НА СЦЕНУ: при 6 сценах и 20
    строках 14 строк пропадали, а каждая висела по 15 секунд.
    """
    subs = subtitle_lines(LYRICS, scenes=6)
    texts = [s["text"] for s in subs]

    assert len(texts) == 8, "восемь содержательных строк песни"
    assert "Сегодня в доме шум и свет" in texts
    assert "Впереди ещё года" in texts


def test_service_markers_are_dropped():
    """Разметка Suno [verse]/[chorus] в кадр не попадает."""
    subs = subtitle_lines(LYRICS, scenes=6)
    assert all("[" not in s["text"] for s in subs)


def test_lines_spread_over_whole_clip():
    """Строки распределены по хронометражу, а не по одной на сцену."""
    subs = subtitle_lines(LYRICS, scenes=6)
    total = 6 * cfg.CLIP_SCENE_SEC

    assert subs[0]["start"] == 0
    assert subs[-1]["end"] <= total
    # 8 строк на 90 секунд — примерно по 11 с, а не по 15 с на сцену.
    spans = [s["end"] - s["start"] for s in subs]
    assert all(sp < cfg.CLIP_SCENE_SEC for sp in spans)


def test_subtitles_never_exceed_clip_length():
    """Субтитр не выходит за границу клипа — иначе ffmpeg рисует в пустоту."""
    for scenes in (6, 7, 8):
        subs = subtitle_lines(LYRICS, scenes=scenes)
        limit = scenes * cfg.CLIP_SCENE_SEC
        assert all(s["end"] <= limit for s in subs)
        assert all(s["start"] < s["end"] for s in subs)


def test_subtitles_do_not_overlap():
    """Строки идут встык: два субтитра разом наложились бы друг на друга."""
    subs = subtitle_lines(LYRICS, scenes=6)
    for prev, nxt in zip(subs, subs[1:]):
        assert prev["end"] <= nxt["start"]


def test_empty_lyrics_do_not_crash():
    """Пустой текст песни не роняет функцию — клип соберётся без субтитров."""
    assert subtitle_lines("", scenes=6) == []
    assert subtitle_lines("[verse]\n\n", scenes=6) == []


def test_many_lines_still_fit():
    """Длинная песня укладывается в хронометраж, ничего не теряя."""
    lyrics = "\n".join(f"Строка номер {i}" for i in range(40))
    subs = subtitle_lines(lyrics, scenes=6)

    assert len(subs) == 40
    assert subs[-1]["end"] <= 6 * cfg.CLIP_SCENE_SEC


# Живой текст из прода 2026-08-05: LLM размечает песню Markdown'ом, а не
# скобками Suno. Пользователь вычищал это руками перед каждым клипом.
LYRICS_MD = """**TITLE: Катенька, свети**

---

Катенька, смотри, как день играет,
Солнце в твоих глазах — ты зажигаешь.

**Припев:**
Катенька, свети, пусть мир заметит,
Твой смелый шаг, твой яркий след.

**Бридж:**
Мама шепчет: "Верь в мечты",

**Финал:**
С днём рождения, наша звезда,
"""


def test_markdown_section_markers_are_dropped():
    """Пометки секций от LLM (**Припев:**, TITLE, ---) в титры не идут."""
    texts = [s["text"] for s in subtitle_lines(LYRICS_MD, scenes=6)]

    assert texts == [
        "Катенька, смотри, как день играет,",
        "Солнце в твоих глазах — ты зажигаешь.",
        "Катенька, свети, пусть мир заметит,",
        "Твой смелый шаг, твой яркий след.",
        'Мама шепчет: "Верь в мечты",',
        "С днём рождения, наша звезда,",
    ]


def test_bare_title_marker_is_dropped():
    """`TITLE: Агатовые сны` БЕЗ звёздочек в титры не идёт.

    Прод 2026-08-13, песня «Агатовые сны»: LLM положила заголовок и в
    draft.title, и первой строкой lyrics, но без Markdown-разметки.
    `**TITLE: ...**` фильтр ловил, голый — нет, и метка уезжала первой
    строкой титров. Клип идёт в подарок жене на годовщину: служебная
    надпись на экране недопустима.
    """
    lyrics = ("TITLE: Агатовые сны\n\n"
              "Четырнадцать лет — наш агатовый свет,\n"
              "Как кольца, сплелись наши судьбы в сюжет.\n")

    texts = [s["text"] for s in subtitle_lines(lyrics, scenes=2)]

    assert texts == [
        "Четырнадцать лет — наш агатовый свет,",
        "Как кольца, сплелись наши судьбы в сюжет.",
    ]


def test_lyric_lines_with_section_words_survive():
    """Слово «припев» ВНУТРИ песни не делает строку служебной.

    Узкое место фильтра: строка выбрасывается, только если она выделена
    разметкой или это голый заголовок с двоеточием. «Припев наш звучит над
    городом» — поющаяся строка, и терять её нельзя.
    """
    lyrics = (
        "Припев наш звучит над городом\n"
        "Мы пели куплет до рассвета\n"
        "Финал истории близко\n"
        "Интро в наушниках играет\n"
    )
    assert len(subtitle_lines(lyrics, scenes=6)) == 4


def test_numbered_section_headers_are_dropped():
    """«Куплет 2:» и «[Verse 1]» — служебные, даже без звёздочек."""
    lyrics = "Куплет 2:\nСолнце в твоих глазах\n[Verse 1]\nМы собрались не зря\n"
    texts = [s["text"] for s in subtitle_lines(lyrics, scenes=6)]

    assert texts == ["Солнце в твоих глазах", "Мы собрались не зря"]


def test_markdown_emphasis_inside_line_is_unwrapped():
    """Выделение ВНУТРИ строки снимается, а сама строка поётся и остаётся."""
    subs = subtitle_lines("Ты — наш **бриллиант**, наш яркий сон.", scenes=6)

    assert [s["text"] for s in subs] == ["Ты — наш бриллиант, наш яркий сон."]
