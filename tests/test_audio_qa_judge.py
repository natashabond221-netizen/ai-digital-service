from backend.agents.content.factory import audio_qa


def test_normalize_strips_punctuation_and_case():
    assert audio_qa.normalize("Привет, МИР!!  ") == "привет мир"


def test_match_passes():
    v = audio_qa.judge_voice(
        "a.mp3", "Проверка связи, один два три.",
        transcribe=lambda p: "Проверка связи, один два три.", threshold=0.6)
    assert v["verdict"] == "ok"
    assert v["score"] >= 0.6


def test_mismatch_rejects():
    v = audio_qa.judge_voice(
        "a.mp3", "Проверка связи, один два три.",
        transcribe=lambda p: "ла ла ла мм ааа", threshold=0.6)
    assert v["verdict"] == "reject"
    assert v["score"] < 0.6


def test_stt_none_is_ok_graceful():
    v = audio_qa.judge_voice(
        "a.mp3", "любой текст", transcribe=lambda p: None, threshold=0.6)
    assert v["verdict"] == "ok"           # STT недоступен → не блокируем
    assert v["transcript"] is None
