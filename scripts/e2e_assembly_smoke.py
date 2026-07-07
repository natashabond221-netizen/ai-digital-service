"""Одноразовый smoke: собирает мини-ролик из 2 синтетических клипов через assembler.

Проверяет, что build_norm_cmd/build_concat_cmd реально исполняются ffmpeg.
Запуск: .venv/bin/python scripts/e2e_assembly_smoke.py
Требует установленный ffmpeg. НЕ входит в pytest-suite.
"""
import subprocess
import tempfile
from pathlib import Path

from backend.agents.content.factory import assembler as asm


def _make_clip(path: str, color: str, dur: float) -> None:
    """Синтезирует тестовый клип через ffmpeg lavfi.

    Args:
        path: Путь для сохранения клипа.
        color: Цвет фона (red, blue, green и т.д.).
        dur: Длительность в секундах.
    """
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i",
         f"color=c={color}:s=640x360:d={dur}", "-f", "lavfi",
         "-i", f"sine=frequency=440:duration={dur}",
         "-shortest", "-c:v", "libx264", "-c:a", "aac", path],
        check=True, capture_output=True)


def main() -> None:
    """Главный smoke-тест: создаёт, нормализует и склеивает клипы."""
    d = Path(tempfile.mkdtemp())
    s0, s1 = str(d / "s0.mp4"), str(d / "s1.mp4")
    _make_clip(s0, "red", 3.0)
    _make_clip(s1, "blue", 3.0)
    n0, n1 = str(d / "n0.mp4"), str(d / "n1.mp4")
    subprocess.run(asm.build_norm_cmd(s0, n0, muted=False), check=True, capture_output=True)
    subprocess.run(asm.build_norm_cmd(s1, n1, muted=True), check=True, capture_output=True)
    final = str(d / "final.mp4")
    subprocess.run(asm.build_concat_cmd([n0, n1], [3.6, 3.6], final),
                   check=True, capture_output=True)
    assert Path(final).exists() and Path(final).stat().st_size > 0
    print(f"OK: собран {final} ({Path(final).stat().st_size} байт)")


if __name__ == "__main__":
    main()
