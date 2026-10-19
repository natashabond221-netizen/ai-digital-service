"""Построение ffmpeg-команд монтажа Reels (обобщение assemble_reel.sh под N сцен).

Чистые функции: строят список аргументов ffmpeg, НЕ запускают его (тестируемость).
Приёмы доказаны R&D 2026-07-02 (media/reels_demo/assemble_reel.sh):
- нормализация 720x1280 + tpad стоп-кадр + apad тишина в конце сцены (реплики не
  наползают при acrossfade);
- немые сцены глушатся на уровне клипа (anullsrc), не на финале (иначе чужая
  музыка Veo лезет поверх Suno);
- склейка xfade (видео) + acrossfade (аудио, НЕ adelay+amix — иначе звук
  обрывается после первой сцены);
- финал bt709 + main profile (иначе QuickTime рисует чёрное).
"""
from __future__ import annotations

import re
import subprocess

XF = 0.5    # длительность xfade/acrossfade перехода, сек
PAD = 0.6   # стоп-кадр+тишина в конце каждой сцены, сек

_ASPECT_WH = {"9:16": (720, 1280), "16:9": (1280, 720), "1:1": (1080, 1080)}


def norm_target(aspect_ratio: str = "9:16") -> str:
    """Строит ffmpeg-vf нормализации под целевую ориентацию.

    Args:
        aspect_ratio: "9:16"|"16:9"|"1:1" (иначе — вертикаль по умолчанию).

    Returns:
        Строка vf (scale+pad+setsar+fps+format).
    """
    w, h = _ASPECT_WH.get(aspect_ratio, (720, 1280))
    return (
        f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p"
    )


# обратная совместимость: дефолтная вертикаль
NORM_TARGET = norm_target("9:16")


def build_segment_cmd(src: str, start: float, dur: float, dest: str) -> list[str]:
    """Вырезает сегмент аудиотрека (вход для Kling-липсинка поющей сцены).

    Отрезок нужен ТОЛЬКО чтобы Kling попал губами в вокал этой сцены. В финальный
    микс идёт цельный трек Suno — сегменты не склеиваются (иначе щелчки на стыках).

    Args:
        src: путь к цельному треку Suno.
        start: начало сегмента (сек).
        dur: длительность сегмента (сек).
        dest: путь для сегмента.

    Returns:
        Список аргументов ffmpeg.
    """
    return ["ffmpeg", "-y", "-ss", str(start), "-t", str(dur), "-i", src,
            "-c:a", "aac", "-b:a", "192k", dest]


def build_norm_cmd(src: str, dest: str, *, muted: bool, aspect_ratio: str = "9:16") -> list[str]:
    """Строит ffmpeg-команду нормализации одной сцены.

    Args:
        src: путь к исходному mp4 сцены.
        dest: путь для нормализованного клипа.
        muted: True → звук клипа заменяется тишиной (немая Veo/Seedance-сцена).
        aspect_ratio: целевая ориентация "9:16"|"16:9"|"1:1".

    Returns:
        Список аргументов ffmpeg (без запуска).
    """
    vf = f"{norm_target(aspect_ratio)},tpad=stop_mode=clone:stop_duration={PAD}"
    if muted:
        # немой клип: видео + сгенерированная тишина, звук исходника выкинут
        return [
            "ffmpeg", "-y", "-i", src, "-f", "lavfi",
            "-i", "anullsrc=r=48000:cl=stereo",
            "-vf", vf, "-map", "0:v", "-map", "1:a", "-shortest",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k", dest,
        ]
    return [
        "ffmpeg", "-y", "-i", src,
        "-vf", vf, "-af", f"apad=pad_dur={PAD}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k", dest,
    ]


def compute_offsets(durations: list[float]) -> list[float]:
    """Вычисляет xfade-offset'ы из фактических длительностей клипов.

    Args:
        durations: длительности нормализованных клипов (ffprobe), по сценам.

    Returns:
        Список offset'ов длиной N-1: O_k = Σ(d[0..k]) − (k+1)·XF.
    """
    offsets: list[float] = []
    running = 0.0
    for k in range(len(durations) - 1):
        running += durations[k]
        offsets.append(round(running - (k + 1) * XF, 3))
    return offsets


