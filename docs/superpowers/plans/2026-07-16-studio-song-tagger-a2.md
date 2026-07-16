# Мини-План A2: чистый текст песни + агент-теггер Suno — план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Разделить текст песни на чистый (правит пользователь) и с тегами (агент-теггер ставит структурные Suno-теги невидимо перед генерацией), чтобы фронт-wizard показывал читаемый текст без технического мусора.

**Architecture:** Промпт генерации текста перестаёт ставить теги (даёт чистый текст). Новый узел `song_tagger_node` ставит структурные теги по финальному тексту. `run_song_job` вызывает теггер перед Suno; при падении теггера — фолбэк на чистый текст.

**Tech Stack:** Python 3.11, LangGraph-узлы (router.acomplete), pytest (роутер замокан в юнитах).

## Global Constraints

- Никаких API-ключей в коде (settings/.env).
- Типизированный код + Google-style docstrings.
- Graceful: сбой теггера (LLM down) → фолбэк на чистый lyrics, job НЕ падает. `logger.warning` с job_id (обсервабилити).
- **Разграничение жанра:** теггер ставит ТОЛЬКО структурные теги (`[intro]`/`[verse]`/`[chorus]`/`[bridge]`/`[drop]`/`[outro]`) в тело текста. Тембр/стиль остаётся за `GENRE_STYLES` (параметр `style` в Suno) — теггер его НЕ дублирует.
- Контракт LLM-роутера: `router.acomplete(prompt=..., system_prompt=..., task_type="content", raise_on_exhausted=True)` (образец — `song_agent.py`).
- В юнит-тестах роутер ЗАМОКАН (AsyncMock) — детерминированно, не flaky.
- `draft.lyrics` остаётся чистым — НЕ перезаписывается тегами.

---

## File Structure

**Создаём:**
- `backend/agents/content/factory/song_tagger.py` — узел `song_tagger_node` + промпт `build_tagger_prompt`.
- Тест: `tests/test_song_tagger.py`.

**Модифицируем:**
- `backend/agents/content/factory/song_prompts.py` — `build_song_prompt` даёт чистый текст (убрать требование тегов).
- `backend/agents/content/factory/song_job.py` — импорт роутера + вызов теггера перед Suno + стадия `tagging` + фолбэк.
- `tests/test_song_agent.py` — обновить тест промпта (больше не требует тегов).
- `tests/test_song_job.py` — обновить lifecycle-тест под теггер (мок).

---

## Task 1: Промпт генерации даёт чистый текст (без тегов)

**Files:**
- Modify: `backend/agents/content/factory/song_prompts.py`
- Test: `tests/test_song_agent.py` (обновить существующий)

**Interfaces:**
- Produces: `build_song_prompt(payload: dict) -> str` (сигнатура та же) — промпт теперь требует ЧИСТЫЙ текст без структурных тегов.

- [ ] **Step 1: Обновить падающий тест промпта**

В `tests/test_song_agent.py` найди тест `test_build_song_prompt_includes_hero_bio_and_tag_instruction` (строка ~26). Замени проверку тегов на проверку чистоты:

```python
def test_build_song_prompt_includes_hero_bio_and_asks_clean_text():
    payload = {
        "event": "день рождения",
        "heroes": [{"name": "Анна", "surname": "", "bio": "любит горы и кофе"}],
        "guests": [{"name": "Пётр"}],
        "theme": "пожелать счастья",
        "genre": "pop",
    }
    prompt = build_song_prompt(payload)
    assert "Анна" in prompt
    assert "любит горы и кофе" in prompt          # био доходит
    assert "день рождения" in prompt
    # промпт НЕ требует структурных тегов (их поставит теггер отдельно)
    assert "[verse]" not in prompt and "[chorus]" not in prompt
    assert "чист" in prompt.lower() or "без" in prompt.lower()  # требование чистого текста
```

Если старый тест назывался иначе — переименуй его в этот. Также проверь тест `test_song_lyrics_node_returns_lyrics` (строка ~30): мок `fake_router.acomplete` возвращает `"[verse] Анна\n[chorus]..."` — замени возврат мока на ЧИСТЫЙ текст `"Анна, с днём рождения\nПусть сбудутся мечты"` и `assert` на `"lyrics" in out and out["lyrics"]` (без проверки `[chorus]`).

