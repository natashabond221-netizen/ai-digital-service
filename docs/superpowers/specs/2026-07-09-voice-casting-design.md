# Каст голосов контент-фабрики — дизайн (Дефект 2 + Дефект 3)

**Дата:** 2026-07-09
**Агент:** Audio (ветка `feat/voice-casting`)
**Scope:** ТОЛЬКО голос. Видео (veo/kling), монтаж, `screenwriter.py` — НЕ трогаем.

## Проблема

Озвучка `generate_voices_node` (`media_nodes.py:75-109`) хардкодит ОДИН голос
`cfg.TTS_VOICE="EkK5I93UQWFDigLMpZcX"` (`media_config.py:24`) на весь ролик. Пол/возраст
роли не учитывается. `HeroProfile.voice_desc` есть, но нигде не влияет на выбор голоса.

Отсюда два дефекта (`project_factory_quality_defects_20260709`):
- **Дефект 2** — пол голоса ≠ персонаж (женский персонаж говорит мужским голосом).
- **Дефект 3** — один голос на весь ролик (в диалоге все персонажи одним голосом).

## Модель диалога (подтверждено кодом)

`Scene.dialogue` — ОДНА строка, реплика ОДНОГО героя (промпт Режиссёра
`director_prompts.py:26-27`: «реплика ОДНОГО героя ОДНОЙ строкой... ИМЕННО строка, НЕ
объект»). Диалог моделируется ЧЕРЕДОВАНИЕМ сцен («восьмёрка», shot-reverse-shot): сцена N
говорит админ, сцена N+1 отвечает клиент. Говорящий сцены = `sc.cast_in_scene[0]`.

Следствие: **Дефект 3 решается сам**, если голос выбирать по говорящему КАЖДОЙ сцены —
соседние сцены имеют разных говорящих → разные `voice_id` → разные голоса. Массив
нескольких `{text, voice}` в одном TTS-запросе НЕ нужен.

## Вне scope (задел на будущее)

Короткометражки/сцены с диалогом двух+ персонажей В ОДНОМ КАДРЕ (спор, перебивание).
Требует: (1) расширения `Scene.dialogue` → `lines: list[{role,text}]`, (2) мульти-липсинка
в видео — Kling Avatar анимирует ТОЛЬКО одно лицо по одной аудиодорожке, двое в кадре с
липсинком на обоих за один вызов невозможны. Это отдельный проект (схема + Режиссёр +
видео-пайплайн), пересекается с зоной видео-агента. Рычаг: диалоговый режим
`text-to-dialogue-v3` (массив реплик разных голосов за вызов) — сейчас НЕ используем,
т.к. он вернёт один склеенный аудиофайл, неразложимый по сценам/лицам для липсинка.

## Контракт KIE (выверен по докам, НЕ живьём)

Модель `elevenlabs/text-to-dialogue-v3` на `jobs/createTask`. input:
`{"dialogue": [{"text": ..., "voice": <voice_id>}], "language_code": "ru"}`. Поле `voice`
принимает ElevenLabs voice_id. `ru` в списке поддерживаемых языков. Premade-голоса
ElevenLabs мультиязычны (работают на русском через v3, лёгкий акцент — приемлемо).

**РИСК:** текущий рабочий `EkK5I93UQWFDigLMpZcX` НЕ совпадает ни с одним premade-ID —
вероятно community-голос, вручную добавленный в аккаунт за KIE-ключом. Premade-ID должны
быть доступны любому ключу без добавления, но это НЕ выверено живьём (ключа KIE локально
нет, живёт на VPS `/etc/ai-sdr/.env`). **Первый живой вызов на VPS обязан подтвердить, что
KIE-обёртка принимает premade-ID.** Если нет — фиксим ID, структура каста остаётся.

## Дизайн

### 1. Каст голосов (`media_config.py`)

Набор стабильных публичных premade voice_id ElevenLabs по `пол+возраст`:

```python
VOICE_CAST = {
    "female_young":  ["21m00Tcm4TlvDq8ikWAM",  # Rachel — спокойный
                      "EXAVITQu4vr4xnSDxMaL",  # Bella — мягкий
                      "XrExE9yKIg1WjnnlVkGX"], # Matilda — тёплый
    "female_adult":  ["pMsXgVXv3BLzUgSXRplE"], # Serena — приятный, зрелый
    "male_young":    ["ErXwobaYiN019PkySvjV",  # Antoni — универсальный
                      "TX3LPaxmHKxFdv7VOQHJ",  # Liam — нейтральный
                      "TxGEqnHWrfWFTfGW9XjX"], # Josh — глубокий
    "male_adult":    ["pNInz6obpgDQGcFmaJgB",  # Adam — глубокий, зрелый
                      "onwK4e9ZLuTAKqWW03F9"], # Daniel — диктор
    "child":         ["jBpfuIE2acCO8z3wKNLl",  # Gigi — детский
                      "zrHiDhphv9ZnVXBqCLjz"], # Mimi — детский
}
VOICE_FALLBACK = "ErXwobaYiN019PkySvjV"  # нейтральный из каста (НЕ легаси EkK5)
```

