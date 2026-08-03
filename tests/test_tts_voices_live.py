"""Live-проверка: KIE elevenlabs/text-to-dialogue-v3 принимает наши voice-строки.

Регрессия на прод-баг 2026-07-10 (422 Invalid voice parameter): voice_id в
VOICE_CAST подбирались вслепую и KIE их отбивал. Тест дёргает реальный KIE
(createTask, без ожидания генерации — этого достаточно, чтобы отличить 422 от
валидного voice и не жечь кредиты на polling).

Требует KIE_API_KEY; без него — skip (обычный CI без секрета не падает и не тратит).
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

from backend.agents.content.factory import media_config as cfg
from backend.services.kie_client import KieClient, KieError

# .env не в git → в worktree его нет; берём из главного дерева проекта
_ROOT = Path(__file__).resolve().parents[1]
_env = _ROOT / "backend" / ".env"
if not _env.exists():
    _env = _ROOT.parents[1] / "backend" / ".env"
load_dotenv(_env)

_KEY = os.environ.get("KIE_API_KEY", "")

# Два маркера намеренно. skipif спасает только машину БЕЗ ключа: как только
# KIE_API_KEY появился в .env, тест начал бить в живой KIE на КАЖДОМ прогоне
# pytest (11 голосов, инцидент 2026-07-20). Метка live + `-m "not live"` в
# pytest.ini выключает его по умолчанию у всех; гонять явно:
#     pytest -m live tests/test_tts_voices_live.py
pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not _KEY, reason="нет KIE_API_KEY — live-probe пропущен"),
]


def _all_cast_voices() -> list[str]:
    """Все уникальные voice-строки из конфига каста (что реально уйдёт в KIE)."""
    voices = {cfg.TTS_VOICE, cfg.VOICE_FALLBACK}
    for pool in cfg.VOICE_CAST.values():
        voices.update(pool)
    return sorted(voices)


async def _accepts(voice: str) -> None:
    """createTask с одним voice; 422 → KieError с '422' в тексте."""
    client = KieClient(cfg.KIE_BASE_URL, _KEY)
    await client._create_task(
        model=cfg.TTS_MODEL,
        input={"dialogue": [{"text": "Привет", "voice": voice}],
               "language_code": cfg.TTS_LANGUAGE},
    )


@pytest.mark.parametrize("voice", _all_cast_voices())
def test_cast_voice_accepted_by_kie(voice: str) -> None:
    """Каждый voice из каста принят KIE (createTask не даёт 422)."""
    try:
        asyncio.run(_accepts(voice))
    except KieError as e:
        if "422" in str(e):
            pytest.fail(f"voice {voice!r} отбит KIE как невалидный (422)")
        raise  # прочие ошибки (сеть/5xx) — не маскируем под успех
