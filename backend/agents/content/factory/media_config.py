"""Константы медиа-генерации B2a (модели KIE, TTS, Suno, тайминги, пути).

Провайдеры/модели — параметры, не хардкод логики. Идентификаторы и input-контракты
ДОКАЗАНЫ ручной R&D-сессией 2026-07-02 (см. память project_content_video_grok_pipeline
и media/reels_demo/) — НЕ угаданы. Менять только сверившись с реальным прогоном.
"""
from __future__ import annotations

from pathlib import Path

KIE_BASE_URL = "https://api.kie.ai"

# KIE jobs-модели (createTask), контракты доказаны в R&D 2026-07-02
KIE_REF_MODEL = "google/nano-banana"            # «паспортное фото» каста (text→image)
KIE_SCENE_FRAME_MODEL = "nano-banana-pro"       # герой в обстановке (image→image)
KIE_AVATAR_MODEL = "kling/ai-avatar-standard"   # говорящая сцена (image_url+audio_url)

# Провайдер немых text-to-video сцен (Veo3 Fast — доказан в R&D для заездов/сюжетных)
DEFAULT_VIDEO_PROVIDER = "veo"

# ElevenLabs TTS: модель text-to-dialogue-v3, input = dialogue-МАССИВ + language_code
# (НЕ tts-multilingual-v2, НЕ {"text","voice"} — доказано, иначе 422)
TTS_MODEL = "elevenlabs/text-to-dialogue-v3"
TTS_VOICE = "EkK5I93UQWFDigLMpZcX"              # конкретный voice_id (НЕ "default")
TTS_LANGUAGE = "ru"

# Suno: ОТДЕЛЬНЫЙ эндпоинт /api/v1/generate (НЕ jobs/createTask), нужен callBackUrl
# (см. media_clients.generate_music_suno). model=V4, результат в sunoData[].audioUrl.
SUNO_MODEL = "V4"
SUNO_CALLBACK_URL = "https://api.aidigitalservice.ru/webhooks/suno-noop"  # заглушка (реальный вебхук не нужен, тянем polling'ом)

# Скачивание с CDN KIE (aiquickdraw/redpandaai) требует User-Agent, иначе 403
DOWNLOAD_UA = "Mozilla/5.0 (compatible; AiDigitalService/1.0)"

# Тайминги polling (сек)
REF_MAX_WAIT = 60
REF_POLL = 3
FRAME_MAX_WAIT = 90
FRAME_POLL = 3
VIDEO_MAX_WAIT = 300
VIDEO_POLL = 5
VOICE_MAX_WAIT = 90
VOICE_POLL = 3
MUSIC_MAX_WAIT = 180
MUSIC_POLL = 5

# Куда складывать сгенерированные ассеты
MEDIA_DIR = Path(__file__).resolve().parents[4] / "media" / "factory"

# ── VLM-QA артефактов (Sprint video-artifacts) ──────────────────────────
QA_ENABLED = True              # мастер-выключатель; False → узел проходит насквозь
QA_SCORE_THRESHOLD = 6         # score < порога → reject
QA_RETRY_BUDGET = 4            # глобальный лимит перегенераций на ролик
QA_MAX_ATTEMPTS_PER_SCENE = 2  # лимит попыток на одну сцену
QA_FRAMES_PER_SCENE = 3        # кадров на оценку (смещены к движению)
QA_VISION_TASK = "vision"      # task_type роутера для судьи
