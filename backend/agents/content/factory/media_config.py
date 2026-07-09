"""Константы медиа-генерации B2a (модели KIE, TTS, Suno, тайминги, пути).

Провайдеры/модели — параметры, не хардкод логики. Идентификаторы и input-контракты
ДОКАЗАНЫ ручной R&D-сессией 2026-07-02 (см. память project_content_video_grok_pipeline
и media/reels_demo/) — НЕ угаданы. Менять только сверившись с реальным прогоном.
"""
from __future__ import annotations

import os
from pathlib import Path

KIE_BASE_URL = "https://api.kie.ai"

# KIE jobs-модели (createTask), контракты доказаны в R&D 2026-07-02
KIE_REF_MODEL = "google/nano-banana"            # «паспортное фото» каста (text→image)
KIE_SCENE_FRAME_MODEL = "nano-banana-pro"       # герой в обстановке (image→image)
KIE_AVATAR_MODEL = "kling/ai-avatar-standard"   # говорящая сцена (image_url+audio_url)

# Немые (b-roll) сцены: Kling v2.5 Turbo image→video (контракт выверен smoke
# 2026-07-09 — model на jobs/createTask, ответ ложится на KieClient). Анимирует
# НАШ старт-кадр → чинит этничность (veo генерил людей с нуля, игнорируя кадры).
KIE_SILENT_VIDEO_MODEL = "kling/v2-5-turbo-image-to-video-pro"
KLING_NEGATIVE_PROMPT = "blurry, distorted, low quality, deformed, extra limbs"
KLING_CFG_SCALE = 0.5

# Метка провайдера для prompt_library (на развилку генерации НЕ влияет)
DEFAULT_VIDEO_PROVIDER = "kling"

# ElevenLabs TTS: модель text-to-dialogue-v3, input = dialogue-МАССИВ + language_code
# (НЕ tts-multilingual-v2, НЕ {"text","voice"} — доказано, иначе 422)
TTS_MODEL = "elevenlabs/text-to-dialogue-v3"
TTS_VOICE = "EkK5I93UQWFDigLMpZcX"              # конкретный voice_id (НЕ "default")
TTS_LANGUAGE = "ru"

# Каст голосов ElevenLabs (premade voice_id, мультиязычны — русский через v3).
# Группировка пол+возраст. voice_id выверены по докам ElevenLabs, живая проверка
# на VPS постдеплойно (KIE-обёртка должна принять premade-id; legacy EkK5 — community-голос).
VOICE_CAST: dict[str, list[str]] = {
    "female_young": ["21m00Tcm4TlvDq8ikWAM",   # Rachel — спокойный
                     "EXAVITQu4vr4xnSDxMaL",   # Bella — мягкий
                     "XrExE9yKIg1WjnnlVkGX"],  # Matilda — тёплый
    "female_adult": ["pMsXgVXv3BLzUgSXRplE"],  # Serena — приятный, зрелый
    "male_young":   ["ErXwobaYiN019PkySvjV",   # Antoni — универсальный
                     "TX3LPaxmHKxFdv7VOQHJ",   # Liam — нейтральный
                     "TxGEqnHWrfWFTfGW9XjX"],  # Josh — глубокий
    "male_adult":   ["pNInz6obpgDQGcFmaJgB",   # Adam — глубокий, зрелый
                     "onwK4e9ZLuTAKqWW03F9"],  # Daniel — диктор
    "female_child": ["jBpfuIE2acCO8z3wKNLl",   # Gigi — детский
                     "zrHiDhphv9ZnVXBqCLjz"],  # Mimi — детский
    "male_child":   ["jBpfuIE2acCO8z3wKNLl",   # Gigi — детский (нейтральный, муж. детского premade нет)
                     "zrHiDhphv9ZnVXBqCLjz"],  # Mimi — детский
}
# fallback при неопределённом поле — нейтральный ИЗ каста (НЕ легаси TTS_VOICE,
# он мужской → ломал бы женских персонажей со старыми записями)
VOICE_FALLBACK = "ErXwobaYiN019PkySvjV"  # Antoni

# Suno: ОТДЕЛЬНЫЙ эндпоинт /api/v1/generate (НЕ jobs/createTask), нужен callBackUrl
# (см. media_clients.generate_music_suno). model=V4, результат в sunoData[].audioUrl.
SUNO_MODEL = "V4"
SUNO_CALLBACK_URL = "https://api.aidigitalservice.ru/webhooks/suno-noop"  # заглушка (реальный вебхук не нужен, тянем polling'ом)

# Скачивание с CDN KIE (aiquickdraw/redpandaai) требует User-Agent, иначе 403
DOWNLOAD_UA = "Mozilla/5.0 (compatible; AiDigitalService/1.0)"

# Тайминги polling (сек). MAX_WAIT — из env (крутить на VPS без пересборки образа).
REF_MAX_WAIT = int(os.environ.get("FACTORY_REF_MAX_WAIT", "180"))
REF_POLL = 3
FRAME_MAX_WAIT = int(os.environ.get("FACTORY_FRAME_MAX_WAIT", "180"))
FRAME_POLL = 3
# Kling генерит ~302с (smoke 2026-07-09) — 300с мало. 600с = 2× запас.
# env-настройка в едином стиле с ref/frame-таймаутами (префикс FACTORY_).
VIDEO_MAX_WAIT = int(os.environ.get("FACTORY_VIDEO_MAX_WAIT", "600"))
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
