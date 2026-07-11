# Аудио-QA узел: STT-сверка озвучки до Kling Avatar

**Дата:** 2026-07-11
**Ветка:** `feat/audio-qa`
**Зона:** новый аудио-QA узел + подключение в граф B2a + конфиг + тесты

## Проблема

ElevenLabs `text-to-dialogue-v3` в целом озвучивает нормально, но изредка выдаёт
брак — «каша / поёт / компьютерные звуки» вместо русской речи (реальный пример с
прода 2026-07-11: сцена taskId `68610bb6cf2a93a29e95581199a42a90`). Баг
нестабильный, точечный.

Сейчас брак уходит в **Kling Avatar** как есть → жжёт дорогие Avatar-кредиты на
озвучку-кашу. Существующая VLM-QA (`qa_scene_node`, `qa_judge`) — визуальный
судья, смотрит кадры и **только немых** сцен (`muted=True`). Аудио и
`voice_N.mp3` — вне всякого QA: `generate_voices_node` генерит голос → сразу
upload в Kling Avatar, без проверки.

## Метод (выбран Михаилом 2026-07-11)

**STT-сверка:** распознать `voice_N.mp3` обратно в текст → сравнить с исходной
репликой `sc.dialogue` (fuzzy-порог). Не распозналось / сильно не совпало → брак
→ retry голоса (перегенерить TTS). Только годный голос идёт дальше в Kling.

Логика зеркалит VLM-QA (сгенерил → судья → retry → лучший), но по аудио и **до**
видео-генерации.

## Выбор STT-канала (R&D 2026-07-11)

**Итог: гибрид — faster-whisper основной (оффлайн) + OpenRouter фолбэк.** Оба
канала подтверждены живым probe:

- **faster-whisper — основной.** Модель `small`, `device=cpu`, `compute_type=int8`:
  русский `p=1.00`, транскрипция 1.6с на короткой реплике, размер модели ~484МБ.
  Оффлайн → никакого ТСПУ-риска, никакой сетевой латентности/кредитов. ffmpeg уже
  в образе.
- **OpenRouter `google/gemini-2.5-flash` — фолбэк.** Включается ТОЛЬКО когда
  whisper-компонент недоступен (пакет не установлен / модель не загрузилась /
  OOM на VPS). Probe 2026-07-11: аудио проходит через **chat/completions**
  (`input_audio`, base64-mp3) → HTTP 200, русский распознан («Проверка связи. 1 2
  3.» на эталон «Проверка связи, один два три.»). Тот же ключ/паттерн, что
  LLMRouter; в проде — через CF-прокси (обход ТСПУ). Минус: сеть + кредиты + прокси
  волнами режется — поэтому именно фолбэк, а не основной.
- **KIE `elevenlabs/speech-to-text` — отвергнут.** Единственная STT-модель, которую
  KIE признаёт (перебраны 10 кандидатов: whisper/deepgram/groq/scribe/gpt-4o-
  transcribe — все `not supported`). Но 5 probe-задач: 3 `fail: upstream API
  service timed out`, 2 вечный `waiting` >12 мин. **0/5 успешных.** Не ТСПУ
  (KIE отвечает 200 на createTask) — неработоспособность upstream.

**Порядок фолбэка:** `transcribe()` пробует whisper; при недоступности
whisper-компонента (ImportError / модель не грузится / исключение инференса) →
OpenRouter gemini-2.5-flash; при недоступности и его → `None` → судья трактует
сцену как `ok` (graceful passthrough, не блокируем ролик).

### Вес модели в образе (принятый компромисс)

+484МБ (`small`) в образ — **принято** как цена оффлайн-надёжности и нулевого
ТСПУ-риска. Проверено против VPS (Timeweb: 2 vCPU / **4 GB RAM** / 50 GB SSD):
- Диск: +484МБ на 50ГБ — незначительно.
- RAM: whisper small int8 ~1–1.5ГБ в пике инференса. На 4ГБ, где уже backend+imap+
  2×streamlit, это **впритык**. Транскрипция короткая (1.6с) и последовательная,
  но при одновременном пике (whisper + Kling upload) возможен OOM. **Именно здесь
  срабатывает гибрид:** OOM/недоступность whisper → фолбэк на OpenRouter. Если RAM
  окажется критичной — модель понижается до `base` (~145МБ, ~0.5ГБ RAM) сменой
  `WHISPER_MODEL` в конфиге, без правки кода.

### Калибровка порога (difflib.SequenceMatcher.ratio на нормализованном тексте)

| Случай | ratio |
|---|---|
| Идеал (текст совпал) | 1.00 |
| Пунктуация отличается | 1.00 |
| Годная озвучка (цифры прописью vs «1-2-3») | 0.72 |
| Каша/пение | 0.19 |
| whisper ничего не распознал (пусто) | 0.00 |

**Порог 0.6** уверенно разделяет годное (0.72+) от брака (0.19 и ниже).
Нормализация: `lower()` + убрать пунктуацию + схлопнуть пробелы.

### Калибровка порога (difflib.SequenceMatcher.ratio на нормализованном тексте)

