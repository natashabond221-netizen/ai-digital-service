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
# Герой в обстановке (image→image). Модель выбрана пробами на живом API
# 2026-07-20 по единственному критерию — узнаётся ли лицо с референс-фото:
#   seedream/4.5-edit       6.5 кр  лицо + одежда держит даже крупным планом
#   google/nano-banana-edit 4 кр    узнаётся на дальнем плане (запасная)
#   nano-banana-pro         18 кр   референс принимает, но лицо рисует чужое
# Контракт seedream: prompt, image_urls (МАССИВ), aspect_ratio, quality.
KIE_SCENE_FRAME_MODEL = "seedream/4.5-edit"
KIE_SCENE_FRAME_FALLBACK_MODEL = "google/nano-banana-edit"
# "basic" = 2K, "high" = 4K. Без поля API отвечает "This field is required".
KIE_SCENE_FRAME_QUALITY = "basic"

# Сборщик кадра КЛИПА — отдельно от контент-фабрики выше. Прод-жалоба
# 2026-08-04: «у ребёнка в последней сцене в кадре другой ребёнок». A/B на
# живом API (scripts/probe_frame_models_ab.py, 6 кадров, ~45 кр.) показал, что
# виноват сборщик кадра, а не Grok и не нехватка пикселей:
#   seedream/4.5-edit basic  подменил лицо девочки, героя одел в костюм Деда
#                            Мороза вместо дня рождения; на взрослом наборе
#                            выдал мультяшный рисунок с текстом в кадре
#   seedream/4.5-edit high   фотореализм есть, но лицо ГЕРОЯ чужое — гипотеза
#                            «мало пикселей» не подтвердилась
#   nano-banana-2 2K         оба набора: все лица узнаваемы, текста нет
#
# Прод-ревью 2026-08-13: nano-banana-2 лицо НЕ удержала — в первой сцене
# вместо героя чужой бородатый мужчина. На ручной пробе в кабинете KIE
# qwen3/pro-image-to-image держала лицо лучше, на неё и перешли.
#
# ⚠ КОНТРАКТ ПОЛЕЙ У КАЖДОЙ МОДЕЛИ СВОЙ, имена совпадают обманчиво:
#   seedream/4.5-edit  image_urls + quality
#   nano-banana-2      image_input + image_size(=разрешение) + aspect_ratio
#   qwen3/pro-i2i      image_urls + image_size(=ПРОПОРЦИИ) + resolution
# `image_size` есть у двух моделей и значит РАЗНОЕ. Поэтому у клипа свои
# константы: подмена seedream-констант выше тихо сломала бы контент-фабрику
# (media_nodes.py), где контракт остался seedream'овский.
# Прод-ревью 2026-09-04: qwen3 дорисовала герою волосы, а дочери сменила
# причёску — тот же дефект «лицо не удержано», четвёртый подряд. Она же
# отбила прогон по рейт-лимиту Alibaba Model Studio: 11 сцен ушли залпом,
# ответ «Requests rate limit exceeded», 0 из 11 кадров, клип мёртв за 40 с.
# Перешли на Seedream 5 Lite — другой провайдер (ByteDance), значит и
# лимиты чужие, а `quality="basic"` даёт те же 2K, что просили у Qwen.
#   seedream/5-lite  prompt + image_urls + aspect_ratio + quality — ВСЕ
#                    четыре обязательные; ни prompt_extend, ни
#                    negative_prompt эта модель не знает, поэтому запреты
#                    (текст в кадре, диспропорция головы, коллаж) живут
#                    внутри основного промпта — см. build_scene_prompt.
# СБОРЩИКА КАДРА БОЛЬШЕ НЕТ. Разведка 08.09.2026 (4 живые пробы, 228 кр.):
# дефект «лицо не удержано» жил в промежуточном звене «фото → кадр → видео»,
# а не в конкретной модели — на нём подряд сломались seedream 4.5,
# nano-banana-2, qwen3 и seedream 5 (папе дорисовывали волосы, дочери меняли
# причёску). `bytedance/seedance-2-mini` принимает фото участников НАПРЯМУЮ
# в видеомодель полем `reference_image_urls` (до 9 шт.), и лица держатся —
# проверено на двух лицах, на сюжете из строки песни и на смешанном составе
# (двое людей + фото места).
#   ⚠ КОНТРАКТ: референсы — `reference_image_urls`; `first_frame_url` у той
#   же модели значит ДРУГОЕ (один стартовый кадр) и вернул бы пересборку.
#   `generate_audio` по умолчанию true и УДОРОЖАЕТ генерацию — у нас своя
#   песня, звук модели не нужен.
CLIP_VIDEO_MODEL = "bytedance/seedance-2-mini"
# 480p (3.8 кр/с) против 720p (8.2). Ревью Михаила 08.09: на телефоне
# разницы с прежним 720p не увидел, а клип дешевеет вдвое.
CLIP_VIDEO_RESOLUTION = "480p"
# Сцена без единого фото (клип про город, страну, путешествие): подавать
# пустые референсы нельзя — модель нарисует случайных людей. Grok уже
# подключён, отдельный провайдер не заводим, и он вдвое дешевле seedance
# на этой задаче (2.4 кр/с против 3.8).
CLIP_TEXT_VIDEO_MODEL = "grok-imagine/text-to-video"
# Ограничитель залпа: прод 04.09.2026 — 11 запросов разом получили от
# Alibaba «Requests rate limit exceeded», и клип умер за 40 секунд.
CLIP_VIDEO_CONCURRENCY = 4
KIE_AVATAR_MODEL = "kling/ai-avatar-standard"   # говорящая сцена (image_url+audio_url)
# Цена выверена живой пробой 29.09.2026 (task 2227ff5f125e2f27fa67786a69bf9de1):
# 32 кредита за 4.8 с = 6.7 кр/с = 16 ₽ по курсу 0.5 ₽/кр. Длительность сцены
# задаёт длина поданного аудио, отдельного параметра нет.
AVATAR_CREDITS_PER_SEC = 6.7