- [ ] **Step 2: Запустить — упадёт**

Run: `python -m pytest tests/test_song_agent.py -v`
Expected: FAIL (старый промпт ещё требует теги, `[verse] not in prompt` не проходит)

- [ ] **Step 3: Переписать build_song_prompt на чистый текст**

В `backend/agents/content/factory/song_prompts.py` замени docstring модуля и последний блок return:

Docstring модуля (первые строки) — убрать упоминание тегов:
```python
"""Промпт song_agent: данные события → ЧИСТЫЙ текст песни (без Suno-тегов).

build_song_prompt — чистая функция, собирает инструкцию для LLM. Требует
вернуть читаемый текст песни (куплеты/припев словами, без технических меток)
и вплести персональные детали героев из био. Структурные Suno-теги ставит
отдельный song_tagger_node перед генерацией — здесь их НЕ просим.
"""
```

Хвост функции (замени блок с «ОБЯЗАТЕЛЬНО расставь СТРУКТУРНЫЕ теги…»):
```python
        f"Гости (можно упомянуть): {guest_names}\n\n"
        "Верни ЧИСТЫЙ читаемый текст песни: куплеты и припев обычными словами, "
        "разделённые пустыми строками. БЕЗ технических меток и тегов "
        "(никаких [verse], [chorus] и подобных). Только текст песни, без пояснений."
    )
```

- [ ] **Step 3b: Поправить docstring song_lyrics_node**

Task 1 делает промпт «чистым», но docstring соседнего узла `song_lyrics_node` в `backend/agents/content/factory/song_agent.py` всё ещё говорит «текст с тегами» — после этой задачи это ложь (нарушает точность docstrings по CLAUDE.md). Замени две формулировки в docstring функции `song_lyrics_node`:
- «Генерит текст песни с тегами усиления из данных события.» → «Генерит ЧИСТЫЙ текст песни (без Suno-тегов) из данных события.»
- «{"lyrics": str} — текст песни с тегами.» → «{"lyrics": str} — чистый текст песни (теги ставит song_tagger_node).»

- [ ] **Step 4: Запустить — PASS**

Run: `python -m pytest tests/test_song_agent.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/song_prompts.py backend/agents/content/factory/song_agent.py tests/test_song_agent.py
git commit -m "feat(studio): промпт генерации песни даёт чистый текст (теги — отдельным теггером)"
```

---

## Task 2: Узел song_tagger_node (структурные теги)

**Files:**
- Create: `backend/agents/content/factory/song_tagger.py`
- Test: `tests/test_song_tagger.py`

**Interfaces:**
- Consumes: `router.acomplete` (LLM-роутер).
- Produces:
  - `build_tagger_prompt(lyrics: str, genre: str) -> str` — чистая функция, промпт теггера.
  - `async def song_tagger_node(lyrics: str, *, genre: str, router) -> dict` — возвращает `{"tagged_lyrics": str}`.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_song_tagger.py
import asyncio
from unittest.mock import AsyncMock

from backend.agents.content.factory.song_tagger import (
    build_tagger_prompt, song_tagger_node,
)


def test_tagger_prompt_includes_genre_and_lyrics_and_structural_tags():
    p = build_tagger_prompt("Анна, с днём рождения", genre="club")
    assert "club" in p                       # жанр как подсказка ГДЕ теги
    assert "Анна, с днём рождения" in p       # исходный текст в промпте
    assert "[chorus]" in p or "[verse]" in p  # инструкция про структурные теги
    # теггер НЕ дублирует стилевые дескрипторы GENRE_STYLES (только структура)
    assert "vocals" not in p.lower()


def test_song_tagger_node_returns_tagged():
    fake = AsyncMock()
    fake.acomplete = AsyncMock(return_value="[verse] Анна\n[chorus] с днём рождения")
    out = asyncio.run(song_tagger_node("Анна\nс днём рождения", genre="pop", router=fake))
    assert "tagged_lyrics" in out and "[chorus]" in out["tagged_lyrics"]
```

- [ ] **Step 2: Запустить — упадёт**

Run: `python -m pytest tests/test_song_tagger.py -v`
Expected: FAIL — `ModuleNotFoundError: song_tagger`

- [ ] **Step 3: Реализовать song_tagger.py**

```python
"""LangGraph-узел теггер: ставит структурные Suno-теги по чистому тексту.

Разграничение с GENRE_STYLES: тембр/стиль трека задаёт media_config.GENRE_STYLES
(параметр style в Suno). Теггер отвечает ТОЛЬКО за структурные теги в теле
текста ([intro]/[verse]/[chorus]/[bridge]/[drop]/[outro]) — аранжировку, не тембр.
"""
from __future__ import annotations