| Случай | ratio |
|---|---|
| Идеал (текст совпал) | 1.00 |
| Пунктуация отличается | 1.00 |
| Годная озвучка (цифры прописью vs «1-2-3») | 0.72 |
| Каша/пение | 0.19 |
| whisper ничего не распознал (пусто) | 0.00 |

**Порог 0.6** уверенно разделяет годное (0.72+) от брака (0.19 и ниже).
Нормализация: `lower()` + убрать пунктуацию + схлопнуть пробелы.

## Архитектура и место в графе

Новый узел `audio_qa_node` встаёт **сразу после `generate_voices`**, до
`ensure_ref_frames` (задолго до `generate_videos`, где голос уходит в Avatar):

```
load_storyboard → generate_voices → [audio_qa ⇄ generate_voices]
    → ensure_ref_frames → generate_scene_frames → generate_videos
    → [qa_scene ⇄ generate_videos] → generate_music → ...
```

Петля retry зеркалит VLM-QA: `audio_qa_node` помечает бракованные сцены →
conditional edge `_route_after_audio_qa` возвращает на `generate_voices`
(точечный переген только помеченных) → снова `audio_qa`. Исчерпан бюджет/попытки
→ идём дальше (берём что есть, аудит в `errors`).

Retry голоса ре-триггерит только `generate_voices`; `ensure_ref_frames` и ниже
выполнятся один раз после того, как аудио-петля сойдётся (голоса не зависят от
ref-кадров).

### Компоненты (новые файлы, по образцу qa_judge)

- **`stt_client.py`** — гибридный STT: `transcribe(audio_path) -> str | None`.
  Пробует faster-whisper (ленивая загрузка модели, один инстанс на процесс); при
  недоступности whisper-компонента (ImportError / модель не грузится / исключение
  инференса) → фолбэк на OpenRouter `google/gemini-2.5-flash` через
  chat/completions (`input_audio` base64). Оба недоступны → `None`. Graceful на
  каждом шаге.
- **`audio_qa.py`** — судья: `judge_voice(audio_path, expected_text, *, transcribe,
  threshold) -> dict`. Нормализует оба текста, `difflib.ratio` →
  `{"score": float, "verdict": "ok"|"reject", "transcript": str}`. STT-функция
  инъектируется (тесты подменяют — без реального whisper).
- **`media_nodes.py`** — `audio_qa_node` + `_route_after_audio_qa` (по образцу
  `qa_scene_node` / `_route_after_qa`).

### Правка существующего кода

- **`generate_voices_node`** — научить уважать `audio_retry_indices`: при непустом
  списке перегенерить TTS только для этих `sc.index`, остальные `voice_N.mp3`
  сохранить из предыдущего `scene_voices` (точь-в-точь как `generate_videos_node`
  с `retry_indices` / `prev_videos`).
- **`generator_graph.py`** — добавить узел `audio_qa`, ребро
  `generate_voices → audio_qa`, conditional `_route_after_audio_qa`
  (`generate_voices` | `ensure_ref_frames`). В `_build_graph` и `_build_full_graph`.
  Инициализация новых полей state в `run()` / `run_full()`.

## Данные (GeneratorState — новые поля, отдельные от видео-QA)

```python
audio_scores: list[dict]        # [{index, take, score, verdict, transcript, expected, path}]
audio_qa_budget: int            # остаток перегенераций голоса на ролик
audio_retry_indices: list[int]  # какие голоса перегенерить
audio_scene_attempts: dict[int, int]  # index → номер попытки голоса
```

Инициализация: `audio_qa_budget = cfg.AUDIO_QA_RETRY_BUDGET`, остальные пустые.

## Поток `audio_qa_node`

1. `AUDIO_QA_ENABLED=False` → passthrough (`audio_retry_indices: []`).
2. Для каждой сцены с `dialogue` и готовым `voice_N.mp3`: транскрибируем →
   нормализуем оба текста → `difflib.SequenceMatcher.ratio()`.
3. `ratio < AUDIO_QA_THRESHOLD` → `verdict=reject`. Иначе `ok`.
4. reject + бюджет > 0 и `attempt+1 < AUDIO_QA_MAX_ATTEMPTS_PER_SCENE` → в
   `audio_retry_indices`, `budget-=1`, `attempts[idx]+=1`.
5. reject + исчерпано → принимаем как есть, запись в `errors` (зеркало
   `qa[{idx}]: принят дубль...`).
6. Сбой whisper (transcribe → None/исключение) → `verdict=ok` (graceful passthrough).
7. Сцена без dialogue / `path=None` → пропускаем (не reject).

## Конфиг (media_config.py — новый блок)