def build_concat_cmd(
    norm_paths: list[str], durations: list[float], dest: str,
    *, transitions: list[str] | None = None,
) -> list[str]:
    """Строит ffmpeg-команду склейки N нормализованных клипов.

    Видео — цепочка xfade; аудио — цепочка acrossfade (НЕ adelay+amix). Края —
    fade-in/out. Кодирование bt709 + main profile (против чёрного в QuickTime).

    Args:
        norm_paths: пути нормализованных клипов по порядку сцен.
        durations: их длительности (для offset'ов и общего хронометража).
        dest: путь финального mp4.
        transitions: имена xfade-переходов, раскладываемые по стыкам по
            кругу. None или пустой список — везде `fade`, как раньше:
            функцию делит контент-фабрика, её ролики менять молча нельзя.

    Returns:
        Список аргументов ffmpeg.
    """
    offs = compute_offsets(durations)
    total = round(sum(durations) - len(offs) * XF, 3)
    inputs: list[str] = []
    for p in norm_paths:
        inputs += ["-i", p]

    if not offs:
        # single-survivor: нет соседей для xfade/acrossfade, клип уже нормализован —
        # применяем только fade-in/out к видео, аудио пробрасываем без изменений.
        vfinal = f"[0:v]fade=t=in:st=0:d=0.5,fade=t=out:st={round(total-0.5,3)}:d=0.5[vout]"
        return [
            "ffmpeg", "-y", *inputs,
            "-filter_complex", vfinal,
            "-map", "[vout]", "-map", "0:a",
            "-c:v", "libx264", "-profile:v", "main", "-level", "3.1",
            "-pix_fmt", "yuv420p",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", dest,
        ]

    # видео xfade-цепочка
    vparts: list[str] = []
    prev = "[0:v]"
    kinds = transitions or ["fade"]
    for i, off in enumerate(offs):
        label = f"[v{i+1}]"
        kind = kinds[i % len(kinds)]
        vparts.append(f"{prev}[{i+1}:v]xfade=transition={kind}:duration={XF}:offset={off}{label}")
        prev = label
    # fade-in/out на финальном видео-лейбле
    vfinal = f"{prev}fade=t=in:st=0:d=0.5,fade=t=out:st={round(total-0.5,3)}:d=0.5[vout]"
    vparts.append(vfinal)

    # аудио acrossfade-цепочка
    aparts: list[str] = []
    prev_a = "[0:a]"
    for i in range(len(offs)):
        label = f"[a{i+1}]" if i < len(offs) - 1 else "[aout]"
        aparts.append(f"{prev_a}[{i+1}:a]acrossfade=d={XF}{label}")
        prev_a = label

    filter_complex = "; ".join(vparts + aparts)
    return [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", filter_complex,
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-profile:v", "main", "-level", "3.1",
        "-pix_fmt", "yuv420p",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", dest,
    ]


# Одинаковые параметры кодирования у всех кусков: без этого склейка
# `-c copy` через concat-демультиплексор даёт битый поток.
_PIECE_ENC = ["-c:v", "libx264", "-profile:v", "main", "-level", "3.1",
              "-pix_fmt", "yuv420p", "-color_primaries", "bt709",
              "-color_trc", "bt709", "-colorspace", "bt709", "-an"]


