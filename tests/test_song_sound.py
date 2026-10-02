"""Настройки звучания песни: ручки → стиль Suno, styleWeight, «Праздник» в тегере.

Основа — платная проба 02.10.2026 (outputs/suno-probe-2026-10-02/):
теги темпа/басов/инструментов и праздничные теги в тексте слышны,
styleWeight 0.85 делает песню дерзче.
"""
import asyncio
import uuid
from unittest.mock import AsyncMock, patch

import pytest

from backend.agents.content.factory import media_clients as mc
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.song_tagger import (
    TaggerChangedWordsError, build_tagger_prompt, check_tagged, song_tagger_node,
)
from backend.db.models import SongDraft
from tests.test_song_job import _factory, _fake_suno_client, _suno_result
from tests.test_studio_api import client  # noqa: F401 — фикстура


# --- стиль из ручек --------------------------------------------------------

def test_sound_tags_normal_gives_nothing():
    """Всё «как обычно» — стиль не меняется (старые черновики звучат как раньше)."""
    assert cfg.sound_style_tags(None) == []
    assert cfg.sound_style_tags({"tempo": "normal", "bass": "normal",
                                 "energy": "normal", "festive": "none",
                                 "instruments": []}) == []


def test_sound_tags_full_set_in_order():
    tags = cfg.sound_style_tags({
        "tempo": "fast", "bass": "strong", "energy": "strong",
        "festive": "full", "instruments": ["accordion", "strings"]})
    assert tags == [
        "fast tempo, 124 bpm", "heavy bass, punchy drums",
        "energetic, powerful, full band", "accordion", "strings",
        "hand claps, gang vocals", "live party atmosphere, crowd sing-along",
    ]


def test_sound_tags_soft_side():
    tags = cfg.sound_style_tags({"tempo": "slow", "bass": "soft",
                                 "energy": "soft", "festive": "some",
                                 "instruments": ["sax", "brass"]})
    assert tags == ["slow tempo, 75 bpm", "light bass",
                    "soft, intimate, sparse arrangement",
                    "saxophone", "brass section", "hand claps, gang vocals"]


def test_fit_style_cuts_on_comma_under_limit():
    style = ", ".join(f"tag{i:03d}" for i in range(300))   # ~2100 символов
    out = cfg.fit_style(style)
    assert len(out) <= cfg.STYLE_MAX_LEN
    assert not out.endswith(",") and not out.endswith(" ")
    assert style.startswith(out)
    assert out.split(", ")[-1].startswith("tag")            # тег не разрезан
    assert cfg.fit_style("pop, upbeat") == "pop, upbeat"


def test_style_weight_only_for_full_festive():
    assert cfg.sound_style_weight({"festive": "full"}) == 0.85
    assert cfg.sound_style_weight({"festive": "some"}) is None
    assert cfg.sound_style_weight(None) is None


# --- клиент Suno -------------------------------------------------------------

def test_generate_song_suno_sends_style_weight():
    _Client, captured = _fake_suno_client(
        {"data": {"status": "SUCCESS", "response": {"sunoData": [
            {"audioUrl": "http://a/1.mp3"}]}}})
    with patch.object(mc, "_client", lambda: _Client()):
        asyncio.run(mc.generate_song_suno(
            lyrics="x", style="pop", title="T", callback_url="cb",
            model="V5", max_wait=5, poll_interval=0, style_weight=0.85))
    assert captured["body"]["styleWeight"] == 0.85


def test_generate_song_suno_no_style_weight_by_default():
    _Client, captured = _fake_suno_client(
        {"data": {"status": "SUCCESS", "response": {"sunoData": [
            {"audioUrl": "http://a/1.mp3"}]}}})
    with patch.object(mc, "_client", lambda: _Client()):
        asyncio.run(mc.generate_song_suno(
            lyrics="x", style="pop", title="T", callback_url="cb",
            model="V5", max_wait=5, poll_interval=0))
    assert "styleWeight" not in captured["body"]


# --- song_job ---------------------------------------------------------------

def _run_job(sound):
    from backend.agents.content.factory import song_job as sj
    Session_ = _factory()
    def fac(): return Session_()
    s = fac()
    d = SongDraft(event="ДР", genre="pop", lyrics="x", heroes=[], guests=[],
                  mood="весёлая", sound=sound)
    s.add(d); s.commit()
    draft_id = str(d.id)
    jid = sj.create_song_job(draft_id, session_factory=fac)
    captured = {}

    async def _suno(**kw):
        captured.update(kw)
        return _suno_result("http://a/1.mp3")

    tagger = AsyncMock(return_value={"tagged_lyrics": "[verse] x"})
    with patch.object(sj, "generate_song_suno", side_effect=_suno), \
         patch.object(sj, "song_tagger_node", new=tagger), \
         patch.object(sj, "_download_track", new=AsyncMock(return_value="/m/1.mp3")):
        asyncio.run(sj.run_song_job(jid, draft_id, session_factory=fac))
    captured["tagger_kwargs"] = tagger.call_args.kwargs
    return captured


