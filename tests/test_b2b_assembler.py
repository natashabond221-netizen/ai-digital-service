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


def test_voiceover_mix_delays_each_line_by_offset():
    cmd = asm.build_voiceover_mix_cmd(
        "concat.mp4", [("vo0.mp3", 0.0), ("vo1.mp3", 1.5)], "out.mp4")
    joined = " ".join(cmd)
    assert "adelay=0|0" in joined       # первая реплика с начала
    assert "adelay=1500|1500" in joined  # вторая — через 1.5с
    assert "amix" in joined              # смешение с дорожкой видео
    assert cmd[0] == "ffmpeg"


def test_voiceover_mix_freezes_video_tail_until_voice_ends():
    # freeze-tail (пункт 2): голос может быть длиннее видео — видео должно
    # морозиться (tpad clone) до конца голоса, а не обрываться (-c:v copy).
    cmd = asm.build_voiceover_mix_cmd(
        "concat.mp4", [("vo0.mp3", 0.0)], "out.mp4")
    joined = " ".join(cmd)
    assert "tpad=stop_mode=clone:stop_duration=3600" in joined  # видео морозится с запасом
    assert "-map" in cmd and "[vend]" in cmd  # финал берёт видео с выхода tpad, не copy
    assert "-map" in cmd and "[aout]" in cmd  # аудио — из amix
    assert "-shortest" in cmd                 # обрежет по короткому = аудио (видео теперь бесконечно)
    assert "-c:v copy" not in joined          # видео больше не пробрасывается 1:1 (нужен re-encode под tpad)


def test_voiceover_mix_empty_is_passthrough_or_copy():
    # нет закадровых реплик — команда не падает (пустой список даёт copy видео)
    cmd = asm.build_voiceover_mix_cmd("concat.mp4", [], "out.mp4")
    assert "concat.mp4" in cmd