def build_clip_concat_cmds(
    norm_paths: list[str], durations: list[float], dest: str, workdir: str,
    *, transitions: list[str] | None = None,
) -> tuple[list[list[str]], str]:
    """Склеивает сцены клипа кусками: та же картинка, что у build_concat_cmd.

    Цепочка xfade на все сцены держит в памяти кадры каждой из них: прод
    13.10.2026 — 16 входов, 2.1 ГБ и рост на VPS с 3.8 ГБ, клип не
    склеился. Здесь каждый вызов ffmpeg берёт не больше двух входов: тело
    сцены без краёв, переход из хвоста одной и начала следующей (XF
    секунд), а в конце куски сшиваются без перекодирования. Хронометраж
    тот же — Σ сцен − стыки × XF, — от него считаются титры.

    Звук не нужен: музыка ложится поверх и заменяет дорожку целиком. Тишина
    добавляется последним шагом, чтобы у клипа без музыки дорожка была.

    Args:
        norm_paths: нормализованные сцены по порядку.
        durations: их длительности; файл длиннее обрезается до неё.
        dest: путь склеенного mp4.
        workdir: папка прогона; туда ложатся куски и `pieces.txt`.
        transitions: имена xfade-переходов по стыкам по кругу; None или
            пустой список — везде `fade`.

    Returns:
        Команды ffmpeg по порядку и текст `pieces.txt` — вызывающий пишет
        его в workdir до последней команды.
    """
    kinds = transitions or ["fade"]
    last = len(norm_paths) - 1
    total = round(sum(durations) - last * XF, 3)
    cmds: list[list[str]] = []
    pieces: list[str] = []
    for i, (src, d) in enumerate(zip(norm_paths, durations)):
        start = XF if i > 0 else 0.0
        end = round(d - XF, 3) if i < last else d
        vf = f"trim=start={start}:end={end},setpts=PTS-STARTPTS"
        if i == 0:
            vf += ",fade=t=in:st=0:d=0.5"
        if i == last:
            vf += f",fade=t=out:st={round(end - start - 0.5, 3)}:d=0.5"
        body = f"{workdir}/piece_b{i}.mp4"
        cmds.append(["ffmpeg", "-y", "-i", src, "-vf", vf, *_PIECE_ENC, body])
        pieces.append(body)
        if i == last:
            break
        joint = f"{workdir}/piece_x{i}.mp4"
        fc = (f"[0:v]trim=start={round(d - XF, 3)}:end={d},setpts=PTS-STARTPTS[a]; "
              f"[1:v]trim=end={XF},setpts=PTS-STARTPTS[b]; "
              f"[a][b]xfade=transition={kinds[i % len(kinds)]}:duration={XF}:offset=0")
        cmds.append(["ffmpeg", "-y", "-i", src, "-i", norm_paths[i + 1],
                     "-filter_complex", fc, *_PIECE_ENC, joint])
        pieces.append(joint)

    listing = "".join(f"file '{p}'\n" for p in pieces)
    cmds.append([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", f"{workdir}/pieces.txt",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-map", "0:v", "-map", "1:a", "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-t", str(total),
        "-movflags", "+faststart", dest,
    ])
    return cmds, listing


def build_music_mix_cmd(
    video: str, music: str, sfx_events: list[tuple[str, float]],
    total: float, dest: str,
) -> list[str]:
    """Наложение фон-музыки (ducking) и SFX отдельным проходом.

    Args:
        video: склеенное видео+голос (из build_concat_cmd).
        music: путь к фон-музыке (Suno).
        sfx_events: список (путь_sfx, offset_сек) для notify-звуков.
        total: общий хронометраж (для atrim музыки).
        dest: финальный mp4.

    Returns:
        Список аргументов ffmpeg.
    """
    inputs = ["-i", video, "-i", music]
    for sfx_path, _ in sfx_events:
        inputs += ["-i", sfx_path]

    parts = [
        "[0:a]asplit=2[a_sc][a_mix]",
        f"[1:a]aloop=loop=-1:size=2e+09,atrim=0:{total},volume=0.25[mus]",
        "[mus][a_sc]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=300[dm]",
    ]
    mix_labels = ["[a_mix]", "[dm]"]
    for i, (_, off) in enumerate(sfx_events):
        ms = int(off * 1000)
        idx = 2 + i          # входы sfx идут после video(0) и music(1)
        parts.append(f"[{idx}:a]adelay={ms}|{ms},volume=0.8[n{i}]")
        mix_labels.append(f"[n{i}]")
    # duration=longest (НЕ first): first обрезал бы фонограмму по длине ГОЛОСА
    # ([0:a]), а голос короче ролика на хвостовые немые сцены — музыка бы обрывалась.
    # Музыка уже подрезана atrim до total, поэтому longest = точно длина ролика.
    parts.append("".join(mix_labels) + f"amix=inputs={len(mix_labels)}:duration=longest:normalize=0[aout]")

    return [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", "; ".join(parts),
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart", "-shortest", dest,
    ]


def build_music_overlay_cmd(
    video: str, music: str, total: float, dest: str,
) -> list[str]:
    """Кладёт цельный трек Suno поверх видео на полной громкости (music_clip).

    В отличие от build_music_mix_cmd (ducking под голос для sales_reels), здесь
    трек — ОСНОВНАЯ дорожка: голоса нет (все сцены muted), приглушать не под что.
    Звук видео отбрасывается, берётся только трек, подрезанный до хронометража.

    Args:
        video: склеенное видео (немые/muted сцены).
        music: путь к цельному треку Suno.
        total: общий хронометраж ролика (atrim трека).
        dest: финальный mp4.

    Returns:
        Список аргументов ffmpeg.
    """
    return [
        "ffmpeg", "-y", "-i", video, "-i", music,
        "-filter_complex", f"[1:a]atrim=0:{total},asetpts=PTS-STARTPTS[aout]",
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart", "-shortest", dest,
    ]