# Немые (b-roll) сцены: Kling v2.5 Turbo image→video (контракт выверен smoke
# 2026-07-09 — model на jobs/createTask, ответ ложится на KieClient). Анимирует
# НАШ старт-кадр → чинит этничность (veo генерил людей с нуля, игнорируя кадры).
KIE_SILENT_VIDEO_MODEL = "kling/v2-5-turbo-image-to-video-pro"
KLING_NEGATIVE_PROMPT = "blurry, distorted, low quality, deformed, extra limbs"
KLING_CFG_SCALE = 0.5

# Grok Imagine image→video — выбран для клипа к песне: 18 кредитов за 6 сек
# в 720p против 40 у Kling (проба 2026-07-20). duration — СТРОКА, иначе 500.
# 30 сек доступны только в 480p (720p+30s = таймаут upstream), поэтому режем
# клип на куски по 6 секунд.
GROK_VIDEO_MODEL = "grok-imagine/image-to-video"
GROK_RESOLUTION = "720p"
GROK_ASPECT = "9:16"
GROK_MODE = "normal"

# Grok Imagine 1.5 Preview — модель клипа с несколькими лицами. Держит ВСЕ
# лица собранного кадра все 15 секунд: никто не подменён, число людей не
# меняется, черты между людьми не перетекают (живая проба 2026-08-03,
# scripts/probe_grok_multiface.py). 45 кредитов за 15 секунд.
# Старую GROK_VIDEO_MODEL НЕ трогаем: на ней контент-фабрика, и контракты
# полей расходятся — у 1.5 duration уходит ЧИСЛОМ, у старой СТРОКОЙ (иначе
# HTTP 500). Отсюда и отдельная функция в media_clients, а не флаг.
GROK_VIDEO_MODEL_15 = "grok-imagine-video-1-5-preview"
GROK_CLIP_DURATION = 15
# Длина одной сцены. Было 15 — прод-ревью 2026-09-14 (демо-клип): кадр по
# 15 секунд зритель читает как затянутый, клип стоит на месте. Десять
# секунд держат темп, а цена почти не меняется: тариф посекундный
# (seedance 3.8 кр/с на 480p), и 14×10 с стоят ровно столько же, сколько
# 9×15 с — разница в секундах картинки, не в деньгах.
# Диапазон модели 4-15 с (`generate_video_seedance`), 10 в него укладывается.
CLIP_SCENE_SEC = 10
# Сцены по смыслу песни (прод-ревью 06.10, клип родителям): сцена длится
# столько, сколько поётся её смысловой кусок, — по таймкодам Suno. Границы
# модели видео 4-15 с: кусок короче сливается с соседом, длиннее — снимается
# несколькими кадрами про одно и то же. CLIP_SCENE_SEC остаётся длиной сцены,
# когда таймкодов нет (песня старше suno_audio_id), и длиной сцены без фото —
# контракт длительностей Grok text-to-video не выверен.
CLIP_SCENE_MIN_SEC = 4.0
CLIP_SCENE_MAX_SEC = 15
# Последняя сцена держится на секунду дольше последнего спетого слова:
# обрыв картинки на самом слове читается как монтажная ошибка.
CLIP_SCENE_END_PAD_SEC = 1.0