from loguru import logger


def build_tagger_prompt(lyrics: str, genre: str) -> str:
    """Строит промпт для расстановки структурных Suno-тегов.

    Args:
        lyrics: чистый (возможно правленый) текст песни.
        genre: жанр — подсказка, ГДЕ уместны теги (drop для club, bridge для баллады).

    Returns:
        Готовый промпт для LLM.
    """
    return (
        "Вот готовый текст песни. Расставь СТРУКТУРНЫЕ теги Suno для мощного "
        "атмосферного звучания, НЕ меняя слов: [intro], [verse], [chorus], "
        "[bridge], [drop], [outro].\n"
        f"Жанр (подсказка, где уместны акценты): {genre}\n"
        "Не добавляй стилевых описаний голоса/инструментов — только структурные "
        "теги в тексте.\n\n"
        f"Текст:\n{lyrics}\n\n"
        "Верни ТОЛЬКО текст с расставленными тегами, без пояснений."
    )


async def song_tagger_node(lyrics: str, *, genre: str, router) -> dict:
    """Ставит структурные Suno-теги по чистому тексту через LLM-роутер.

    Args:
        lyrics: чистый текст песни.
        genre: жанр (подсказка для расстановки).
        router: LLM-роутер фабрики.

    Returns:
        {"tagged_lyrics": str} — текст со структурными тегами.

    Raises:
        LLMChainExhaustedError: LLM недоступен (ловит вызывающий song_job → фолбэк).
    """
    prompt = build_tagger_prompt(lyrics, genre)
    logger.info("song_tagger: ставлю теги, жанр={}", genre)
    text = await router.acomplete(
        prompt=prompt, system_prompt="Ты — аранжировщик, расставляешь теги Suno.",
        task_type="content", raise_on_exhausted=True,
    )
    return {"tagged_lyrics": (text or "").strip()}
```

- [ ] **Step 4: Запустить — PASS**

Run: `python -m pytest tests/test_song_tagger.py -v`
Expected: PASS (оба теста)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/song_tagger.py tests/test_song_tagger.py
git commit -m "feat(studio): song_tagger_node — структурные Suno-теги по чистому тексту"
```

---

## Task 3: run_song_job вызывает теггер перед Suno (+ фолбэк)

**Files:**
- Modify: `backend/agents/content/factory/song_job.py`
- Test: `tests/test_song_job.py` (обновить lifecycle + добавить фолбэк-тест)

**Interfaces:**
- Consumes: `song_tagger_node` (Task 2), `router` (новый импорт).
- Produces: `run_song_job` теперь ставит стадию `tagging` первой, вызывает теггер, шлёт в Suno `tagged` (или чистый при фолбэке).

- [ ] **Step 1: Обновить lifecycle-тест + добавить фолбэк-тест**

В `tests/test_song_job.py`, в `test_song_job_lifecycle_done` — добавь мок теггера в блок `with`:
```python
    with patch.object(sj, "generate_song_suno", new=AsyncMock(return_value="http://x/a.mp3")), \
         patch.object(sj, "_download_track", new=AsyncMock(return_value="/media/song/a.mp3")), \
         patch.object(sj, "song_tagger_node",
                      new=AsyncMock(return_value={"tagged_lyrics": "[verse] x"})):
        asyncio.run(sj.run_song_job(jid, draft_id, session_factory=fac))
```

