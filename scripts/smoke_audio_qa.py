"""Live smoke аудио-QA: реальный faster-whisper на годном mp3 → ratio ≥ порог.

Не pytest (тянет модель + аудио). Запуск вручную/в CI с моделью:
    python scripts/smoke_audio_qa.py path/to/voice.mp3 "ожидаемый текст реплики"
"""
from __future__ import annotations

import sys

from backend.agents.content.factory import audio_qa, media_config as cfg
from backend.agents.content.factory import stt_client


def main() -> None:
    audio_path = sys.argv[1]
    expected = sys.argv[2]
    v = audio_qa.judge_voice(audio_path, expected,
                             transcribe=stt_client.transcribe,
                             threshold=cfg.AUDIO_QA_THRESHOLD)
    print(f"expected : {expected!r}")
    print(f"transcript: {v['transcript']!r}")
    print(f"score={v['score']:.2f} verdict={v['verdict']} (порог {cfg.AUDIO_QA_THRESHOLD})")
    sys.exit(0 if v["verdict"] == "ok" else 1)


if __name__ == "__main__":
    main()