# Потолок фото: герой + до 8 гостей + одно совместное, всего до 9 лиц.
# Прежние 3 стояли осторожностью «до первого удачного e2e»; e2e прошёл, и
# прод-ревью 2026-09-11 показало обратный дефект — четырёх человек на клип
# мало. Роста риска нет: в ОДНОМ кадре лиц по-прежнему максимум два
# (MAX_CAST_PER_SCENE), девять человек показываются в РАЗНЫХ сценах.
CLIP_MAX_GUESTS = 8
# Фото мест (вид, стоянка, дорога) — для песни без героев («Что у тебя на
# душе»). Три хватает: сцен в клипе 6-10, каждое место попадёт в кадр
# несколько раз.
CLIP_MAX_PLACES = 3
# Считается из состава, а не числом: раньше здесь стояло 4, совместное фото в
# потолок не попало, и полностью заполненная форма отбивалась 400.
CLIP_MAX_PHOTOS = 1 + CLIP_MAX_GUESTS + 1 + CLIP_MAX_PLACES

# Раскадровка: 6–8 смысловых сцен по 15 секунд вместо сцены на каждую строку
# песни. Строки ложатся субтитрами поверх. Это и дешевле (6–8 сцен против
# 16–24), и сюжет связнее.
CLIP_SCENES_MIN = 6
CLIP_SCENES_MAX = 8
# Потолок числа сцен. Дальше хвост песни закрывается не покупкой сцен, а
# наездом по УЖЕ оплаченному последнему кадру (`build_tail_scene_cmd`).
#
# Было 7: семь сцен покрывают 102 с, и типичная песня Suno оставалась с
# хвостом-стоп-кадром. Прод 2026-09-11 показал цену такой экономии — песня
# 130.8 с, покрытие 102 с, 28.8 с застывшей картинки, четверть клипа.
#
# Девять сцен покрывают 15×9 − 8×0.5 = 131 с и закрывают типичный трек
# Suno (~130 с) целиком. Цена полного клипа — см. `scene_cost`, и именно
# она стоит в тарифе.
#
# Было 10 (покрытие 145.5 с). Прод-ревью 2026-09-14, клип Руслана: десятая
# сцена показалась обрезком в доли секунды — оплачена целиком, а зритель
# её не увидел. Девятая сцена при этом кончается ровно там, где кончается
# типичный трек, а остаток закрывается наездом по ней (`build_tail_scene_cmd`).
# Было 9 при сценах по 15 с (покрытие 131 с). Сцена стала 10-секундной, и
# прежние девять покрыли бы только 86 с — полминуты стоп-кадра на типичном
# треке. Четырнадцать дают 14×10 − 13×0.5 = 133.5 с: типичный трек Suno
# (~131 с) закрыт целиком, как и раньше.
#
# ⚠ Цена прогона от этого почти не меняется (тариф посекундный), но ВЫЗОВОВ
# станет 14 вместо 9. `CLIP_VIDEO_CONCURRENCY` = 4 остаётся нетронутым:
# прод 04.09.2026 — 11 запросов разом получили от Alibaba «rate limit
# exceeded», и клип умер за 40 секунд. Четырнадцать пойдут четырьмя
# пачками; прогон станет дольше по времени, и это сознательный размен.
CLIP_SCENES_HARD_MAX = 14
# Минимальный хвост, ради которого стоит достраивать сцену-наезд. Короче
# секунды человек не заметит, а лишний xfade-стык на такой обрезок делает
# концовку дёрганой.
CLIP_TAIL_MIN_SEC = 1.0
# Максимальный хвост-наезд. Шесть секунд зритель читает как выдержанную
# концовку; всё, что дольше, он видит стоп-кадром — прод 2026-09-11.
# Отсюда же считается и число сцен (`scenes_for_song`): сцен заказывается
# столько, чтобы остаток в этот потолок уложился.
CLIP_TAIL_MAX_SEC = 6.0
# Недостача сверх потолка хвоста (песня длиннее 145.5 с) закрывается
# замедлением последних сцен через setpts — кредитов это не стоит, и
# движение в кадре сохраняется. Сильнее ×1.35 замедление читается как
# подтормаживание, поэтому потолок жёсткий, а не «сколько нужно».
CLIP_SLOWDOWN_MAX = 1.35
CLIP_SLOWDOWN_SCENES = 3