def _probe_duration(path: str) -> float:
    """Длительность файла через ffprobe (сек). Graceful: сбой/пусто → 0.0.

    Ноль (не бесконечность) при битом ffprobe — сознательно: неизвестная
    длительность не должна раздувать freeze/финал. Голос с длительностью 0
    просто не продлевает видео.

    Args:
        path: путь к медиафайлу.

    Returns:
        Длительность в секундах, либо 0.0 при любой ошибке/пустом выводе.
    """
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            check=True, capture_output=True, text=True, timeout=30)
        return float(out.stdout.strip())
    except (subprocess.SubprocessError, ValueError):
        return 0.0


def build_voiceover_mix_cmd(
    video: str, vo_events: list[tuple[str, float]], dest: str,
    *, probe=_probe_duration,
) -> list[str]:
    """Накладывает закадровые (voice-over) реплики поверх собранного видео.

    Голос — основная смысловая дорожка, НЕ приглушается (в отличие от музыки).
    Каждая реплика задерживается на свой offset (adelay) и подмешивается к
    исходному звуку видео (amix, duration=longest — хвост голоса не обрезается).

    Если конец последней реплики выходит за длину видео, видео морозится на
    последнем кадре (tpad stop_mode=clone) РОВНО на нехватку freeze =
    max(0, конец_голоса − длина_видео) — иначе хвост реплики звучит поверх
    чёрного экрана. Длина финала задаётся явно (-t) как max(длина_видео,
    конец_голоса); прежний хардкод stop_duration=3600 + опора на -shortest давал
    часовой чёрный ролик (прод 2026-07-13: -map [vend]=3600с, amix duration=
    longest тянул аудио, -shortest не обрезал). Если голоса влезают в видео,
    tpad не добавляется вовсе.

    Args:
        video: склеенное видео+звук Avatar-сцен (из build_concat_cmd).
        vo_events: список (путь_voice, offset_сек) закадровых реплик.
        dest: финальный mp4.
        probe: инъектируемый ffprobe-длительности (тесты подменяют).

    Returns:
        Список аргументов ffmpeg. Пустой vo_events → простое копирование видео.
    """
    if not vo_events:
        return ["ffmpeg", "-y", "-i", video, "-c", "copy",
                "-movflags", "+faststart", dest]
    video_len = probe(video)
    # конец последней реплики = max(offset + длительность голоса); битый голос → 0
    voice_end = max(off + probe(path) for path, off in vo_events)
    freeze = max(0.0, voice_end - video_len)
    total = max(video_len, voice_end)

    inputs: list[str] = ["-i", video]
    for path, _ in vo_events:
        inputs += ["-i", path]

    parts: list[str] = []
    if freeze > 0:
        parts.append(f"[0:v]tpad=stop_mode=clone:stop_duration={freeze}[vend]")
        vmap = "[vend]"
    else:
        vmap = "0:v"   # голоса влезают — видео без заморозки
    mix_labels = ["[0:a]"]
    for i, (_, off) in enumerate(vo_events):
        ms = int(off * 1000)
        idx = 1 + i  # голоса идут после видео(0)
        parts.append(f"[{idx}:a]adelay={ms}|{ms}[vo{i}]")
        mix_labels.append(f"[vo{i}]")
    parts.append("".join(mix_labels)
                 + f"amix=inputs={len(mix_labels)}:duration=longest:normalize=0[aout]")
    return [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", "; ".join(parts),
        "-map", vmap, "-map", "[aout]", "-t", str(total),
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart", dest,
    ]


