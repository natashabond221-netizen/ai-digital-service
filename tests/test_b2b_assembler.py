import shutil
import subprocess

import pytest

from backend.agents.content.factory import assembler as asm


def test_norm_cmd_has_target_and_pad():
    cmd = asm.build_norm_cmd("in.mp4", "out.mp4", muted=False)
    joined = " ".join(cmd)
    assert "scale=720:1280" in joined
    assert "tpad=stop_mode=clone" in joined       # стоп-кадр в конце
    assert "apad" in joined                        # тишина в конце
    assert "anullsrc" not in joined                # звук клипа сохраняется


def test_norm_cmd_muted_uses_anullsrc():
    cmd = asm.build_norm_cmd("in.mp4", "out.mp4", muted=True)
    joined = " ".join(cmd)
    assert "anullsrc" in joined                     # немой клип глушится на уровне клипа
    assert "tpad=stop_mode=clone" in joined         # стоп-кадр всё равно есть


def test_compute_offsets():
    # 3 сцены по 3.0с, XF=0.5 → O0=3-0.5=2.5, O1=6-1.0=5.0
    offs = asm.compute_offsets([3.0, 3.0, 3.0])
    assert offs == [2.5, 5.0]


def test_concat_cmd_uses_xfade_and_acrossfade_not_amix():
    cmd = asm.build_concat_cmd(["n0.mp4", "n1.mp4"], [3.0, 3.0], "final.mp4")
    joined = " ".join(cmd)
    assert "xfade=transition=fade" in joined
    assert "acrossfade" in joined
    assert "adelay" not in joined and "amix" not in joined   # голоса ТОЛЬКО acrossfade
    assert "bt709" in joined                                  # против чёрного QuickTime
    assert "profile:v" in joined and "main" in joined


def test_concat_single_scene_valid():
    # single-survivor (graceful-деградация N-1 сцен провалилось): команда валидна
    cmd = asm.build_concat_cmd(["only.mp4"], [3.6], "final.mp4")
    joined = " ".join(cmd)
    # НЕ должно быть map на несуществующий [aout] без его создания
    if "[aout]" in joined:
        assert "acrossfade" in joined or "anull" in joined or "[0:a]" in joined  # aout реально порождён
    # видео тоже валидно (либо [vout] создан, либо прямой map 0:v)
    assert "-map" in joined
    # bt709 сохранён
    assert "bt709" in joined


def test_music_mix_ducking_and_sfx():
    cmd = asm.build_music_mix_cmd(
        "vv.mp4", "music.mp3", [("notify.mp3", 2.5)], total=10.0, dest="final.mp4")
    joined = " ".join(cmd)
    assert "sidechaincompress" in joined       # ducking музыки под речь
    assert "aloop" in joined                    # музыка зациклена
    assert "adelay=2500" in joined              # sfx на offset 2.5с → 2500мс
    assert "amix" in joined
    # duration=longest, НЕ first: иначе музыка обрежется по короткому голосу
    assert "duration=longest" in joined and "duration=first" not in joined


def test_music_mix_no_sfx_ok():
    cmd = asm.build_music_mix_cmd("vv.mp4", "music.mp3", [], total=8.0, dest="f.mp4")
    joined = " ".join(cmd)
    assert "sidechaincompress" in joined
    assert "adelay" not in joined               # sfx нет → без adelay


def test_build_ass_has_dialogue_lines():
    ass = asm.build_ass([{"start": 0.0, "end": 2.5, "text": "Привет"},
                         {"start": 2.5, "end": 5.0, "text": "Готово"}])
    assert "Привет" in ass and "Готово" in ass
    assert "Dialogue:" in ass and "[Events]" in ass


def test_subtitles_cmd_burns_ass():
    cmd = asm.build_subtitles_cmd("in.mp4", "subs.ass", "out.mp4")
    joined = " ".join(cmd)
    assert "subtitles=" in joined and "subs.ass" in joined


def test_sfx_synth_uses_sine_tones():
    cmd = asm.build_sfx_synth_cmd("notify.mp3")
    joined = " ".join(cmd)
    assert "sine=frequency=1568" in joined      # синтез, не файл
    assert "sine=frequency=2093" in joined
    assert "notify.mp3" in joined


def test_build_ass_escapes_special_chars():
    ass = asm.build_ass([{"start": 0.0, "end": 2.0, "text": "текст {с тегом}\nи переносом"}])
    # фигурные скобки экранированы (не остаются голыми override-тегами)
    assert "{с тегом}" not in ass
    # перевод строки внутри реплики заменён на ASS-перенос \N (не голый \n, ломающий Dialogue)
    dialogue_lines = [l for l in ass.splitlines() if l.startswith("Dialogue:")]
    assert len(dialogue_lines) == 1  # реплика осталась ОДНОЙ строкой Dialogue


