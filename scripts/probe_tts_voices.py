"""R&D probe: какие voice-параметры принимает KIE elevenlabs/text-to-dialogue-v3.

Одноразовый исследовательский скрипт (НЕ тест, НЕ прод-код). Только createTask —
результат не ждём: 422 на createTask → voice невалиден, taskId → валиден.
Это экономит кредиты (задача даже не запускается на генерацию).

Запуск:
    python scripts/probe_tts_voices.py "id1" "id2" ...
Без аргументов — берёт диагностическую партию (текущие ID + кандидаты имён).
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

# грузим backend/.env в os.environ (ключ KIE_API_KEY читают клиенты из env)
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
# .env не в git → в worktree его нет; берём из главного дерева проекта, если тут нет
_env = ROOT / "backend" / ".env"
if not _env.exists():
    _env = ROOT.parents[1] / "backend" / ".env"  # .worktrees/<name>/ → корень проекта
load_dotenv(_env)
sys.path.insert(0, str(ROOT))

from backend.services.kie_client import KieClient, KieError  # noqa: E402
from backend.agents.content.factory import media_config as cfg  # noqa: E402


async def probe_one(client: KieClient, voice: str) -> tuple[str, str]:
    """createTask с одним voice; возвращает (voice, вердикт)."""
    try:
        task_id = await client._create_task(
            model=cfg.TTS_MODEL,
            input={"dialogue": [{"text": "Привет", "voice": voice}],
                   "language_code": cfg.TTS_LANGUAGE},
        )
        return voice, f"OK taskId={task_id}"
    except KieError as e:
        msg = str(e)
        verdict = "422-INVALID" if "422" in msg else f"ERR {msg[:120]}"
        return voice, verdict


async def main() -> None:
    key = os.environ.get("KIE_API_KEY", "")
    if not key:
        print("НЕТ KIE_API_KEY в env — probe невозможен")
        sys.exit(1)
    client = KieClient(cfg.KIE_BASE_URL, key)

    candidates = sys.argv[1:] or [
        # текущие (ожидаем 422 — воспроизвести баг)
        "ErXwobaYiN019PkySvjV",   # Antoni (FALLBACK, упал в проде)
        "21m00Tcm4TlvDq8ikWAM",   # Rachel
        "EkK5I93UQWFDigLMpZcX",   # legacy TTS_VOICE
        # гипотеза: KIE ждёт ИМЯ, а не id
        "Rachel", "Antoni", "Adam",
    ]
    for v in candidates:
        voice, verdict = await probe_one(client, v)
        print(f"{voice:24} → {verdict}")


if __name__ == "__main__":
    asyncio.run(main())
