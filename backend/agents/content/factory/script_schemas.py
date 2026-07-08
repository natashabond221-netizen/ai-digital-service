"""Схемы сценария — контракт Сценариста. Форматно-нейтральное ядро + под-брифы.

Script — товар Сценариста (любой режим). Beat крупнее кадра: Режиссёр раскладывает
бит в 1+ сцен. music_brief/pain — опциональные под-брифы конкретных режимов.
См. спеку 2026-07-08-screenwriter-agent-design.md.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class Beat(BaseModel):
    """Один сюжетный бит (НЕ кадр).

    Attributes:
        index: порядковый номер бита (с 0).
        purpose: роль в драматургии ("завязка"|"поворот"|"развязка"|"припев"...).
        action: что происходит в бите.
        who: кто в кадре (роли; пусто — без героев).
        line: реплика одной строкой; для music_clip — фрагмент лирики сцены
            (None — без речи/вокала в кадре).
        sung_on_screen: music_clip — персонаж поёт в кадре (→ липсинк-сцена).
    """

    index: int
    purpose: str
    action: str
    who: list[str] = Field(default_factory=list)
    line: str | None = None
    sung_on_screen: bool = False


class MusicBrief(BaseModel):
    """Бриф трека для Suno (music_clip).

    Attributes:
        suno_prompt: промпт стиля/жанра для Suno.
        lyrics: черновая лирика (None — инструментал).
        structure: желаемая структура ("куплет-припев-куплет").
    """

    suno_prompt: str
    lyrics: str | None = None
    structure: str


class Script(BaseModel):
    """Сценарий ролика — товар Сценариста. Форматно-нейтральное ядро.

    Attributes:
        mode: режим из реестра.
        topic: тема/бриф (любая).
        logline: одна фраза о чём это.
        tone: настроение/тон.
        beats: сюжетные биты (3-N).
        message: финальный посыл/CTA-мысль.
        pain: sales_reels/ad_custom — боль (ICP или бриф заказчика).
        music_brief: music_clip — бриф трека.
        target_duration_sec: ориентир длины.
        aspect_ratio: ориентация "9:16"|"16:9"|"1:1".
    """

    mode: str
    topic: str
    logline: str
    tone: str
    beats: list[Beat] = Field(default_factory=list)
    message: str
    pain: str | None = None
    music_brief: MusicBrief | None = None
    target_duration_sec: float | None = None
    aspect_ratio: str = "9:16"