def _escape_ass(text: str) -> str:
    r"""Экранирует ASS-спецсимволы в текст реплики.

    ASS использует фигурные скобки {, } для override-тегов. Каждую скобку
    нужно экранировать обратным слэшем. Кроме того, переводы строк \n должны
    заменяться на ASS hard line break \N, чтобы Dialogue-строка осталась одной
    логической линией в файле.

    Сам обратный слэш в ASS тоже управляющий (\N — перенос, \h —
    неразрывный пробел, \b1 — жирный), поэтому экранируется ПЕРВЫМ: сделай
    это после замены скобок — и добавленное нами же экранирование удвоится,
    а пользовательский слэш успеет слиться с ним в готовый тег. Раньше слэш
    не экранировался вовсе: текст вида `C:\Nowhere` рвался на две строки.

    Args:
        text: исходный текст реплики (может содержать фигурные скобки, переводы строк).

    Returns:
        Текст с экранированными скобками и заменёнными переводами строк.
    """
    # ПЕРВЫМ делом — сам слэш, иначе экранирование портит само себя.
    text = text.replace("\\", "\\\\")
    # Экранирование фигурных скобок обратным слэшем
    text = text.replace("{", r"\{").replace("}", r"\}")
    # Замена \n, \r\n и одиночного \r на ASS hard line break \N: сырой
    # перенос внутри Dialogue рвёт строку событий и делает файл невалидным.
    text = text.replace("\r\n", r"\N").replace("\n", r"\N").replace("\r", r"\N")
    return text


def build_ass(scenes: list[dict]) -> str:
    """Генерит ASS-субтитры из таймингов сцен.

    Args:
        scenes: список [{start: float, end: float, text: str}].

    Returns:
        Содержимое .ass файла (строка).
    """
    def _ts(sec: float) -> str:
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s = sec % 60
        return f"{h}:{m:02d}:{s:05.2f}"

    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 720\nPlayResY: 1280\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, "
        "BorderStyle, Outline, Shadow, Alignment, MarginV\n"
        "Style: Default,Arial,48,&H00FFFFFF,&H00000000,1,3,1,2,120\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Text\n"
    )
    lines = [
        f"Dialogue: 0,{_ts(sc['start'])},{_ts(sc['end'])},Default,{_escape_ass(sc['text'])}"
        for sc in scenes if sc.get("text")
    ]
    return header + "\n".join(lines) + "\n"


# Кириллическое слово без дефиса и апострофа: они делят слово на части,
# и каждая часть чистится сама («Ростов-нА-Дону»).
_CYR_WORD = re.compile(r"[А-Яа-яЁё]+")


def _drop_stress_caps(text: str) -> str:
    """Убирает из титра заглавные-ударения: «ТОня» → «Тоня».

    Михаил помечает ударение заглавной гласной («ТОня», «пирОги») — Suno
    так поёт правильно, но на экране это выглядит опечаткой. Только для
    показа: текст, уходящий в Suno, не трогается.

    Не трогаются: однобуквенные слова и слова целиком из заглавных
    («ДР», «МЧС», «ТОНЯ» в припеве) — ударения в них не различить, а
    аббревиатуру испортить нельзя. Только кириллица: латинские бренды
    вроде «iPhone» пометкой ударения не бывают.

    Args:
        text: текст слова или строки титра.

    Returns:
        Текст, где в каждом слове с заглавной не на первом месте первая
        буква сохранена, остальные строчные.
    """
    def _fix(m: re.Match) -> str:
        word = m.group()
        if len(word) < 2 or word.isupper() or word[1:].islower():
            return word
        return word[0] + word[1:].lower()

    return _CYR_WORD.sub(_fix, text)


def build_karaoke_ass(lines: list[dict]) -> str:
    """Генерит ASS-субтитры с караоке-подсветкой по словам.

    Ревью 2026-08-13: строка целиком не бежит в такт песни — нужно, чтобы
    слово подсвечивалось ровно тогда, когда его поют. Suno присылает
    тайминги на каждое слово (`alignedWords`), они доезжают сюда в поле
    `words` каждой строки.

    Отдельная функция, а не правка `build_ass`: ту делит контент-фабрика,
    где караоке не нужно и пословных таймингов нет.

    Args:
        lines: строки `{start, end, text}`; при наличии `words` —
            `[{text, start, end}]` для пословной подсветки.

    Returns:
        Содержимое .ass файла (строка).
    """
    def _ts(sec: float) -> str:
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s = sec % 60
        return f"{h}:{m:02d}:{s:05.2f}"

    def _cs(sec: float) -> int:
        """Секунды → сотые доли: единица измерения тега \\k."""
        return max(0, int(round(sec * 100)))

    # PrimaryColour — уже спетое, SecondaryColour — ещё нет. Без второго
    # цвета подсветка не видна: слово просто не меняется.
    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 720\nPlayResY: 1280\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BorderStyle, Outline, Shadow, Alignment, MarginV\n"
        "Style: Karaoke,Arial,48,&H0000D7FF,&H00FFFFFF,&H00000000,1,3,1,2,120\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Text\n"
    )

    events = []
    for ln in lines:
        text = str(ln.get("text") or "").strip()
        if not text:
            continue
        words = ln.get("words") or []
        if not words:
            # Старая песня без alignedWords: обычный титр, клип всё равно
            # обязан собраться.
            body = _escape_ass(_drop_stress_caps(text))
        else:
            parts = []
            # Пауза от начала строки до первого слова: без неё подсветка
            # стартует раньше вокала и «убегает» на всю строку.
            lead = _cs(float(words[0]["start"]) - float(ln["start"]))
            if lead > 0:
                parts.append(f"{{\\k{lead}}}")
            for w in words:
                dur = _cs(float(w["end"]) - float(w["start"]))
                parts.append(f"{{\\k{dur}}}"
                             f"{_escape_ass(_drop_stress_caps(str(w['text'])))}")
            body = " ".join(parts).replace("} {", "}{")
        events.append(f"Dialogue: 0,{_ts(ln['start'])},{_ts(ln['end'])},"
                      f"Karaoke,{body}")

    return header + "\n".join(events) + "\n"