def test_run_song_job_sound_goes_after_genre_and_mood():
    c = _run_job({"tempo": "fast", "bass": "strong", "energy": "normal",
                  "festive": "full", "instruments": ["accordion"]})
    style = c["style"]
    assert style.startswith(cfg.GENRE_STYLES["pop"])
    assert style.index(cfg.MOOD_STYLE_TAGS["funny"]) < style.index("fast tempo")
    assert "heavy bass, punchy drums" in style and "accordion" in style
    assert c["style_weight"] == 0.85
    assert c["tagger_kwargs"]["festive"] == "full"


def test_run_song_job_without_sound_as_before():
    c = _run_job(None)
    assert c["style"] == f'{cfg.GENRE_STYLES["pop"]}, {cfg.MOOD_STYLE_TAGS["funny"]}'
    assert c["style_weight"] is None
    assert c["tagger_kwargs"]["festive"] == "none"


# --- API ---------------------------------------------------------------------

def _post_lyrics(client, **extra):
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "x", "title": "T"})):
        return client.post("/studio/song/lyrics", json={
            "event": "ДР", "genre": "pop", "heroes": [{"name": "Анна"}], **extra})


def _draft(r):
    from backend.db import session as sm
    s = sm.SessionLocal()
    d = s.get(SongDraft, uuid.UUID(r.json()["draft_id"]))
    s.close()
    return d


def test_lyrics_persists_sound(client):  # noqa: F811
    sound = {"tempo": "fast", "bass": "strong", "energy": "soft",
             "festive": "some", "instruments": ["piano", "strings"]}
    r = _post_lyrics(client, sound=sound)
    assert r.status_code == 200
    assert _draft(r).sound == sound


def test_lyrics_without_sound_keeps_null(client):  # noqa: F811
    r = _post_lyrics(client)
    assert r.status_code == 200
    assert _draft(r).sound is None


def test_lyrics_partial_sound_fills_defaults(client):  # noqa: F811
    r = _post_lyrics(client, sound={"tempo": "slow"})
    assert _draft(r).sound == {"tempo": "slow", "bass": "normal",
                               "energy": "normal", "festive": "none",
                               "instruments": []}


@pytest.mark.parametrize("bad", [
    {"tempo": "turbo"}, {"festive": "max"}, {"instruments": ["drums"]},
])
def test_lyrics_rejects_bad_sound(client, bad):  # noqa: F811
    assert _post_lyrics(client, sound=bad).status_code == 422


# --- тегер: «Праздник» -------------------------------------------------------

def test_tagger_prompt_none_has_no_party():
    p = build_tagger_prompt("Анна", genre="pop")
    assert "hand claps" not in p and "Intro:" not in p


def test_tagger_prompt_some_adds_claps_and_echo_rule():
    p = build_tagger_prompt("Анна", genre="pop", festive="some")
    assert "[Break: hand claps]" in p
    assert "круглых скобках" in p
    assert "glasses clinking" not in p


def test_tagger_prompt_full_adds_hall_sounds():
    p = build_tagger_prompt("Анна", genre="pop", festive="full")
    for tag in ("[Break: hand claps]", "[Intro: glasses clinking, crowd chatter]",
                "[Final Chorus: key change, crowd singing along]",
                "[Outro: applause and cheering]", "[End]"):
        assert tag in p


def test_check_tagged_keeps_valid_echo():
    src = "Галя, мы тебя любим\nГаля, с днём рождения"
    tagged = ("[Intro: glasses clinking]\n[Chorus]\nГаля, мы тебя любим (Галя!)\n"
              "Галя, с днём рождения (рождения)")
    assert check_tagged(src, tagged) == tagged


def test_check_tagged_drops_echo_with_foreign_word():
    src = "Галя, мы тебя любим"
    out = check_tagged(src, "[Chorus]\nГаля, мы тебя любим (ура, Галя!)")
    assert out == "[Chorus]\nГаля, мы тебя любим"


def test_check_tagged_keeps_own_parentheses_of_author():
    src = "Мы поём (все вместе)"
    assert check_tagged(src, "[Verse]\nМы поём (все вместе)") == "[Verse]\nМы поём (все вместе)"


def test_check_tagged_raises_on_changed_words():
    with pytest.raises(TaggerChangedWordsError):
        check_tagged("Галя, мы тебя любим", "[Chorus]\nГаля, мы тебя обожаем")
    with pytest.raises(TaggerChangedWordsError):
        check_tagged("раз два", "[Verse]\nдва раз")          # порядок
    with pytest.raises(TaggerChangedWordsError):
        check_tagged("раз два три", "[Verse]\nраз два")       # пропуск


def test_tagger_node_falls_back_by_raising_on_changed_words():
    """Изменённые слова → исключение: song_job уйдёт в фолбэк на чистый текст."""
    fake = AsyncMock()
    fake.acomplete = AsyncMock(return_value="[Verse]\nсовсем другие слова")
    with pytest.raises(TaggerChangedWordsError):
        asyncio.run(song_tagger_node("Анна с днём рождения", genre="pop",
                                     festive="some", router=fake))


# --- жанры --------------------------------------------------------------------

def test_new_genres_present_and_old_kept():
    for g in ("ballad", "estrada80", "acoustic", "dancepop", "kids",
              "techno", "house"):                       # старые — для черновиков
        assert cfg.GENRE_STYLES[g].endswith("russian vocals")
