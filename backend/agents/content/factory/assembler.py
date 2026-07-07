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

XF = 0.5    # длительность xfade/acrossfade перехода, сек
PAD = 0.6   # стоп-кадр+тишина в конце каждой сцены, сек
NORM_TARGET = (
    "scale=720:1280:force_original_aspect_ratio=decrease,"
    "pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p"
)


def build_norm_cmd(src: str, dest: str, *, muted: bool) -> list[str]:
    """Строит ffmpeg-команду нормализации одной сцены.

    Args:
        src: путь к исходному mp4 сцены.
        dest: путь для нормализованного клипа.
        muted: True → звук клипа заменяется тишиной (немая Veo/Seedance-сцена).

    Returns:
        Список аргументов ffmpeg (без запуска).
    """
    vf = f"{NORM_TARGET},tpad=stop_mode=clone:stop_duration={PAD}"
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
) -> list[str]:
    """Строит ffmpeg-команду склейки N нормализованных клипов.

    Видео — цепочка xfade; аудио — цепочка acrossfade (НЕ adelay+amix). Края —
    fade-in/out. Кодирование bt709 + main profile (против чёрного в QuickTime).

    Args:
        norm_paths: пути нормализованных клипов по порядку сцен.
        durations: их длительности (для offset'ов и общего хронометража).
        dest: путь финального mp4.

    Returns:
        Список аргументов ffmpeg.
    """
    offs = compute_offsets(durations)
    total = round(sum(durations) - len(offs) * XF, 3)
    inputs: list[str] = []
    for p in norm_paths:
        inputs += ["-i", p]

    # видео xfade-цепочка
    vparts: list[str] = []
    prev = "[0:v]"
    for i, off in enumerate(offs):
        label = f"[v{i+1}]"
        vparts.append(f"{prev}[{i+1}:v]xfade=transition=fade:duration={XF}:offset={off}{label}")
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
