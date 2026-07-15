"""E2E-smoke формата «закадр-нарратив»: реальный assemble_node на ffmpeg + ffprobe-ассерты.

Ловит грабли монтажа, невидимые юнитам (fake_run): аутро срезано -shortest, xfade на
muted-эмблеме, обрыв музыки на аутро, часовой ролик от freeze-tail. Требует ffmpeg
(+libass для субтитров — на Mac субтитры не прожгутся, гнать в docker backend/на VPS).
Запуск: .venv/bin/python scripts/e2e_narrator_smoke.py
"""
import subprocess
import tempfile
from pathlib import Path

from backend.agents.content.factory import assembly_nodes as an
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.schemas import HeroProfile, Line, Scene, VideoBrief

N_SCENES = 3
CLIP_DUR = 5.0
VOICE_DUR = 3.0


def _make_silent_clip(path: str, color: str) -> None:
    """Немой видеоклип (цвет) нужной длительности."""
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c={color}:s=640x360:d={CLIP_DUR}",
         "-c:v", "libx264", "-t", str(CLIP_DUR), path],
        check=True, capture_output=True)


def _make_voice(path: str, freq: int) -> None:
    """mp3-«голос» с реальной ненулевой длительностью (ffprobe даст VOICE_DUR)."""
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={VOICE_DUR}",
         "-c:a", "libmp3lame", path],
        check=True, capture_output=True)


def _make_music(path: str) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=30",
         "-c:a", "libmp3lame", path],
        check=True, capture_output=True)


def _probe_dur(path: str) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        check=True, capture_output=True, text=True)
    return float(out.stdout.strip())


def _probe_audio_dur(path: str) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
        check=True, capture_output=True, text=True)
    return float(out.stdout.strip())


def main() -> None:
    d = Path(tempfile.mkdtemp())
    # media_config.MEDIA_DIR → tmp (assemble_node пишет туда workdir)
    cfg.MEDIA_DIR = d
    # фейковая эмблема (реальный PNG через ffmpeg — нужен настоящий кадр для -loop)
    emblem = d / "outro_emblem.png"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=navy:s=720x1280:d=0.1",
                    "-frames:v", "1", str(emblem)], check=True, capture_output=True)
    cfg.OUTRO_ENABLED = True
    cfg.OUTRO_EMBLEM_PATH = emblem
    cfg.OUTRO_DURATION_SEC = 3.5

    scenes, scene_videos, scene_voices = [], [], []
    for i in range(N_SCENES):
        vid = str(d / f"vid{i}.mp4")
        _make_silent_clip(vid, ["red", "green", "blue"][i])
        voice = str(d / f"voice_{i}_0.mp3")
        _make_voice(voice, 300 + i * 100)
        scenes.append(Scene(index=i, visual_desc=f"сцена {i}", motion="наезд",
                            shot_type="средний", duration_sec=CLIP_DUR,
                            lines=[Line(role="narrator", text=f"фрагмент рассказа номер {i} про боль бизнеса")],
                            cast_in_scene=[]))
        scene_videos.append({"index": i, "path": vid, "muted": True})
        scene_voices.append({"index": i, "lines": [{"role": "narrator", "on_screen": False, "path": voice}]})

    hero = HeroProfile(name="X", appearance="a" * 30, voice_desc="d", role="r", voice_id="Adam")
    brief = VideoBrief(world="w", style_preset="cinematic", scenes=scenes, hero=hero,
                       cast=[hero], niche="sales_reels", topic="t")
    music = str(d / "music.mp3")
    _make_music(music)

    state = {"brief": brief, "niche": "sales_reels", "errors": [],
             "scene_videos": scene_videos, "scene_voices": scene_voices,
             "scene_prompts": [], "music_path": music, "subtitles_enabled": True,
             "aspect_ratio": "9:16", "mode": "sales_reels", "final_video_path": None}

    result = an.assemble_node(state)
    final = result["final_video_path"]
    assert Path(final).exists() and Path(final).stat().st_size > 0, "финал не собран"

    total = _probe_dur(final)
    audio = _probe_audio_dur(final)
    # аутро реально в конце: total ≈ Σклипов(с PAD) + аутро − xfade-нахлёсты, но точно
    # БОЛЬШЕ суммы одних клипов (аутро не срезано -shortest)
    approx_clips = N_SCENES * (CLIP_DUR + an.asm.PAD)
    assert total > approx_clips, f"аутро срезано? total={total:.1f} <= клипы={approx_clips:.1f}"
    # НЕ «часовой» ролик (регресс freeze-tail 2026-07-13)
    assert total < 120, f"часовой ролик — freeze-tail сломан: total={total:.1f}с"
    # музыка не оборвалась на аутро: аудио ≈ длине видео (±1с на xfade/кодек)
    assert abs(audio - total) < 1.5, f"музыка оборвана: audio={audio:.1f} vs video={total:.1f}"

    print(f"OK: narrator-ролик собран {final}")
    print(f"    total={total:.2f}с audio={audio:.2f}с (клипы≈{approx_clips:.1f}, +аутро 3.5с)")
    print(f"    errors={state['errors']}")


if __name__ == "__main__":
    main()