def test_build_ass_escapes_backslash_no_tag_injection():
    r"""Обратный слэш в тексте не порождает управляющих тегов ASS.

    В ASS слэш управляющий: \N — перенос, \h — неразрывный пробел, \b1 —
    жирный. Пока в субтитры шёл текст нашей LLM, риск был теоретическим; с
    текстом из стороннего API таймкодов — нет. Строка `C:\Nowhere` рвалась
    бы на две прямо в файле событий.
    """
    ass = asm.build_ass([{"start": 0.0, "end": 2.0, "text": r"путь C:\Nowhere тут"},
                         {"start": 2.0, "end": 4.0, "text": r"стиль \b1 жирный"}])

    dialogue = [l for l in ass.splitlines() if l.startswith("Dialogue:")]
    assert len(dialogue) == 2, "каждая реплика осталась ОДНОЙ строкой Dialogue"
    # Слэш пользователя обязан стать ЭКРАНИРОВАННЫМ литералом \\, а не
    # управляющей последовательностью: \\N рисует «\N» текстом, \N ломает
    # строку надвое. Проверяем именно это, а не наличие подстроки "\N" —
    # она законно живёт внутри "\\N".
    assert r"C:\\Nowhere" in dialogue[0], "слэш не экранирован"
    assert r"\\b1" in dialogue[1], "тег жирного шрифта пролез из текста"


def test_build_ass_brace_escaping_survives_backslash_escaping():
    r"""Слэш экранируется ПЕРВЫМ — иначе экранирование портит само себя.

    Сделай замену слэша после скобок — и добавленный нами же `\{` удвоится
    в `\\{`: слэш перестанет экранировать скобку, и она снова станет живым
    override-тегом. Порядок здесь — не стиль, а корректность.
    """
    ass = asm.build_ass([{"start": 0.0, "end": 2.0, "text": "текст {c1&H00FF00&} тут"}])

    dialogue = [l for l in ass.splitlines() if l.startswith("Dialogue:")][0]
    assert r"\{c1&H00FF00&\}" in dialogue, "скобка осталась живым тегом"
    assert r"\\{" not in dialogue, "экранирование удвоилось — скобка снова тег"


def test_build_ass_lone_carriage_return_becomes_hard_break():
    r"""Одиночный \r не утекает в файл сырым.

    Сырой перенос внутри Dialogue рвёт строку событий и делает ASS
    невалидным — ffmpeg отвергнет весь файл на ПОСЛЕДНЕМ шаге клипа.
    """
    ass = asm.build_ass([{"start": 0.0, "end": 2.0, "text": "первая\rвторая"}])

    dialogue = [l for l in ass.splitlines() if l.startswith("Dialogue:")]
    assert len(dialogue) == 1
    assert "\r" not in ass, "сырой возврат каретки остался в файле"
    assert "первая" in dialogue[0] and "вторая" in dialogue[0]


def test_voiceover_mix_delays_each_line_by_offset():
    cmd = asm.build_voiceover_mix_cmd(
        "concat.mp4", [("vo0.mp3", 0.0), ("vo1.mp3", 1.5)], "out.mp4")
    joined = " ".join(cmd)
    assert "adelay=0|0" in joined       # первая реплика с начала
    assert "adelay=1500|1500" in joined  # вторая — через 1.5с
    assert "amix" in joined              # смешение с дорожкой видео
    assert cmd[0] == "ffmpeg"


def test_voiceover_mix_freezes_video_by_exact_shortfall_not_3600():
    # freeze-tail (баг прода 2026-07-13): голос длиннее видео → tpad морозит РОВНО
    # на нехватку (~2с), НЕ на 3600. Иначе -map [vend]=3600с, amix тянет за собой,
    # -shortest не спасает → финал = час.
    # video=5с, голос от offset=0 длится 7с → конец голоса=7с, freeze=2с.
    probe = {"concat.mp4": 5.0, "vo0.mp3": 7.0}
    cmd = asm.build_voiceover_mix_cmd(
        "concat.mp4", [("vo0.mp3", 0.0)], "out.mp4", probe=lambda p: probe[p])
    joined = " ".join(cmd)
    assert "stop_duration=3600" not in joined         # НЕ час
    assert "tpad=stop_mode=clone:stop_duration=2.0" in joined  # ровно нехватка
    assert "-map" in cmd and "[vend]" in cmd          # видео с выхода tpad
    assert "-map" in cmd and "[aout]" in cmd          # аудио из amix
    assert "-t 7.0" in joined                          # длина задана явно = конец голоса
    assert "-c:v copy" not in joined                   # re-encode под tpad