def split_into_chunks(text: str, max_words: int = 3) -> list[str]:
    """Бьёт текст на короткие фразы по ≤max_words СЛОВ (для субтитров-фраз).

    Работает по СЛОВАМ (str.split), не по символам: дефис-слова («AI-агент») и
    числа («24/7», «30%») остаются одним словом; множественные пробелы не дают
    пустых токенов. Сумма слов всех чанков равна числу слов исходника.

    Args:
        text: исходный текст фрагмента.
        max_words: максимум слов в одной фразе-субтитре.

    Returns:
        Список фраз; пустой список для пустой/пробельной строки.
    """
    words = text.split()
    return [" ".join(words[i:i + max_words]) for i in range(0, len(words), max_words)]


def build_outro_cmd(emblem_png: str, dur: float, aspect_ratio: str = "9:16",
                    dest: str = "outro.mp4") -> list[str]:
    """PNG-эмблема → немой mp4-клип dur сек (loop статичного кадра), нормализованный.

    Своего fade НЕ добавляет — переход в аутро даёт xfade из build_concat_cmd
    (аутро идёт последней muted-сценой в norm_paths). Звук — сгенерированная
    тишина (клип пойдёт в общий concat как немая сцена).

    Args:
        emblem_png: путь к PNG-эмблеме.
        dur: длительность клипа (сек).
        aspect_ratio: целевая ориентация "9:16"|"16:9"|"1:1".
        dest: путь выходного mp4.

    Returns:
        Список аргументов ffmpeg (без запуска).
    """
    # H1: длительность задана И в anullsrc (d={dur}), И через -t → -shortest опирается
    # на КОНЕЧНЫЙ аудиовход, не только на -t; убирает хрупкость «1 кадр / зависание»
    # при -loop 1 (бесконечная картинка) + бесконечный anullsrc.
    return [
        "ffmpeg", "-y", "-loop", "1", "-i", emblem_png,
        "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={dur}",
        "-t", str(dur),
        "-vf", norm_target(aspect_ratio),
        "-map", "0:v", "-map", "1:a", "-shortest",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k", dest,
    ]


def build_subtitles_cmd(video: str, ass_path: str, dest: str) -> list[str]:
    """Прожигает ASS-субтитры в видео.

    Args:
        video: входное видео.
        ass_path: путь к .ass файлу.
        dest: выходной mp4.

    Returns:
        Список аргументов ffmpeg.
    """
    return [
        "ffmpeg", "-y", "-i", video,
        "-vf", f"subtitles={ass_path}",
        "-c:v", "libx264", "-profile:v", "main", "-pix_fmt", "yuv420p",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-c:a", "copy", "-movflags", "+faststart", dest,
    ]


def build_sfx_synth_cmd(dest: str) -> list[str]:
    """Синтезирует notify-тон (два sine 1568+2093Hz) в mp3 через ffmpeg.

    Источник SFX = синтез (доказано R&D: ElevenLabs sound-effect-v2 сломан).
    Дефолтный notify-«пиу»; SFX-профиль ниши — в бэклоге.

    Args:
        dest: путь для mp3 с тоном.

    Returns:
        Список аргументов ffmpeg.
    """
    return [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "sine=frequency=1568:duration=0.15",
        "-f", "lavfi", "-i", "sine=frequency=2093:duration=0.15",
        "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1[out]",
        "-map", "[out]", "-c:a", "libmp3lame", dest,
    ]