# Метка провайдера для prompt_library (на развилку генерации НЕ влияет)
DEFAULT_VIDEO_PROVIDER = "kling"

# ElevenLabs TTS: модель text-to-dialogue-v3, input = dialogue-МАССИВ + language_code
# (НЕ tts-multilingual-v2, НЕ {"text","voice"} — доказано, иначе 422)
TTS_MODEL = "elevenlabs/text-to-dialogue-v3"
TTS_VOICE = "Adam"                              # конкретный voice (НЕ "default")
TTS_LANGUAGE = "ru"

# Каст голосов ElevenLabs v3 (text-to-dialogue-v3 принимает ИМЕНА своего дефолт-
# каталога, НЕ 22-символьные premade-id — те отбивались 422). Группировка пол+возраст.
# Значения ВЫВЕРЕНЫ probe'ом к KIE 2026-07-10 (createTask без 422 = валиден);
# см. scripts/probe_tts_voices.py. Детского голоса в каталоге v3 нет → child = самый
# лёгкий/молодой женский (Lily), логика каста это допускает.
VOICE_CAST: dict[str, list[str]] = {
    "female_young": ["Sarah",     # мягкий, молодой
                     "Alice",     # тёплый
                     "Lily"],     # светлый, молодой
    "female_adult": ["Laura"],    # приятный, зрелый
    "male_young":   ["Liam",      # нейтральный, молодой
                     "Charlie",   # энергичный
                     "Callum"],   # характерный
    "male_adult":   ["Adam",      # глубокий, зрелый
                     "Daniel"],   # диктор
    "female_child": ["Lily",      # самый молодой/лёгкий (детского в v3 нет)
                     "Matilda"],  # мягкий, молодой
    "male_child":   ["Lily",      # детского муж. в v3 нет → лёгкий женский
                     "Matilda"],
}
# fallback при неопределённом поле — нейтральный ИЗ каталога (River — андрогинный,
# не ломает ни мужских, ни женских персонажей)
VOICE_FALLBACK = "River"

# Единый бренд-голос AI-ассистента для закадровых реплик (voice-over). Имя из
# выверенного каталога ElevenLabs v3 (probe 2026-07-10), НЕ hex-id (иначе 422).
# Adam — глубокий, зрелый мужской, читается «системно».
ASSISTANT_VOICE_ID = "Adam"

