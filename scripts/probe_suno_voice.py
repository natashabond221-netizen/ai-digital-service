"""Probe флоу Suno Voice (клонирование голоса) через KIE.

Три шага доки docs.kie.ai/suno-api:
  1. validate      — загрузить образец голоса → taskId
  2. validate-info — забрать контрольную фразу (человек должен её СПЕТЬ)
  3. generate      — загрузить запись фразы → voiceId

voiceId дальше подставляется в generate-music как personaId
(customMode=true, personaModel=voice_persona, только V5/V5_5).

ВНИМАНИЕ: платные вызовы KIE. Запускать пошагово, по одному этапу.

Использование:
    python scripts/probe_suno_voice.py validate <путь_к_образцу>
    python scripts/probe_suno_voice.py info <task_id>
    python scripts/probe_suno_voice.py generate <task_id> <путь_к_записи_фразы>
"""
from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from backend.agents.content.factory.media_clients import upload_file  # noqa: E402

load_dotenv()

BASE = "https://api.kie.ai"
KEY = os.environ.get("KIE_API_KEY", "")


def _client() -> httpx.AsyncClient:
    """HTTP-клиент с авторизацией KIE."""
    return httpx.AsyncClient(
        timeout=120,
        headers={"Authorization": f"Bearer {KEY}",
                 "Content-Type": "application/json"},
    )


async def step_validate(sample_path: str) -> None:
    """Шаг 1: загрузить образец голоса, получить taskId.

    Args:
        sample_path: локальный путь к записи голоса (10-30 сек пения).
    """
    print(f"→ гружу образец: {sample_path}")
    url = await upload_file(sample_path)
    print(f"✓ загружен: {url}\n")

    body = {"voiceUrl": url, "vocalStartS": 0, "vocalEndS": 30,
            "language": "ru"}
    print(f"→ POST /api/v1/voice/validate\n  {json.dumps(body, ensure_ascii=False)}")
    async with _client() as c:
        r = await c.post(f"{BASE}/api/v1/voice/validate", json=body)
        print(f"\n← HTTP {r.status_code}")
        print(json.dumps(r.json(), ensure_ascii=False, indent=2))


async def step_info(task_id: str) -> None:
    """Шаг 2: забрать контрольную фразу для проверки согласия.

    Args:
        task_id: taskId из шага validate.
    """
    print(f"→ GET /api/v1/voice/validate-info?taskId={task_id}")
    async with _client() as c:
        r = await c.get(f"{BASE}/api/v1/voice/validate-info",
                        params={"taskId": task_id})
        print(f"\n← HTTP {r.status_code}")
        print(json.dumps(r.json(), ensure_ascii=False, indent=2))


async def step_generate(task_id: str, verify_path: str) -> None:
    """Шаг 3: загрузить запись контрольной фразы, получить voiceId.

    Args:
        task_id: taskId из шага validate.
        verify_path: локальный путь к записи СПЕТОЙ контрольной фразы.
    """
    print(f"→ гружу запись фразы: {verify_path}")
    url = await upload_file(verify_path)
    print(f"✓ загружена: {url}\n")

    body = {"taskId": task_id, "verifyUrl": url,
            "voiceName": "Mihail", "singerSkillLevel": "beginner"}
    print(f"→ POST /api/v1/voice/generate\n  {json.dumps(body, ensure_ascii=False)}")
    async with _client() as c:
        r = await c.post(f"{BASE}/api/v1/voice/generate", json=body)
        print(f"\n← HTTP {r.status_code}")
        print(json.dumps(r.json(), ensure_ascii=False, indent=2))


def main() -> None:
    """Разбирает аргументы и запускает нужный шаг."""
    if not KEY:
        sys.exit("KIE_API_KEY не найден в .env")
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd = sys.argv[1]
    if cmd == "validate":
        asyncio.run(step_validate(sys.argv[2]))
    elif cmd == "info":
        asyncio.run(step_info(sys.argv[2]))
    elif cmd == "generate":
        asyncio.run(step_generate(sys.argv[2], sys.argv[3]))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
