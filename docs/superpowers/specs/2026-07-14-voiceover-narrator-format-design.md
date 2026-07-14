# Формат «закадр-нарратив» — дизайн

**Дата:** 2026-07-14
**Статус:** дизайн одобрен, ждёт написания плана
**Связано:** `2026-07-14-voiceover-subtitles-format-design.md` (предыдущий поворот на закадр+субтитры),
память `project_voiceover_narrator_format_vision`, `project_pivot_voiceover_no_lipsync_20260713`.

## Проблема

Текущий `sales_reels` генерит **диалог персонажей** (роли Мастер/Клиент/Приёмщик, у каждого
свой голос, реплики нарезаны по сценам). Без липсинка непонятно, кто с кем говорит; голоса
длинные, смыслы путаются. Индустрия faceless-Reels так не делает — уходит в закадр + b-roll.

## Решение

Переучить `sales_reels` на **закадр-нарратив**: ОДИН закадровый голос-рассказчик ведёт весь
ролик по структуре **боль → проблема → решение → выгода**. Видео = b-roll, иллюстрирующий
смысл того, что рассказчик говорит В ЭТОТ момент.

### Пять принятых решений

1. **Замена, не новый режим.** `sales_reels` переучивается на монолог-нарратив; диалоговый
   формат уходит. Один путь, меньше кода.
2. **Один голос-рассказчик.** Зарезервированная роль `narrator` → фиксированный
   `NARRATOR_VOICE_ID` (по аналогии с существующим `assistant` → `ASSISTANT_VOICE_ID`).
   Озвучка **пофрагментная**: каждая сцена = свой mp3, но ВСЕ одним голосом.
3. **Сцена = фрагмент нарратива.** Сценарист пишет монолог кусками; Режиссёр раскладывает
   каждый кусок в отдельную сцену, `visual_desc` иллюстрирует ИМЕННО этот текст. Голос сцены
   играет поверх её видео → смысловой синхрон картинка↔голос получается автоматически.
4. **Субтитры — короткие фразы 2-4 слова**, равномерно распределённые в длительности голоса
   сцены. Без STT (детерминированно, надёжно). Караоке-подсветка по словам — в бэклог.
5. **Аутро — статичная PNG-эмблема** (неоновая A, прислана Михаилом), 3.5с клип с fade-in/out,
   concat в конец. Музыка (Suno) продолжается поверх аутро до конца ролика.

## Архитектура: что меняется по компонентам

| Компонент | Сейчас | Станет |
|---|---|---|
| `mode_registry` (`sales_reels`) | формула-диалог, `has_dialogue=True` | формула-монолог боль→проблема→решение→выгода, `has_dialogue=False` |
| Сценарист (`screenwriter_prompts`) | беты с `line`/`who` (реплики ролей) | беты с `line`=фрагмент монолога, `who:[]` |
| Режиссёр (`director_prompts`) | `lines:[{role,text}]` разных ролей | ровно 1 `{role:"narrator", text}` на сцену; `visual_desc` иллюстрирует текст |
| Озвучка (`generate_voices_node`) | голос по касту `hero.voice_id` | ветка `role=="narrator"` → `NARRATOR_VOICE_ID` |
| Монтаж голоса (`_voiceover_events`, `build_voiceover_mix_cmd`) | реплики встык по сценам | **БЕЗ ИЗМЕНЕНИЙ** (1 реплика/сцена укладывается в ту же механику) |
| Субтитры (`_subtitle_scenes`, `build_ass`) | 1 блок = вся реплика на её длину | текст → фразы 2-4 слова, равномерно в окне голоса сцены |
| Аутро | нет | `build_outro_cmd`: PNG → 3.5с fade-клип → concat в конец |
| `validate_brief` | music_clip on_screen-инварианты | + narrator-инвариант для sales_reels |

**НЕ трогаем:** Kling silent (немое видео), `build_concat_cmd`, freeze-tail в
`build_voiceover_mix_cmd`, музыка-ducking, аудио-QA, ветка `music_clip`/`sung_on_screen`
(инвариант побайтно цел).

## Поток данных

```
ScriptsIn (mode=sales_reels)
  → Сценарист: Script{beats:[{purpose, action, line:<фрагмент>, who:[]}]} × 3 варианта
  → Режиссёр: VideoBrief{scenes:[{visual_desc:<под фрагмент>,
                                   lines:[{role:"narrator", text:<фрагмент>}]}]}
  → generate_voices: scene_voices:[{index, lines:[{role:"narrator", path}]}]  (все → NARRATOR_VOICE_ID)
  → media (Kling silent): scene_videos (все muted, talking=False)
  → assemble:
       concat немых сцен (build_concat_cmd)
       → voice-over встык (build_voiceover_mix_cmd)              [БЕЗ ИЗМЕНЕНИЙ]
       → АУТРО concat (build_outro_cmd)                          [НОВОЕ]
       → музыка ducking (build_music_mix_cmd, atrim до total+аутро)  [total пересчитан]
       → субтитры фразами (build_ass из фразовых событий)        [ИЗМЕНЕНО]
  → final_subbed.mp4 → content_drafts
```

**Порядок критичен:** аутро подклеивается ДО музыкального прохода (музыка `atrim` до полного
`total`, включающего аутро → тянется поверх эмблемы), но ПОСЛЕ voice-over (голос молчит на
аутро). Субтитры — последним проходом, покрывают только narrated-сцены (аутро без субтитра).

## Компоненты (детально)