# --- OpenRouter-провайдер (альтернатива KIE) ---
# Голоса OpenAI (gpt-audio), сгруппированы как VOICE_CAST по f"{gender}_{age}".
OPENROUTER_VOICE_CAST: dict[str, list[str]] = {
    "female_young": ["nova", "shimmer"],
    "female_adult": ["nova"],
    "male_young":   ["echo", "onyx"],
    "male_adult":   ["onyx", "echo"],
    "female_child": ["shimmer"],
    "male_child":   ["echo"],
}
OPENROUTER_VOICE_FALLBACK = "alloy"          # нейтральный при неопределённом поле
OPENROUTER_ASSISTANT_VOICE_ID = "onyx"       # бренд-голос закадра при OpenRouter

OPENROUTER_REF_MODEL = "google/gemini-3.1-flash-lite-image"
OPENROUTER_SCENE_FRAME_MODEL = "google/gemini-3.1-flash-lite-image"
OPENROUTER_VIDEO_MODELS: dict[str, str] = {
    "wan-2.6": "alibaba/wan-2.6",
    "seedance-1-5-pro": "bytedance/seedance-1-5-pro",
}
OPENROUTER_AUDIO_MODEL = "openai/gpt-audio-mini"
OPENROUTER_VIDEO_MAX_WAIT = 600              # видео долгое
OPENROUTER_VIDEO_POLL = 6
# Озвучка: прокси/OpenAI изредка отдают 400/5xx эпизодически (как KIE-502) →
# одиночный сбой = немая сцена. Повторяем, чтобы всплеск не убивал голос.
OPENROUTER_VOICE_ATTEMPTS = 3
OPENROUTER_VOICE_RETRY_DELAY = 3             # сек между попытками

# Единый голос-рассказчик для формата «закадр-нарратив» (весь монолог одним голосом).
# Laura — женский зрелый, приятный; ВЫВЕРЕН probe'ом к KIE (входит в VOICE_CAST выше).
# НЕ произвольное имя каталога ElevenLabs: KIE text-to-dialogue-v3 принимает только
# своё подмножество — «Charlotte» отбивался 422 (проба 2026-07-15). Только имена из
# VOICE_CAST/ASSISTANT_VOICE_ID безопасны. НЕ hex-id.
NARRATOR_VOICE_ID = os.environ.get("NARRATOR_VOICE_ID", "Laura")

# Suno: ОТДЕЛЬНЫЙ эндпоинт /api/v1/generate (НЕ jobs/createTask), нужен callBackUrl
# (см. media_clients.generate_music_suno). Результат в sunoData[].audioUrl.
SUNO_MODEL = "V5"   # было V4 (устарел: лимит style 200). V5 — лимит style 1000, лучший вокал.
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
VOICE_MAX_WAIT = int(os.environ.get("FACTORY_VOICE_MAX_WAIT", "180"))
VOICE_POLL = 3
MUSIC_MAX_WAIT = 180
MUSIC_POLL = 5
SONG_MAX_WAIT = int(os.environ.get("FACTORY_SONG_MAX_WAIT", "240"))  # песня с вокалом дольше инструментала
SONG_POLL = 5

# Жанр (из UI) → стилевые теги Suno custom-mode. Значения выверить probe'ом.
GENRE_STYLES: dict[str, str] = {
    "club":    "club, EDM, four-on-the-floor, energetic, russian vocals",
    "rap":     "hip-hop, rap, boom bap, rhythmic, russian vocals",
    "rnb":     "r&b, smooth, soulful, groovy, russian vocals",
    "rock":    "rock, electric guitar, driving drums, anthemic, russian vocals",
    "pop":     "pop, catchy, upbeat, polished, russian vocals",
    "chanson": "russian chanson, acoustic guitar, heartfelt, russian vocals",
}
GENRE_STYLE_FALLBACK = "pop, upbeat, russian vocals"

# Расширение жанров (свободные style-теги, англ.). Ключи = id GenreTiles на фронте.
GENRE_STYLES.update({
    "techno": "techno, four-on-the-floor, driving, hypnotic, russian vocals",
    "trance": "trance, uplifting, euphoric, arpeggio, russian vocals",
    "house":  "house, groovy, deep, danceable, russian vocals",
    "jazz":   "jazz, smooth, swing, saxophone, russian vocals",
    "lofi":   "lo-fi, chill, mellow, vinyl crackle, russian vocals",
    "phonk":  "phonk, dark, memphis, distorted 808, russian vocals",
})

