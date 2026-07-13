"""Судья аудио-QA: сверяет распознанную озвучку с исходной репликой.

STT-транскрипт нормализуется и сравнивается с ожидаемым текстом через
difflib.SequenceMatcher.ratio (порог из конфига). Ниже порога → reject (брак
озвучки — «каша/пение»). STT недоступен (transcribe → None) → ok (graceful,
ролик не блокируется). STT-функция инъектируется (тесты подменяют).
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from backend.agents.content.factory import stt_client

_PUNCT = re.compile(r"[^\w\s]", flags=re.UNICODE)
_SPACES = re.compile(r"\s+")


def normalize(text: str) -> str:
    """Нормализует текст для сравнения: lower, без пунктуации, один пробел.

    Args:
        text: исходная строка.

    Returns:
        Нормализованная строка.
    """
    t = _PUNCT.sub(" ", text.lower())
    return _SPACES.sub(" ", t).strip()


def judge_voice(
    audio_path: str, expected_text: str, *,
    transcribe=stt_client.transcribe, threshold: float,
) -> dict:
    """Оценивает озвучку сверкой с ожидаемой репликой. Graceful: STT None → ok.

    Args:
        audio_path: путь к voice_N.mp3.
        expected_text: исходный текст реплики сцены (Line.text).
        transcribe: STT-функция audio_path → текст|None (инъекция).
        threshold: ratio ниже → reject.

    Returns:
        {"score": float, "verdict": "ok"|"reject", "transcript": str | None}.
    """
    transcript = transcribe(audio_path)
    if transcript is None:
        return {"score": threshold, "verdict": "ok", "transcript": None}
    score = SequenceMatcher(None, normalize(expected_text), normalize(transcript)).ratio()
    verdict = "reject" if score < threshold else "ok"
    return {"score": score, "verdict": verdict, "transcript": transcript}
