"""Состояние графа B2a (генератор медиа-ассетов)."""
from __future__ import annotations

from typing import TypedDict

from backend.agents.content.factory.schemas import VideoBrief


class GeneratorState(TypedDict):
    """State для B2a (медиа-генератор).

    Содержит входные параметры (ниша, тема), конфиг (провайдер видео, сабтитры)
    и наработанные ассеты (сцены, кадры, видео, музыка, финальный результат).
    """

    # вход (из storyboards)
    storyboard_id: str | None
    niche: str
    topic: str
    video_provider: str  # провайдер немых сцен (veo | seedance)
    subtitles_enabled: bool
    image_provider: str  # провайдер кадров (kie | openrouter)
    video_provider_platform: str  # платформа видео-сцен (kie | openrouter)
    audio_provider: str  # провайдер озвучки (kie | openrouter)
    video_model: str  # модель видео (wan-2.6 | seedance-1-5-pro | ...)
    aspect_ratio: str  # ориентация "9:16"|"16:9"|"1:1"
    mode: str  # режим сценария (sales_reels | music_clip | ...) — влияет на линию
    brief: VideoBrief | None

    # наработанные ассеты
    scene_prompts: list[dict]
    scene_voices: list[dict]  # [{index, lines:[{role,on_screen,path|None}]}] — по реплике
    ref_frames: dict  # role → путь к «паспортному» кадру
    scene_frames: list[dict]  # [{index, path|None}] — герой в обстановке
    scene_videos: list[dict]  # [{index, path|None, task_id, status, muted}]
    music_path: str | None
    final_video_path: str | None
    draft_id: str | None
    errors: list[str]

    # QA-петля (video-artifacts)
    scene_scores: list[dict]      # [{index, take, score, verdict, reasons, path}]
    qa_retry_budget: int          # глобальный остаток перегенераций на ролик
    retry_indices: list[int]      # какие сцены перегенерировать (пусто → все)
    scene_attempts: dict[int, int]  # index → номер попытки

    # Аудио-QA петля (STT-сверка озвучки)
    audio_scores: list[dict]           # [{index, take, score, verdict, transcript, expected, path}]
    audio_qa_budget: int               # остаток перегенераций голоса на ролик
    audio_retry_indices: list[int]     # какие голоса перегенерить
    audio_scene_attempts: dict[int, int]  # index → номер попытки голоса