# Жанры по решению Михаила 02.10.2026: перекос в клубную электронику
# уравновешен тёплыми и семейными. Клубные (techno, house, trance, club)
# остаются на экране для молодёжи.
GENRE_STYLES.update({
    "ballad":    "emotional pop ballad, piano, strings, slow, heartfelt, russian vocals",
    "estrada80": "80s soviet estrada, synth pop, retro, nostalgic, russian vocals",
    "acoustic":  "acoustic guitar, warm, intimate, campfire, russian vocals",
    "dancepop":  "dance pop, upbeat, four-on-the-floor, catchy, hand claps, russian vocals",
    "kids":      "children's song, playful, cheerful, simple melody, russian vocals",
})

# Ручки «Звучание» (Studio) → style-теги Suno. Строки выверены платной
# пробой 02.10.2026 (outputs/suno-probe-2026-10-02/, слушал Михаил):
# быстрый темп и тяжёлый бас сделали песню танцевальнее (бас 50% против
# 42%), баян и скрипки слышны. «normal» — тегов нет, звучит как раньше.
SOUND_TEMPO_TAGS = {"slow": "slow tempo, 75 bpm", "fast": "fast tempo, 124 bpm"}
SOUND_BASS_TAGS = {"soft": "light bass", "strong": "heavy bass, punchy drums"}
SOUND_ENERGY_TAGS = {"soft": "soft, intimate, sparse arrangement",
                     "strong": "energetic, powerful, full band"}
SOUND_INSTRUMENT_TAGS = {
    "guitar": "acoustic guitar", "piano": "piano", "strings": "strings",
    "accordion": "accordion", "sax": "saxophone", "brass": "brass section",
}
# «Праздник» накопительный: full включает всё от some. Аплодисменты на
# пробе еле слышны — поэтому в стиле их нет, только хлопки и подпевка.
SOUND_FESTIVE_TAGS = {
    "some": ["hand claps, gang vocals"],
    "full": ["hand claps, gang vocals", "live party atmosphere, crowd sing-along"],
}
# styleWeight 0.85 на пробе E — «заметно танцевальнее и дерзче». Шлётся
# только при полном празднике: на балладе та же дерзость была бы лишней.
FESTIVE_STYLE_WEIGHT = 0.85
# Потолок поля style у KIE для моделей V4_5+ (у V5 — 1000 символов).
STYLE_MAX_LEN = 1000


def sound_style_tags(sound: dict | None) -> list[str]:
    """Переводит настройки звучания черновика в style-теги Suno.

    Args:
        sound: `SongDraft.sound` — tempo/bass/energy/festive/instruments,
            либо None у черновиков до 02.10.2026.

    Returns:
        Теги в порядке темп → басы → подача → инструменты → праздник;
        пустой список, если всё «как обычно».
    """
    if not sound:
        return []
    tags = [t for t in (SOUND_TEMPO_TAGS.get(sound.get("tempo")),
                        SOUND_BASS_TAGS.get(sound.get("bass")),
                        SOUND_ENERGY_TAGS.get(sound.get("energy"))) if t]
    tags += [SOUND_INSTRUMENT_TAGS[i] for i in sound.get("instruments") or []
             if i in SOUND_INSTRUMENT_TAGS]
    tags += SOUND_FESTIVE_TAGS.get(sound.get("festive"), [])
    return tags


def sound_style_weight(sound: dict | None) -> float | None:
    """styleWeight для тела KIE: только при полном «Празднике».

    Args:
        sound: `SongDraft.sound` либо None.

    Returns:
        FESTIVE_STYLE_WEIGHT или None (поле тогда не шлётся).
    """
    if sound and sound.get("festive") == "full":
        return FESTIVE_STYLE_WEIGHT
    return None