Добавь фолбэк-тест (теггер падает → Suno получает чистый текст, job НЕ падает):
```python
def test_song_job_tagger_fallback_uses_clean_lyrics():
    from backend.agents.content.factory import song_job as sj
    Session_ = _factory()
    def fac(): return Session_()
    s = fac()
    d = SongDraft(event="ДР", genre="pop", lyrics="чистый текст", heroes=[], guests=[])
    s.add(d); s.commit()
    draft_id = str(d.id)
    jid = sj.create_song_job(draft_id, session_factory=fac)

    captured = {}
    async def _suno(**kw):
        captured["lyrics"] = kw["lyrics"]
        return "http://x/a.mp3"
    async def _tagger_boom(*a, **k):
        raise RuntimeError("tagger LLM down")

    with patch.object(sj, "song_tagger_node", side_effect=_tagger_boom), \
         patch.object(sj, "generate_song_suno", side_effect=_suno), \
         patch.object(sj, "_download_track", new=AsyncMock(return_value="/m/a.mp3")):
        asyncio.run(sj.run_song_job(jid, draft_id, session_factory=fac))

    # фолбэк: в Suno ушёл ЧИСТЫЙ текст, job дошёл до done
    assert captured["lyrics"] == "чистый текст"
    s2 = fac()
    job = s2.get(SongJob, __import__("uuid").UUID(jid))
    assert job.status == "done"
```

- [ ] **Step 2: Запустить — упадёт**

Run: `python -m pytest tests/test_song_job.py -v`
Expected: FAIL — `patch.object(sj, "song_tagger_node", ...)` кидает AttributeError, т.к. атрибут ещё не импортирован в song_job (появится в Step 3). Это ожидаемый «красный»: тест не проходит до правки song_job.py.

> Примечание: тест Task 3 не запустится, пока Task 2 не создал модуль song_tagger (Step 3 добавит `from ...song_tagger import song_tagger_node` в song_job.py). Поэтому Task 2 строго перед Task 3 — порядок соблюдён.

- [ ] **Step 3: Правка song_job.py — импорт + вызов теггера**

Добавь импорты вверху `song_job.py` (рядом с прочими):
```python
from backend.core.llm_router import router as default_router
from backend.agents.content.factory.song_tagger import song_tagger_node
```

В `run_song_job`, замени начало try-блока (было `_set_stage(..., "suno")` первым):
```python
    try:
        _set_stage(session_factory, jid, "tagging")
        try:
            tagged = (await song_tagger_node(
                lyrics, genre=genre, router=default_router))["tagged_lyrics"]
        except Exception as e:  # noqa: BLE001 — теггер не критичен
            logger.warning("song_job {} tagger down ({}), фолбэк на чистый текст",
                           job_id, e)
            tagged = lyrics
        _set_stage(session_factory, jid, "suno")
        url = await generate_song_suno(
            lyrics=tagged, style=style, title=event,
            callback_url=cfg.SUNO_CALLBACK_URL, model=cfg.SUNO_MODEL,
            max_wait=cfg.SONG_MAX_WAIT, poll_interval=cfg.SONG_POLL)
```
(остальное тело try — `_set_stage("download")`, скачивание, запись — без изменений).

- [ ] **Step 4: Запустить — PASS**

Run: `python -m pytest tests/test_song_job.py -v`
Expected: PASS (все тесты файла, включая новый фолбэк)

- [ ] **Step 5: Полная регрессия**

Run: `python -m pytest tests/ -q 2>&1 | tail -5`
Expected: studio/song-тесты зелёные + 2 известных pre-existing reengage-падения. Никаких НОВЫХ падений.

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/factory/song_job.py tests/test_song_job.py
git commit -m "feat(studio): run_song_job зовёт теггер перед Suno (стадия tagging + фолбэк на чистый текст)"
```

---

## Self-Review (выполнено при написании)

**Spec coverage:**
- §Компонент 1 (промпт чистый) → Task 1.
- §Компонент 2 (song_tagger_node) → Task 2.
- §Компонент 3 (song_job теггер + стадия tagging + фолбэк) → Task 3.
- §Разграничение GENRE_STYLES → Task 2 (промпт теггера не дублирует style, тест `"vocals" not in p`).
- §Обработка ошибок (фолбэк) → Task 3 (тест фолбэка).
- §Тестирование (юнит с моком) → все задачи мокают роутер; смоук на живом LLM — вне плана (ручной).

**Placeholder scan:** нет TBD/TODO; весь код показан.

**Type consistency:** `song_tagger_node(lyrics, *, genre, router) -> {"tagged_lyrics"}` единообразна Task 2/3. `build_tagger_prompt(lyrics, genre) -> str` — Task 2. `default_router` импорт — Task 3.

## Открытые пункты для реализатора
1. Смоук теггера на живом LLM (глазами) — после мержа, не в юнитах.
2. Стадия `tagging` теперь в потоке SSE — фронт (План B) её маппит («Расставляем акценты»).