def test_voiceover_mix_no_freeze_when_voice_fits():
    # голос короче видео → tpad не нужен вовсе, длина = длина видео.
    # video=10с, голос от offset=1с длится 3с → конец голоса=4с < 10с.
    probe = {"concat.mp4": 10.0, "vo0.mp3": 3.0}
    cmd = asm.build_voiceover_mix_cmd(
        "concat.mp4", [("vo0.mp3", 1.0)], "out.mp4", probe=lambda p: probe[p])
    joined = " ".join(cmd)
    assert "tpad" not in joined                         # нет заморозки
    assert "-map" in cmd and "0:v" in cmd               # видео берётся напрямую
    assert "-t 10.0" in joined                          # длина = длина видео


def test_voiceover_mix_broken_probe_is_zero_not_infinity():
    # ffprobe вернул пусто/упал → длительность 0, не бесконечность и не 3600.
    # video=5с, голос «битый» (probe→0) от offset=0 → конец голоса=0 < 5 → freeze=0.
    def probe(p):
        return 5.0 if p == "concat.mp4" else 0.0
    cmd = asm.build_voiceover_mix_cmd(
        "concat.mp4", [("vo0.mp3", 0.0)], "out.mp4", probe=probe)
    joined = " ".join(cmd)
    assert "3600" not in joined
    assert "tpad" not in joined                         # голос «пуст» → морозить нечего
    assert "-t 5.0" in joined


def test_voiceover_mix_empty_is_passthrough_or_copy():
    # нет закадровых реплик — команда не падает (пустой список даёт copy видео)
    cmd = asm.build_voiceover_mix_cmd("concat.mp4", [], "out.mp4")
    assert "concat.mp4" in cmd


def test_split_into_chunks_basic():
    assert asm.split_into_chunks("раз два три четыре пять шесть") == ["раз два три", "четыре пять шесть"]


def test_split_into_chunks_one_word():
    assert asm.split_into_chunks("привет") == ["привет"]


def test_split_into_chunks_empty():
    assert asm.split_into_chunks("") == []
    assert asm.split_into_chunks("   ") == []


def test_split_into_chunks_multiple_spaces_no_empty_tokens():
    # двойные пробелы не дают пустых чанков
    out = asm.split_into_chunks("раз  два   три")
    assert out == ["раз два три"]


def test_split_into_chunks_preserves_all_words():
    text = "AI-агент отвечает клиентам 24/7 и не теряет заявки"
    out = asm.split_into_chunks(text, max_words=3)
    # сумма слов чанков == числу слов исходника (ничего не потеряно/не задвоено)
    assert sum(len(c.split()) for c in out) == len(text.split())
    # дефис-слова и числа не разорваны
    assert "AI-агент" in " ".join(out)
    assert "24/7" in " ".join(out)


def test_build_outro_cmd_args():
    cmd = asm.build_outro_cmd("emblem.png", 3.5, "9:16", "outro.mp4")
    joined = " ".join(cmd)
    assert "emblem.png" in joined
    assert "3.5" in joined                 # длительность
    assert "scale=720:1280" in joined      # нормализация под 9:16
    assert "outro.mp4" == cmd[-1]
    # своего fade нет — переход даёт xfade concat
    assert "fade=" not in joined
    # H1: длительность задана и в anullsrc (конечный аудиовход для -shortest)
    assert "anullsrc=r=48000:cl=stereo:d=3.5" in joined


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
                    reason="нужны ffmpeg/ffprobe")
def test_voiceover_mix_real_duration_is_max_not_hour(tmp_path):
    # e2e-репро прод-бага: короткое видео (3с) + короткий голос (5с) → финал ≈5с
    # (max), а НЕ 3600. Реальный прогон ffmpeg + ffprobe длительности.
    video = str(tmp_path / "v.mp4")
    voice = str(tmp_path / "vo.mp3")
    out = str(tmp_path / "out.mp4")
    # 3с видео со звуковой дорожкой (нужна для amix [0:a])
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=black:s=320x240:d=3",
         "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "3",
         "-c:v", "libx264", "-c:a", "aac", "-shortest", video],
        check=True, capture_output=True, timeout=120)
    # 5с голоса
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
         "-t", "5", voice],
        check=True, capture_output=True, timeout=120)

    cmd = asm.build_voiceover_mix_cmd(video, [(voice, 0.0)], out)
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)

    dur = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", out],
        check=True, capture_output=True, text=True, timeout=30).stdout.strip())
    assert dur == pytest.approx(5.0, abs=0.5)   # max(3, 5), НЕ час
    assert dur < 60                              # железно: не 3600
