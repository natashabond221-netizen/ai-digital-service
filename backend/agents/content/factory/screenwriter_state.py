"""Состояние графа Сценариста."""
from __future__ import annotations

from typing import TypedDict

from backend.agents.content.factory.script_schemas import Script


class ScreenwriterState(TypedDict):
    """Состояние графа Сценариста.

    Attributes:
        mode: режим из реестра.
        topic: тема/бриф.
        aspect_ratio: ориентация "9:16"|"16:9"|"1:1".
        icp_pain: боль ниши из ICP (sales_reels) или None.
        scripts: 3 сгенерированных сценария.
        errors: накопленные ошибки/деградации.
        variant_group: UUID группы вариантов (проставляется на персисте).
        script_ids: UUID сохранённых вариантов (в порядке scripts).
    """

    mode: str
    topic: str
    aspect_ratio: str
    icp_pain: str | None
    scripts: list[Script]
    errors: list[str]
    variant_group: str
    script_ids: list[str]