def fit_style(style: str, limit: int = STYLE_MAX_LEN) -> str:
    """Обрезает style до потолка KIE по последней целой запятой.

    Args:
        style: собранная строка тегов через ", ".
        limit: потолок длины.

    Returns:
        Строка не длиннее limit, без разрезанного тега на конце.
    """
    if len(style) <= limit:
        return style
    return style[:limit + 1].rsplit(",", 1)[0].rstrip(", ")

# Настроение (id плиток MoodTiles) → style-тег для Suno. Прод-ревью
# 10.09.2026: в промпт ТЕКСТА настроение доезжало («Тон песни — весёлая»), а
# в style трека — нет, там стоял только жанр. Рэп со style «hip-hop, boom bap,
# rhythmic» звучал одинаково жёстко при любой кнопке: слова были весёлые,
# музыка — нет. Настроение обязано попадать в ОБА места.
MOOD_STYLE_TAGS = {
    "funny":    "upbeat, joyful, playful",
    "warm":     "warm, heartfelt, sincere",
    "humor":    "playful, tongue-in-cheek, lighthearted",
    "touching": "tender, emotional, moving",
    "sad":      "melancholic, wistful, slow",
}
# Слово из data.mood (его же видит промпт текста) → тот же тег. Ключ id
# надёжнее, но в старых черновиках лежит только слово, а в ветке «что на
# душе» человек пишет настроение свободным текстом.
MOOD_STYLE_BY_WORD = {
    "весёлая": MOOD_STYLE_TAGS["funny"],
    "душевная": MOOD_STYLE_TAGS["warm"],
    "юмористическая": MOOD_STYLE_TAGS["humor"],
    "трогательная": MOOD_STYLE_TAGS["touching"],
    "грустная": MOOD_STYLE_TAGS["sad"],
}


def mood_style_tag(mood: str) -> str:
    """Подбирает style-тег Suno по настроению из черновика.

    Кнопки MoodTiles кладут точное слово, но в ветке «что у тебя на душе»
    настроение — свободный текст («Веселое», «радостное, лёгкое»), и точный
    ключ там не совпадёт. Поэтому сначала точное совпадение, затем поиск
    корня в строке.

    Args:
        mood: значение `SongDraft.mood` — слово плитки либо свободный текст.

    Returns:
        Style-тег для Suno либо пустая строка, если настроение не распознано
        (тогда стиль остаётся жанровым, как до 10.09.2026).
    """
    text = (mood or "").strip().lower().replace("ё", "е")
    if not text:
        return ""
    exact = MOOD_STYLE_BY_WORD.get(text)
    if exact:
        return exact
    # Корни, а не полные слова: «весёлая», «веселое», «весело» — одно и то же.
    for root, tag in _MOOD_ROOTS:
        if root in text:
            return tag
    return ""


# Порядок важен: «грустн» проверяется раньше «душевн», иначе «грустная,
# душевная» получила бы тёплый тег вместо печального — первым выигрывает
# то настроение, что человек назвал главным.
_MOOD_ROOTS = [
    ("весел", MOOD_STYLE_TAGS["funny"]),
    ("радост", MOOD_STYLE_TAGS["funny"]),
    ("юмор", MOOD_STYLE_TAGS["humor"]),
    ("шутл", MOOD_STYLE_TAGS["humor"]),
    ("груст", MOOD_STYLE_TAGS["sad"]),
    ("печал", MOOD_STYLE_TAGS["sad"]),
    ("ностальг", MOOD_STYLE_TAGS["sad"]),
    ("трогат", MOOD_STYLE_TAGS["touching"]),
    ("нежн", MOOD_STYLE_TAGS["touching"]),
    ("душевн", MOOD_STYLE_TAGS["warm"]),
    ("тепл", MOOD_STYLE_TAGS["warm"]),
]

# Тембр (из UI) → доп-тег в style. normal → без тега.
VOCAL_TIMBRE_TAGS = {"deep": "deep bass vocals", "raspy": "raspy vocals",
                     "smooth": "smooth vocals"}