```python
# ── Аудио-QA озвучки (STT-сверка до Kling Avatar) ──────────────────
AUDIO_QA_ENABLED = True            # мастер-выключатель; False → passthrough
AUDIO_QA_THRESHOLD = 0.6           # difflib ratio < порога → брак → retry голоса
AUDIO_QA_RETRY_BUDGET = 3          # глобальный лимит перегенераций голоса на ролик
AUDIO_QA_MAX_ATTEMPTS_PER_SCENE = 2  # лимит попыток на одну сцену
WHISPER_MODEL = "small"            # faster-whisper: баланс качество/размер (~484МБ)
WHISPER_DEVICE = "cpu"             # VPS без GPU
WHISPER_COMPUTE = "int8"           # квантизация под CPU
WHISPER_LANGUAGE = "ru"            # язык распознавания (= TTS_LANGUAGE)
AUDIO_QA_STT_FALLBACK_MODEL = "google/gemini-2.5-flash"  # OpenRouter-фолбэк при недоступности whisper
```

## Обработка ошибок (CLAUDE.md)

- whisper недоступен/упал (модель не загрузилась, битый mp3, исключение) →
  `transcribe` пробует OpenRouter-фолбэк; оба недоступны → `None`, `judge_voice`
  трактует как `ok` (graceful).
- OpenRouter-фолбэк (сеть) — в `try-except`; 403/timeout (ТСПУ волной) → `None`.
- `voice_N.mp3` отсутствует (сцена упала на TTS, path=None) → пропускаем.
- сцена без dialogue → пропускаем.
- `logger.warning` на каждом сбое (канон qa_judge).

## Тестирование (TDD, инъекция STT — без реального whisper)

**`audio_qa_node` / `judge_voice`:**
1. `test_mismatch_marks_scene_for_retry` — ratio < 0.6 → сцена в
   `audio_retry_indices`, budget-1.
2. `test_match_passes` — ratio ≥ 0.6 → ok, retry пуст.
3. `test_stt_unavailable_passthrough` — transcribe → None → ok, не блокирует.
4. `test_budget_exhausted_accepts_with_audit` — reject + бюджет=0 → принят,
   запись в errors.
5. `test_max_attempts_per_scene` — сцена на 2-й попытке → не ретраим повторно.
6. `test_disabled_passthrough` — `AUDIO_QA_ENABLED=False` → passthrough.
7. `test_scene_without_dialogue_skipped` / `test_missing_voice_path_skipped`.

**`stt_client` гибрид (мок обоих каналов):**
8. `test_whisper_used_when_available` — whisper вернул текст → фолбэк не зовётся.
9. `test_fallback_to_openrouter_when_whisper_unavailable` — whisper бросил
   ImportError/исключение → зовётся OpenRouter, вернулся его текст.
10. `test_both_unavailable_returns_none` — whisper и OpenRouter упали → `None`.

**Правка `generate_voices_node`:**
11. `test_voices_retry_only_marked_indices` — `audio_retry_indices=[2]` → TTS
    зовётся только для сцены 2, остальные voice сохранены.

**Граф:**
12. `test_route_after_audio_qa` — непустой retry → `generate_voices`, пустой →
    `ensure_ref_frames`.

**Live smoke** (не в pytest, как probe voice): реальный faster-whisper на годном
mp3 → ratio высокий; проверяет, что модель грузится и распознаёт русский.

## Границы (что НЕ трогаем)

- VLM-QA немых сцен (`qa_scene_node`, `qa_judge`) — не трогаем.
- `voice_casting`, голоса в `media_config` — не трогаем (починены отдельно).
- Только: новый блок конфига + новые поля state + новые файлы
  (`stt_client.py`, `audio_qa.py`) + правка `generate_voices_node` / графа + тесты.

## Порядок мержа (ВАЖНО)

**Аудио-QA мержится ПЕРВЫМ; multi-line-диалоги (ветка, меняющая формат
`dialogue`) адаптируются под него.** Обе ветки правят `generate_voices_node` и
структуру `sc.dialogue` — если сначала влить multi-line, аудио-QA придётся
переписывать под новый формат реплики. Аудио-QA работает с текущим строковым
`sc.dialogue`; multi-line-ветка, вливаясь после, учтёт `audio_retry_indices` и
собирает `expected_text` для сверки из своих строк диалога.

## Инфраструктура (для деплоя, действие Михаила)

faster-whisper требует установки в образ:
- `faster-whisper` в `backend/requirements.txt`.
- Модель `small` предзагрузить при сборке образа (иначе первый прогон качает
  ~484МБ с HF в рантайме). Кладётся в кэш образа; в рантайме грузится с диска
  за ~1-2с. Конкретика — в плане реализации (Dockerfile).
- **RAM VPS 4ГБ — впритык** (см. «Вес модели»). При OOM: либо гибрид уводит на
  OpenRouter-фолбэк автоматически, либо понизить `WHISPER_MODEL="base"` в конфиге.
- OpenRouter-фолбэк доп. инфры НЕ требует — использует существующие
  `OPENROUTER_API_KEY` / `OPENROUTER_BASE_URL` (CF-прокси) из прод-`.env`.

## Критерий успеха

- Все 12 pytest-тестов зелёные (инъекция STT, без сети).
- Live smoke: faster-whisper распознаёт русский годный mp3, ratio ≥ 0.6.
- `audio_qa` в графе между `generate_voices` и `ensure_ref_frames`, петля retry
  замыкается на `generate_voices`.
