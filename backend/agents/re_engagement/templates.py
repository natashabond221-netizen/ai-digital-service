"""Шаблон follow-up'а для Re-engagement Agent.

Версионирование по аналогии с PAIN_MAPPER_VERSION. При изменении текста
ОБЯЗАТЕЛЬНО bump'нуть REENGAGEMENT_VERSION — это уйдёт в
enrichment.reengagement_log.version и template_version
outreach_attempts, чтобы при A/B-анализе сегментировать.
"""
from __future__ import annotations

import re
from typing import Protocol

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


class _LeadLike(Protocol):
    """Минимальный контракт лида, нужный для рендеринга. Используем
    Protocol чтобы не тащить SQLAlchemy в этот файл — упростит тесты."""

    fio_director: str | None


def _extract_name_otchestvo(fio: str) -> str | None:
    """Из `Фамилия Имя Отчество` берёт `Имя Отчество`.

    Парсер из Hunter'а кладёт ФИО в порядке "Фамилия Имя Отчество"
    (см. backend/sources/dadata, поле management.name).

    Returns:
        "Имя Отчество" или None если строка содержит менее 3 слов / пустая.
    """
    parts = (fio or "").split()
    # 2-word FIO здесь намеренно даёт None (fallback на "Добрый день.").
    # Pain-Mapper использует parts[1] в этом случае, но для re-engagement
    # лучше нейтральное приветствие, чем "Иван, добрый день." (выглядит
    # как баг парсинга при отсутствии отчества).
    if len(parts) < 3:
        return None
    return f"{parts[1]} {parts[2]}"


_BODY_TEMPLATE = (
    "{greeting}\n"
    "\n"
    "Пишу уточнить — удалось посмотреть расчёт?\n"
    "\n"
    "Если тема сейчас не актуальна, просто ответьте «не сейчас» — "
    "я больше не буду беспокоить. Если интересно, но не было времени, я подожду.\n"
    "\n"
    "Михаил\n"
)


def render_followup(lead: _LeadLike, original_subject: str) -> tuple[str, str]:
    """Рендерит (subject, body) для re-engagement письма.

    Args:
        lead: лид с возможно заполненным fio_director.
        original_subject: subject первого pitch'а (берётся из
            outreach_attempts.subject последней отправки).

    Returns:
        (subject, body) — оба plain-text. См. spec, секция 4.
    """
    subject = _normalize_subject(original_subject)
    name_oto = _extract_name_otchestvo(lead.fio_director) if lead.fio_director else None
    greeting = f"{name_oto}, добрый день." if name_oto else "Добрый день."
    body = _BODY_TEMPLATE.format(greeting=greeting)
    return subject, body