# Смешанный вокал → дуэт-тег (vocalGender-поле не шлём).
VOCAL_MIXED_TAG = "duet, male and female vocals"

# Куда складывать сгенерированные ассеты
MEDIA_DIR = Path(__file__).resolve().parents[4] / "media" / "factory"

# Хостинг старт-кадра для OpenRouter-видео (H3): "redpanda" (upload_file, как KIE)
# или "media" (наш публичный /media-mount, api_base_url/media/...). redpanda —
# дефолт; переключить на "media", если проба покажет, что Wan/Seedance не берут
# redpandaai-URL в image_url. Env-override: OPENROUTER_FRAME_HOST=media.
OPENROUTER_FRAME_HOST = os.environ.get("OPENROUTER_FRAME_HOST", "redpanda")

# Аутро-заставка: статичная PNG-эмблема (неоновая A) → 3.5с muted-сцена в конце ролика.
OUTRO_ENABLED = True
# В клипе-подарке аутро не нужно: эмблема — реклама, уместная в роликах
# контент-фабрики по нишам, но не в поздравлении, которое дарят близкому
# человеку (ревью 2026-08-13). Флаг отдельный, чтобы не трогать рекламу.
CLIP_OUTRO_ENABLED = False
# Переходы между сценами клипа, по кругу. Раньше на всех стыках стоял
# одинаковый fade — он почти незаметен, и клип выглядел нарезкой (ревью
# 2026-08-13). Набор мягкий, без «вертушек»: клип лирический, резкие
# переходы в поздравлении смотрятся чужеродно. Имена — штатные xfade
# ffmpeg. Контент-фабрику это не задевает: она вызывает build_concat_cmd
# без параметра и получает прежний fade.
CLIP_TRANSITIONS = ["fade", "fadeblack", "smoothleft", "circleopen",
                    "fade", "smoothright", "dissolve", "circleclose"]
OUTRO_EMBLEM_PATH = MEDIA_DIR.parent / "brand" / "outro_emblem.png"  # media/brand/outro_emblem.png
OUTRO_DURATION_SEC = 3.5

# ── VLM-QA артефактов (Sprint video-artifacts) ──────────────────────────
QA_ENABLED = True              # мастер-выключатель; False → узел проходит насквозь
QA_SCORE_THRESHOLD = 6         # score < порога → reject
QA_RETRY_BUDGET = 4            # глобальный лимит перегенераций на ролик
QA_MAX_ATTEMPTS_PER_SCENE = 2  # лимит попыток на одну сцену
QA_FRAMES_PER_SCENE = 3        # кадров на оценку (смещены к движению)
QA_VISION_TASK = "vision"      # task_type роутера для судьи

# ── Аудио-QA озвучки (STT-сверка до Kling Avatar) ──────────────────────
AUDIO_QA_ENABLED = True              # мастер-выключатель; False → passthrough
AUDIO_QA_THRESHOLD = 0.6             # difflib ratio < порога → брак → retry голоса
AUDIO_QA_RETRY_BUDGET = 3            # глобальный лимит перегенераций голоса на ролик
AUDIO_QA_MAX_ATTEMPTS_PER_SCENE = 2  # лимит попыток на одну сцену
WHISPER_ENABLED = False              # РФ-VPS: HF недоступен (ТСПУ) → whisper выкл, аудио-QA идёт на OpenRouter-фолбэк. True вернуть при GPU/HF-доступе.
WHISPER_MODEL = "small"              # faster-whisper: баланс качество/размер (~484МБ)
WHISPER_DEVICE = "cpu"               # VPS без GPU
WHISPER_COMPUTE = "int8"             # квантизация под CPU
WHISPER_LANGUAGE = "ru"              # язык распознавания (= TTS_LANGUAGE)
# OpenRouter-фолбэк, когда whisper-компонент недоступен (probe 2026-07-11: audio
# через chat/completions input_audio → 200, русский распознан)
AUDIO_QA_STT_FALLBACK_MODEL = "google/gemini-2.5-flash"
