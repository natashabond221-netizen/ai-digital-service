"""E2E-доказательство: полная генерация говорящей сцены с новым voice → MP3.

Не только createTask (не-422), а create_and_wait до готового аудио — доказывает,
что говорящая сцена больше не падает. Один голос, короткая реплика (минимум кредитов).
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
_env = ROOT / "backend" / ".env"
if not _env.exists():
    _env = ROOT.parents[1] / "backend" / ".env"
load_dotenv(_env)
sys.path.insert(0, str(ROOT))

from backend.services.kie_client import KieClient  # noqa: E402
from backend.agents.content.factory import media_config as cfg  # noqa: E402


async def main() -> None:
    key = os.environ.get("KIE_API_KEY", "")
    if not key:
        print("НЕТ KIE_API_KEY"); sys.exit(1)
    voice = sys.argv[1] if len(sys.argv) > 1 else cfg.VOICE_CAST["male_adult"][0]
    client = KieClient(cfg.KIE_BASE_URL, key)
    print(f"model={cfg.TTS_MODEL} voice={voice!r} lang={cfg.TTS_LANGUAGE}")
    url, task_id = await client.create_and_wait(
        model=cfg.TTS_MODEL,
        input={"dialogue": [{"text": "Здравствуйте! Это тест озвучки.", "voice": voice}],
               "language_code": cfg.TTS_LANGUAGE},
        max_wait=cfg.VOICE_MAX_WAIT, poll_interval=cfg.VOICE_POLL,
    )
    print(f"SUCCESS taskId={task_id}")
    print(f"audio_url={url}")


if __name__ == "__main__":
    asyncio.run(main())
