"""Шаблон follow-up'а для Re-engagement Agent.

Версионирование по аналогии с PAIN_MAPPER_VERSION. При изменении текста
ОБЯЗАТЕЛЬНО bump'нуть REENGAGEMENT_VERSION — это уйдёт в
enrichment.reengagement_log.version и template_version
outreach_attempts, чтобы при A/B-анализе сегментировать.
"""
from __future__ import annotations

import re

REENGAGEMENT_VERSION = "v1"

# Срезает любое количество "Re:" / "RE:" / "re:" в начале, в любом регистре,
# с произвольными пробелами вокруг двоеточия и между префиксами.
_RE_PREFIX_PATTERN = re.compile(r"^(?:\s*re\s*:\s*)+", re.IGNORECASE)


def _normalize_subject(original: str) -> str:
    """Гарантирует ровно один `Re: ` префикс в начале темы.

    Args:
        original: исходный subject (например, из outreach_attempts.subject
            последней отправки этому лиду).

    Returns:
        Строка вида `Re: <тема>`. Если исходная тема уже была `Re: X`,
        `RE:RE: X` и т.п. — все префиксы удаляются, добавляется один.
    """
    stripped = _RE_PREFIX_PATTERN.sub("", original)
    return f"Re: {stripped}"
