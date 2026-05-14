"""
TenChat — заглушка активности компании за 30 дней.

У TenChat нет публичного REST-API для поиска по ИНН/названию.
В Sprint 2 это **заглушка**: детерминированно по ИНН возвращает
«активна» / «неактивна», чтобы воронку и Pain-Mapper можно было
прогонять без интернета.

Когда появится: либо договариваемся о неофициальном API через
Wazzup/Edna, либо парсим публичные посты автора по ссылке из
карточки лида (если она есть) — это Sprint 3+.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass
class TenChatResult:
    """Сырой ответ — кладётся в `lead.enrichment["tenchat"]`."""
    fetched_at: str
    found_profile: bool = False
    posts_last_30d: int = 0
    is_active_30d: bool = False
    is_mock: bool = True
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


async def lookup(inn: str | None) -> TenChatResult:
    """Mock: ~40% компаний «активны» в TenChat (h % 5 < 2)."""
    result = TenChatResult(fetched_at=datetime.now(timezone.utc).isoformat())
    if not inn:
        result.error = "no_inn"
        return result

    h = sum(int(c) for c in inn if c.isdigit())
    bucket = h % 5
    if bucket < 2:
        result.found_profile = True
        result.posts_last_30d = (h * 2) % 25 + 1  # 1..25
        result.is_active_30d = result.posts_last_30d >= 3
    return result


def tenchat_to_features(result: TenChatResult) -> dict[str, bool]:
    """Маппинг → бинарный признак для scorer (см. SIGNALS_V1)."""
    return {
        "tenchat_active": result.is_active_30d,
    }