`TTS_MODEL`/`TTS_LANGUAGE` не трогаем. Легаси `TTS_VOICE` остаётся в файле (не мертвим без
запроса), но в озвучке больше не используется как fallback (см. п.3, улучшение 4).

### 2. Поля персонажа + назначение voice_id (кастинг)

**Схема** `HeroProfile` (`schemas.py`) + БД `ContentHero` (`db/models.py`) — 3 новых поля:
- `gender: str` — `"male" | "female"` (или `""`)
- `age: str` — `"young" | "adult" | "child"` (дефолт `"adult"`)
- `voice_id: str` — конкретный ID из каста (дефолт `""`)

**Alembic-миграция:** добавляет 3 колонки в `content_heroes` с server_default
(`gender=""`, `age="adult"`, `voice_id=""`) — existing rows не ломаются.

**Назначение — детерминированно, ЖАДНО по всей труппе разом** (улучшение 2): функция
`assign_voices(cast) -> None` проходит труппу по порядку, каждому персонажу выдаёт
СЛЕДУЮЩИЙ свободный голос его группы `{gender}_{age}`, помечает занятым. Гарантирует
максимум уникальности (два `male_young` получат Antoni и Liam, а не один голос дважды).
Если группа исчерпана — циклимся по группе (лучше повтор внутри пола, чем чужой пол).
Неизвестная группа → `VOICE_FALLBACK`.

**Где вызывается** — `ensure_cast_node` (`production_nodes.py:88-142`), два пути:
1. Генерация нового каста: `CAST_SYSTEM_PROMPT` (`hero_prompts.py`) расширяется — LLM
   возвращает ещё `gender` и `age` на персонажа. Парсим в `HeroProfile`, зовём
   `assign_voices(cast)`, пишем `gender/age/voice_id` в `ContentHero`. Персистится →
   консистентность через все ролики ниши.
2. Переиспользование из БД: читаем `voice_id`. Ленивый backfill — если у героев поля
   пустые (старые записи после миграции), добираем `assign_voices` и дописываем в БД.

Голос персонажа фиксируется РАЗ (в БД), не пересчитывается на каждый ролик.

*На будущее (улучшение 1, НЕ сейчас):* подбор по `voice_desc`+тону вместо позиции —
требует живого прослушивания тембров ID для сопоставления. Пока по группе+порядку.

### 3. Выбор голоса в озвучке (`generate_voices_node`)

`media_nodes.py:97-101` — вместо `cfg.TTS_VOICE`:

```python
role = sc.cast_in_scene[0] if sc.cast_in_scene else None
hero = next((h for h in brief.cast if h.role == role), None)
voice = hero.voice_id if (hero and hero.voice_id) else cfg.VOICE_FALLBACK
# create_and_wait(input={"dialogue": [{"text": sc.dialogue, "voice": voice}], ...})
```

Fallback-цепочка (улучшение 4): `hero.voice_id` → `VOICE_FALLBACK` (нейтральный из каста).
Легаси `TTS_VOICE` НЕ используем — женский персонаж с пустым полем иначе получал бы
мужской голос (тот самый Дефект 2 для старых записей). Изменение хирургическое: тело
цикла, остальное узла (graceful, download, пути) не трогаем.

## Зона изоляции

Трогаем ТОЛЬКО: `media_config.py` (каст/fallback), `schemas.py` (HeroProfile),
`db/models.py` + миграция (ContentHero), `production_nodes.py` (ensure_cast_node),
`hero_prompts.py` (промпт каста), `generate_voices_node` (media_nodes.py:75-109).
НЕ трогаем: `generate_videos_node`, veo/kling, `VIDEO_*/VEO_*`, `screenwriter.py`.

## План проверки (TDD)

1. `assign_voices(cast)` — unit: два `male_young` → РАЗНЫЕ id; исчерпание группы → цикл;
   неизвестная группа → VOICE_FALLBACK; консистентность (тот же вход → тот же выход).
2. `ensure_cast_node` — новый каст получает voice_id и пишет в БД; переиспользование
   читает из БД; ленивый backfill пустых полей.
3. `generate_voices_node` (мок-клиент) — женский персонаж → женский voice_id в запросе;
   два разных говорящих в соседних сценах → два разных voice; нет каста → VOICE_FALLBACK.
4. Миграция — прогон на чистой БД, existing rows живы.

## Критерии успеха

- Женский персонаж озвучен женским голосом (Дефект 2 закрыт).
- В диалоге соседних сцен — разные голоса (Дефект 3 закрыт).
- Голос персонажа консистентен через все сцены и ролики ниши.
- Все новые тесты зелёные; существующие тесты фабрики не сломаны.
- Живой вызов на VPS подтверждает: KIE принимает premade voice_id (пост-деплойная проверка Михаила).
