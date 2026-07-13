"""Smoke: сцена «человек в кадре + закадровый голос ассистента» → mp4.

Воспроизводит ключевой multi-line сценарий БЕЗ вызовов KIE (всё через ffmpeg
lavfi): немое видео сцены (человек в кадре) + закадровая voice-over реплика
ассистента, наложенная build_voiceover_mix_cmd. Голос НАМЕРЕННО длиннее видео,
чтобы проверить поведение хвоста (freeze-tail пункт 2: тянется ли видео или
обрывается). Печатает ffprobe-длительности видео/аудио итога и извлекает кадры
для осмотра глазами.

Запуск: .venv/bin/python scripts/smoke_voiceover_scene.py
Требует ffmpeg/ffprobe. НЕ входит в pytest-suite.
"""
import json
import subprocess
import tempfile
from pathlib import Path

from backend.agents.content.factory import assembler as asm


def _run(cmd: list[str]) -> None:
    """Запускает ffmpeg-команду (check=True, тихо)."""
    subprocess.run(cmd, check=True, capture_output=True)


def _probe(path: str, stream: str) -> float:
    """Возвращает длительность видео- или аудио-потока (сек) через ffprobe.

    Args:
        path: путь к mp4.
        stream: "v" (видео) или "a" (аудио).

    Returns:
        Длительность потока в секундах.
    """
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", stream,
         "-show_entries", "stream=duration", "-of", "json", path],
        check=True, capture_output=True, text=True)
    data = json.loads(out.stdout or "{}")
    streams = data.get("streams", [])
    return float(streams[0]["duration"]) if streams else 0.0


def _make_scene_video(path: str, dur: float) -> None:
    """Немое видео сцены (человек в кадре) — цветное поле + тишина.

    Args:
        path: путь для mp4.
        dur: длительность видео (сек).
    """
    _run(["ffmpeg", "-y", "-f", "lavfi",
          "-i", f"color=c=teal:s=720x1280:d={dur}",
          "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
          "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
          "-c:a", "aac", path])


def _make_voice(path: str, dur: float) -> None:
    """Закадровая реплика ассистента — тон (имитация TTS-голоса).

    Args:
        path: путь для mp3.
        dur: длительность голоса (сек) — намеренно > видео для проверки хвоста.
    """
    _run(["ffmpeg", "-y", "-f", "lavfi",
          "-i", f"sine=frequency=330:duration={dur}",
          "-c:a", "libmp3lame", path])


def main() -> None:
    """Собирает сцену с voice-over и печатает диагностику хвоста."""
    d = Path(tempfile.mkdtemp(prefix="mls_smoke_"))
    video_dur, voice_dur = 5.0, 7.0   # голос ДЛИННЕЕ видео на 2с

    scene = str(d / "scene0.mp4")
    voice = str(d / "voice_0_0.mp3")
    _make_scene_video(scene, video_dur)
    _make_voice(voice, voice_dur)

    # закадровая реплика с offset начала сцены (как в _voiceover_events)
    vo_events = [(voice, 0.0)]
    final = str(d / "final_voiceover.mp4")
    _run(asm.build_voiceover_mix_cmd(scene, vo_events, final))

    v = _probe(final, "v")
    a = _probe(final, "a")
    print(f"OK: собран {final}")
    print(f"  видео сцены:      {video_dur:.1f}s")
    print(f"  закадровый голос: {voice_dur:.1f}s (длиннее видео на {voice_dur - video_dur:.1f}s)")
    print(f"  итог видео-поток: {v:.2f}s")
    print(f"  итог аудио-поток: {a:.2f}s")
    голос_цел = a >= voice_dur - 0.15
    print(f"  ГОЛОС НЕ ОБРЕЗАН: {голос_цел} (аудио {a:.2f}s ≥ голос {voice_dur:.1f}s)")
    print(f"  ХВОСТ ВИДЕО: {'тянется до ' + format(v, '.2f') + 's' if v >= voice_dur - 0.15 else 'ОБРЫВ на ' + format(v, '.2f') + 's (видео короче голоса → чёрный/замерший хвост)'}")

    # кадры для осмотра глазами: старт, середина, и ХВОСТ (где голос ещё звучит, а видео могло кончиться)
    frames_dir = d / "frames"
    frames_dir.mkdir()
    for t in (0.5, 3.0, 6.0):   # 6.0s — после конца видео (5s), голос ещё идёт
        fp = str(frames_dir / f"frame_{t}s.png")
        subprocess.run(
            ["ffmpeg", "-y", "-ss", str(t), "-i", final, "-frames:v", "1", fp],
            check=True, capture_output=True)
    print(f"  кадры для осмотра: {frames_dir}/ (0.5s, 3.0s, 6.0s)")
    print(f"FINAL_MP4={final}")
    print(f"FRAMES_DIR={frames_dir}")


if __name__ == "__main__":
    main()