### `media_config.py` — новые константы
```python
NARRATOR_ROLE  # = "narrator" (в schemas.py рядом с ASSISTANT_ROLE)
NARRATOR_VOICE_ID = os.getenv("NARRATOR_VOICE_ID", "<голос>")  # один голос-рассказчик
OUTRO_ENABLED = True
OUTRO_EMBLEM_PATH = MEDIA_DIR.parent / "brand" / "outro_emblem.png"  # PNG в репо
OUTRO_DURATION_SEC = 3.5
```

### `schemas.py`
- `NARRATOR_ROLE = "narrator"` рядом с `ASSISTANT_ROLE = "assistant"`.

### `mode_registry.py`
- `sales_reels.formula` → «Один закадровый голос-рассказчик ведёт ролик. Боль владельца
  бизнеса → почему это проблема → как AI-агент её решает → выгода. НЕ диалог, реплики НЕ
  распределяй между персонажами — весь текст произносит рассказчик».
- `has_dialogue: False`.

### `screenwriter_prompts.py`
- Промпт: `line` каждого бита — фрагмент монолога рассказчика (одна мысль), `who: []`.
- Явно: «Не пиши диалог. Каждый бит — кусок непрерывного рассказа».
- `music_clip`-ветка промпта не трогается.

### `director_prompts.py`
- Каждая сцена: `lines` — ровно один `{role:"narrator", text:<фрагмент нарратива>}`.
- `visual_desc` обязан визуализировать смысл текста фрагмента (боль → человек в стрессе с
  телефоном; решение → бот отвечает в чате).
- `cast_in_scene` — опционально немые актёры для внешности (Kling рисует), но они НЕ говорят.

### `media_nodes.py` → `generate_voices_node`
- Ветка: `if ln.role == NARRATOR_ROLE: voice = cfg.NARRATOR_VOICE_ID` (рядом с `ASSISTANT_ROLE`).

### `assembler.py` — новые чистые функции
```python
def split_into_chunks(text: str, max_words: int = 3) -> list[str]:
    """Бьёт текст на короткие фразы по ≤max_words слов (для субтитров-фраз)."""

def build_outro_cmd(emblem_png: str, dur: float, aspect_ratio: str, dest: str) -> list[str]:
    """PNG-эмблема → mp4-клип dur сек с fade-in/out + тишина. Чистая (не запускает)."""
```
- `build_ass` не меняется по сигнатуре — принимает уже развёрнутые фразовые события
  `[{start, end, text}]`. Развёртывание фраз — в `_subtitle_scenes`.

### `assembly_nodes.py`
- `_subtitle_scenes`: для каждой narrated-сцены берёт `line.text`, зовёт `split_into_chunks`,
  раскидывает фразы равномерно в окне `[voice_start, voice_end]` сцены → N фразовых событий.
  Fallback `subtitle_ru` сохранить.
- `assemble_node`: после voice-over, ДО музыки — если `OUTRO_ENABLED and OUTRO_EMBLEM_PATH.exists()`:
  сгенерить аутро-клип (`build_outro_cmd`), нормализовать под aspect, concat в конец `current`,
  пересчитать `total` (+ длина аутро). Graceful: нет файла → лог + errors, ролик без аутро.

### `validation.py` → `validate_brief`
- Новый флаг/ветка для `sales_reels` (или общий не-music_clip voice-over режим): каждая сцена
  несёт ровно 1 line с `role == NARRATOR_ROLE`. music_clip-инвариант НЕ трогать (урок C1:
  валидатор читает контракт отдельно от промпта — проверить ВСЕ читатели).

## Обработка ошибок (graceful, как в текущем коде)

- Аутро: нет PNG → лог + `errors.append`, ролик собирается без аутро (не фатал).
- Narrator voice: озвучка фрагмента упала (`path=None`) → сцена без голоса, её субтитр
  пропускается (существующий guard), не фатал.
- Пустой текст фрагмента → сцена без субтитра (`if sc.get("text")`).

## Тестирование (TDD)

- `split_into_chunks` — «раз два три четыре пять шесть»→[«раз два три»,«четыре пять шесть»];
  1 слово; пустая строка; текст с пунктуацией.
- `build_outro_cmd` — корректные ffmpeg-аргументы (fade-in/out, длительность, тишина, aspect).
- `_subtitle_scenes` (narrator) — narrated-сцена даёт N фразовых событий; тайминги равномерны,
  сумма окон = длина голоса сцены; text = куски исходной реплики.
- `generate_voices_node` — `role=="narrator"` → `NARRATOR_VOICE_ID` (не каст).
- `validate_brief` — narrator-бриф проходит; music_clip-инвариант побайтно цел (регресс-тест).
- **SMOKE на реальном ffmpeg** — реплики встык, субтитры-фразы синхронны голосу, аутро в конце
  с эмблемой, музыка тянется до конца ролика включая аутро.

## Регрессии под защитой

- `music_clip` / `sung_on_screen` / Kling Avatar — побайтно цел.
- freeze-tail (`build_voiceover_mix_cmd`), аудио-QA per-line — не трогаются.

## Артефакты

- **PNG-эмблема аутро:** прислана Михаилом (неоновая A из узлов, тёмный фон, тайтл
  «AI DIGITAL SERVICE» + «Автономные AI-агенты для вашего бизнеса»). Положить в репо как
  `media/brand/outro_emblem.png` (задача плана — сохранить файл).

## Деплой (после мержа, делает Михаил)

- Миграций нет (флаги в коде/env, storyboard-схема не меняется).
- Пересобрать backend + imap-listener (делят образ), streamlit не трогать.
- libass уже в Dockerfile (субтитры прожгутся на проде).
- Env: `NARRATOR_VOICE_ID` в `/etc/ai-sdr/.env` (если дефолт не устраивает).
```
