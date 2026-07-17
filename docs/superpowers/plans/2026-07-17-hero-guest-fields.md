# Подполя героев + голосовые пожелания гостей — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Обогатить данные о героях (3 подполя личности вместо `bio`) и добавить голосовые пожелания гостей (роль + голос→STT), чтобы LLM генерил личный, осмысленный текст песни.

**Architecture:** Данные о герое/госте расширяются в pydantic-моделях (`backend/api/studio.py`) и TS-интерфейсах (`api/studio.ts`); JSONB в БД миграции не требует. `/stt` конвертирует webm→mp3 через ffmpeg перед распознаванием. `build_song_prompt` рендерит новые поля + пожелания гостей с инструкцией осмысления. Фронт: HeroCard (3 поля), GuestCard (роль + запись голоса через MediaRecorder → `/stt`).

**Tech Stack:** FastAPI + pydantic, SQLAlchemy JSONB, ffmpeg (subprocess), React 18 + TS + Vite + vitest + Testing Library, MediaRecorder API.

## Global Constraints

- **Ветка:** `feat/studio-hero-guest-fields`, worktree от актуальной ветки с бэкендом `/studio` (**`deploy-merge`** — уточнено: `/studio` только там, не в main). Фронт `frontend/studio/` физически живёт в дереве `feat/studio-fe-song` — но для этой задачи он должен быть в ЭТОЙ ветке (см. Task 0).
- **Стоп-точки (НЕ делать без Михаила):** merge, deploy, git push, платные API-вызовы (Suno). Коммитить ЛОКАЛЬНО можно и нужно.
- **TDD строго:** сперва красный тест → потом код. Каждая задача завершается коммитом.
- **Типизация + Google-style docstrings** для новых Python-функций (правило проекта CLAUDE.md).
- **Русский** во всём пользовательском тексте (плейсхолдеры, подсказки).
- **Не доверять расширению файла** во входе `/stt` — определять формат по `content_type`.
- **ffmpeg subprocess ВСЕГДА с `timeout=`** — иначе битый blob вешает воркер.
- **Старые JSONB-черновики** читать через `.get("key","")`, не по жёсткому доступу.

---

## Обзор файлов

| Файл | Что делает | Задачи |
|---|---|---|
| `backend/api/studio.py` | pydantic `Hero`/`Guest` + `/stt` конвертация | 1, 4 |
| `backend/agents/content/factory/song_prompts.py` | рендер полей в промпт | 2, 3 |
| `tests/test_song_agent.py` | тест промпта (правится!) | 2, 3 |
| `tests/test_studio_api.py` | тесты `/stt` | 4 |
| `frontend/studio/src/api/studio.ts` | интерфейсы + `transcribeVoice` | 5, 7 |
| `frontend/studio/src/state/SongWizardContext.tsx` | `addHero`/`addGuest` дефолты | 5 |
| `frontend/studio/src/components/HeroCard.tsx` | 3 поля героя | 6 |
| `frontend/studio/src/components/GuestCard.tsx` | роль + запись голоса | 8 |
| `frontend/studio/src/test-setup.ts` | заглушки MediaRecorder/getUserMedia | 8 |

**Порядок:** бэкенд-модель+промпт (1-4) → фронт-интерфейсы+стейт (5) → фронт-компоненты (6-8). Бэкенд первым, чтобы контракт был готов до фронта.

---

## Task 0: Подготовка worktree

**Files:** нет правок кода — только git.

- [ ] **Step 1: Прочитать доску и проверить ветку**

Run:
```bash
cat docs/agent-board.md
git worktree list
```
Убедиться, что ветка `feat/studio-hero-guest-fields` ещё не занята другим агентом.

- [ ] **Step 2: Создать worktree от deploy-merge**

Использовать skill `superpowers:using-git-worktrees`. Ветка отводится от `deploy-merge` (там бэкенд `/studio`). ВАЖНО: фронт `frontend/studio/` есть в `deploy-merge`? Проверить:
```bash
git ls-tree -r --name-only deploy-merge -- frontend/studio | head
```
Если фронта в `deploy-merge` НЕТ (он в `feat/studio-fe-song`) — ОСТАНОВИТЬСЯ и сообщить советнику: нужно решение, как свести фронт+бэкенд в одну ветку (это стоп-точка уровня merge, решает Михаил). НЕ делать `git checkout`/`git merge` самовольно.

- [ ] **Step 3: Записать строку в доску**

Добавить в `docs/agent-board.md` строку: роль Разработчик, ветка `feat/studio-hero-guest-fields`, задача «поля героев+гостей», статус «в работе».

---

## Task 1: Расширить pydantic-модели Hero и Guest

**Files:**
- Modify: `backend/api/studio.py:37-47` (классы `Hero`, `Guest`)
- Test: `tests/test_studio_api.py`

**Interfaces:**
- Produces: `Hero(name, surname, bio, traits, habits, phrase)`, `Guest(name, role, wish, audio_path, transcript)` — все новые поля `str = ""` (кроме audio_path/transcript которые уже `str|None=None`).

- [ ] **Step 1: Написать падающий тест**

Добавить в `tests/test_studio_api.py`:
```python
def test_lyrics_accepts_hero_and_guest_new_fields(client):
    from unittest.mock import AsyncMock, patch
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "ok"})):
        r = client.post("/studio/song/lyrics", json={
            "event": "ДР",
            "heroes": [{"name": "Анна", "traits": "добрая",
                        "habits": "варит плов", "phrase": "всё будет хорошо"}],
            "guests": [{"name": "Пётр", "role": "друг", "wish": "счастья тебе"}],
            "theme": "", "genre": "pop"})
    assert r.status_code == 200
    body = r.json()
    d = client.get(f"/studio/song/{body['draft_id']}").json()
    assert d["heroes"][0]["traits"] == "добрая"
    assert d["heroes"][0]["habits"] == "варит плов"
    assert d["heroes"][0]["phrase"] == "всё будет хорошо"
    assert d["guests"][0]["role"] == "друг"
    assert d["guests"][0]["wish"] == "счастья тебе"
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `.venv/bin/pytest tests/test_studio_api.py::test_lyrics_accepts_hero_and_guest_new_fields -v`
Expected: FAIL — новые поля отбрасываются pydantic, в ответе `get_draft` их нет (KeyError или None).

- [ ] **Step 3: Расширить модели**

В `backend/api/studio.py` заменить классы `Hero` и `Guest`:
```python
class Hero(BaseModel):
    name: str
    surname: str = ""
    bio: str = ""
    traits: str = ""     # характер, качества
    habits: str = ""     # привычки, любимые дела
    phrase: str = ""     # коронная фраза


class Guest(BaseModel):
    name: str
    role: str = ""       # кем приходится герою
    wish: str = ""       # пожелание герою (из голоса или руками)
    audio_path: str | None = None
    transcript: str | None = None
```

- [ ] **Step 4: Проверить, что `get_draft` отдаёт новые поля**

В `backend/api/studio.py` функция `get_draft` (строка ~159) сейчас собирает словарь вручную и НЕ включает новые поля героев/гостей — но `heroes`/`guests` она отдаёт целиком из JSONB (`"heroes": d.heroes, "guests": d.guests`), значит новые ключи попадут автоматически. Проверить, что так и есть — правки get_draft НЕ нужны, если он отдаёт `d.heroes`/`d.guests` как есть. Убедиться чтением строк 159-162.

- [ ] **Step 5: Запустить тест — зелёный**

Run: `.venv/bin/pytest tests/test_studio_api.py::test_lyrics_accepts_hero_and_guest_new_fields -v`
Expected: PASS

- [ ] **Step 6: Прогнать весь файл — ничего не сломали**

Run: `.venv/bin/pytest tests/test_studio_api.py -v`
Expected: все PASS (включая старые).

- [ ] **Step 7: Коммит**

```bash
git add backend/api/studio.py tests/test_studio_api.py
git commit -m "feat(studio): поля Hero traits/habits/phrase + Guest role/wish"
```

---

## Task 2: Промпт — подполя героя (traits/habits/phrase)

**Files:**
- Modify: `backend/agents/content/factory/song_prompts.py:21-39`
- Modify: `tests/test_song_agent.py:14` (существующий тест правим!)

**Interfaces:**
- Consumes: `payload["heroes"]` с ключами `name, surname, bio, traits, habits, phrase` (Task 1).
- Produces: `build_song_prompt(payload)` включает непустые traits/habits/phrase + legacy bio в строке героя.

- [ ] **Step 1: Обновить существующий тест под новый формат**

В `tests/test_song_agent.py` заменить `test_build_song_prompt_includes_hero_bio_and_asks_clean_text` (строки 14-28) на:
```python
def test_build_song_prompt_includes_hero_fields_and_asks_clean_text():
    payload = {
        "event": "день рождения",
        "heroes": [{"name": "Анна", "surname": "", "bio": "любит горы",
                    "traits": "добрая и упрямая", "habits": "варит плов по выходным",
                    "phrase": "всё будет хорошо"}],
        "guests": [{"name": "Пётр"}],
        "theme": "пожелать счастья",
        "genre": "pop",
    }
    prompt = build_song_prompt(payload)
    assert "Анна" in prompt
    assert "любит горы" in prompt              # legacy bio доходит
    assert "добрая и упрямая" in prompt        # traits
    assert "варит плов по выходным" in prompt  # habits
    assert "всё будет хорошо" in prompt        # phrase
    assert "день рождения" in prompt
    assert "[verse]" not in prompt and "[chorus]" not in prompt
    assert "чист" in prompt.lower() or "без" in prompt.lower()
```

- [ ] **Step 2: Запустить — падает**

Run: `.venv/bin/pytest tests/test_song_agent.py::test_build_song_prompt_includes_hero_fields_and_asks_clean_text -v`
Expected: FAIL — traits/habits/phrase в промпте нет.

- [ ] **Step 3: Обновить сборку строки героя**

В `backend/agents/content/factory/song_prompts.py` заменить формирование `hero_lines` (строки 23-27):
```python
    def _hero_line(h: dict) -> str:
        head = f"- {h.get('name','')} {h.get('surname','')}".strip()
        details = []
        if h.get("traits"):
            details.append(f"характер: {h['traits']}")
        if h.get("habits"):
            details.append(f"привычки/дела: {h['habits']}")
        if h.get("phrase"):
            details.append(f"коронная фраза: {h['phrase']}")
        if h.get("bio"):
            details.append(h["bio"])
        return head + (f" — {'; '.join(details)}" if details else "")

    hero_lines = "\n".join(_hero_line(h) for h in heroes) or "- (герои не указаны)"
```

- [ ] **Step 4: Запустить — зелёный**

Run: `.venv/bin/pytest tests/test_song_agent.py::test_build_song_prompt_includes_hero_fields_and_asks_clean_text -v`
Expected: PASS

- [ ] **Step 5: Прогнать файл**

Run: `.venv/bin/pytest tests/test_song_agent.py -v`
Expected: все PASS.

- [ ] **Step 6: Коммит**

```bash
git add backend/agents/content/factory/song_prompts.py tests/test_song_agent.py
git commit -m "feat(studio): подполя героя traits/habits/phrase в промпт песни"
```

---

## Task 3: Промпт — пожелания гостей с ролями

**Files:**
- Modify: `backend/agents/content/factory/song_prompts.py:28,35` (guest_names → строки с wish + инструкция)
- Test: `tests/test_song_agent.py`

**Interfaces:**
- Consumes: `payload["guests"]` с ключами `name, role, wish` (Task 1).
- Produces: гость с непустым `wish` рендерится строкой «желает»; добавлена инструкция осмысления.

- [ ] **Step 1: Падающий тест**

Добавить в `tests/test_song_agent.py`:
```python
def test_build_song_prompt_includes_guest_wishes():
    payload = {
        "event": "юбилей", "genre": "pop", "theme": "",
        "heroes": [{"name": "Анна"}],
        "guests": [
            {"name": "Пётр", "role": "друг", "wish": "чтоб мечты сбылись"},
            {"name": "Оля"},  # без wish — только имя
        ],
    }
    prompt = build_song_prompt(payload)
    assert "Пётр" in prompt and "друг" in prompt
    assert "чтоб мечты сбылись" in prompt
    assert "Оля" in prompt                       # гость без wish упомянут
    assert "осмысл" in prompt.lower()            # инструкция осмысления пожеланий
```

- [ ] **Step 2: Запустить — падает**

Run: `.venv/bin/pytest tests/test_song_agent.py::test_build_song_prompt_includes_guest_wishes -v`
Expected: FAIL — wish и инструкции нет.

- [ ] **Step 3: Обновить блок гостей и инструкцию**

В `song_prompts.py` заменить строку 28 (`guest_names = ...`) на сборку двух групп:
```python
    guests_with_wish = [g for g in guests if g.get("wish")]
    guests_plain = [g for g in guests if not g.get("wish")]
    wish_lines = "\n".join(
        f"- {g.get('name','')}"
        + (f" ({g['role']})" if g.get("role") else "")
        + f" желает: {g['wish']}"
        for g in guests_with_wish
    )
    plain_names = ", ".join(g.get("name", "") for g in guests_plain) or "(нет)"
```
Затем в возвращаемой f-строке (строки 29-38) заменить строку `f"Гости (можно упомянуть): {guest_names}\n\n"` на:
```python
        f"Гости с пожеланиями героям (осмысли даже корявые формулировки "
        f"и тепло вплети в песню):\n{wish_lines or '- (нет)'}\n"
        f"Гости для упоминания: {plain_names}\n\n"
```

- [ ] **Step 4: Запустить — зелёный**

Run: `.venv/bin/pytest tests/test_song_agent.py::test_build_song_prompt_includes_guest_wishes -v`
Expected: PASS

- [ ] **Step 5: Весь файл**

Run: `.venv/bin/pytest tests/test_song_agent.py -v`
Expected: все PASS.

- [ ] **Step 6: Коммит**

```bash
git add backend/agents/content/factory/song_prompts.py tests/test_song_agent.py
git commit -m "feat(studio): пожелания гостей с ролями в промпт + инструкция осмысления"
```

---

## Task 4: /stt — конвертация webm→mp3 через ffmpeg

**Files:**
- Modify: `backend/api/studio.py:207-223` (endpoint `stt`) + новая функция `_to_mp3`
- Test: `tests/test_studio_api.py:151-168` (правим существующие + добавляем)

**Interfaces:**
- Produces: `_to_mp3(src: Path) -> Path` — конвертирует любой аудио-вход в mp3; бросает при сбое ffmpeg. Endpoint `/stt` мокабелен через `_to_mp3` и `transcribe`.

- [ ] **Step 1: Обновить существующие тесты /stt под мок конвертации**

Существующие `test_post_stt_saves_file_and_returns_transcript` и `test_post_stt_graceful_none_transcript` шлют `b"fake-mp3-bytes"` — реальный ffmpeg их не переварит. Заменить (строки 151-168) на:
```python
def test_post_stt_converts_and_returns_transcript(client, tmp_path):
    from pathlib import Path
    out = tmp_path / "conv.mp3"
    out.write_bytes(b"mp3")
    with patch("backend.api.studio._to_mp3", return_value=out), \
         patch("backend.api.studio.transcribe", return_value="привет мир"):
        r = client.post("/studio/stt",
                        files={"file": ("voice.webm", b"webm-bytes", "audio/webm")})
    assert r.status_code == 200
    body = r.json()
    assert body["transcript"] == "привет мир"
    assert body["audio_path"].endswith(".mp3")


def test_post_stt_graceful_none_transcript(client, tmp_path):
    from pathlib import Path
    out = tmp_path / "conv.mp3"; out.write_bytes(b"mp3")
    with patch("backend.api.studio._to_mp3", return_value=out), \
         patch("backend.api.studio.transcribe", return_value=None):
        r = client.post("/studio/stt",
                        files={"file": ("voice.webm", b"webm-bytes", "audio/webm")})
    assert r.status_code == 200
    assert r.json()["transcript"] is None


def test_post_stt_ffmpeg_failure_returns_none(client):
    with patch("backend.api.studio._to_mp3", side_effect=RuntimeError("ffmpeg fail")):
        r = client.post("/studio/stt",
                        files={"file": ("voice.webm", b"bad", "audio/webm")})
    assert r.status_code == 200
    assert r.json()["transcript"] is None
    assert r.json()["audio_path"] == ""
```

- [ ] **Step 2: Запустить — падает**

Run: `.venv/bin/pytest tests/test_studio_api.py -k stt -v`
Expected: FAIL — `_to_mp3` не существует.

- [ ] **Step 3: Добавить `_to_mp3` и переписать endpoint**

В `backend/api/studio.py` добавить импорты вверху (если нет): `import subprocess`, `import tempfile`, `import os`. Добавить функцию перед endpoint `stt`:
```python
def _to_mp3(src: Path) -> Path:
    """Конвертирует аудио-файл в mp3 через ffmpeg.

    Args:
        src: путь к исходному аудио (webm/ogg/любой).

    Returns:
        Путь к сгенерированному mp3 (рядом с src).

    Raises:
        RuntimeError: ffmpeg вернул ошибку или превысил таймаут.
    """
    dst = src.with_suffix(".mp3")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(src), "-codec:a", "libmp3lame",
             "-q:a", "4", str(dst)],
            check=True, capture_output=True, timeout=30,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"ffmpeg конвертация не удалась: {e}") from e
    return dst
```
Переписать endpoint `stt` (строки 207-223):
```python
@router.post("/stt", response_model=SttOut)
async def stt(file: UploadFile = File(...)) -> SttOut:
    """Сохраняет голос, конвертирует в mp3, распознаёт речь.

    При сбое конвертации/STT transcript=None, audio_path="" (graceful).

    Args:
        file: загруженный аудио-файл (multipart, обычно webm от MediaRecorder).

    Returns:
        Путь к mp3 и распознанный текст (либо None).
    """
    media_dir = cfg.MEDIA_DIR / "song_voice"
    media_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(file.filename or "voice.webm").suffix or ".webm"
    src = media_dir / f"{uuid.uuid4()}{suffix}"
    src.write_bytes(await file.read())
    try:
        mp3 = _to_mp3(src)
    except RuntimeError as e:
        logger.warning("stt конвертация упала: {}", e)
        return SttOut(audio_path="", transcript=None)
    text = transcribe(str(mp3))
    return SttOut(audio_path=str(mp3), transcript=text)
```

- [ ] **Step 4: Запустить — зелёный**

Run: `.venv/bin/pytest tests/test_studio_api.py -k stt -v`
Expected: PASS

- [ ] **Step 5: Проверить ffmpeg в деве**

Run: `which ffmpeg`
Expected: путь к ffmpeg (в macOS через brew). Если нет — сообщить советнику (для локального e2e; в образе ffmpeg есть, `Dockerfile:30`).

- [ ] **Step 6: Весь файл**

Run: `.venv/bin/pytest tests/test_studio_api.py -v`
Expected: все PASS.

- [ ] **Step 7: Коммит**

```bash
git add backend/api/studio.py tests/test_studio_api.py
git commit -m "feat(studio): /stt конвертирует webm→mp3 через ffmpeg перед STT"
```

---

## Task 5: Фронт — интерфейсы Hero/Guest + дефолты стейта

**Files:**
- Modify: `frontend/studio/src/api/studio.ts:1-2` (интерфейсы)
- Modify: `frontend/studio/src/state/SongWizardContext.tsx:25,28` (`addHero`/`addGuest`)
- Test: `frontend/studio/src/state/SongWizardContext.test.tsx`

**Interfaces:**
- Produces: `Hero{name,surname?,bio?,traits?,habits?,phrase?}`, `Guest{name,role?,wish?,audio_path?,transcript?}`. `addHero()` создаёт объект с пустыми traits/habits/phrase; `addGuest()` — с пустыми role/wish.

- [ ] **Step 1: Падающий тест**

Добавить в `frontend/studio/src/state/SongWizardContext.test.tsx` (или создать, если структура иная — проверить существующий файл):
```tsx
import { renderHook, act } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "./SongWizardContext";
import { test, expect } from "vitest";

test("addHero и addGuest создают объекты с новыми полями", () => {
  const wrapper = ({ children }: { children: React.ReactNode }) => (
    <SongWizardProvider>{children}</SongWizardProvider>
  );
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.addHero());
  act(() => result.current.addGuest());
  const h = result.current.data.heroes[0];
  const g = result.current.data.guests[0];
  expect(h).toHaveProperty("traits", "");
  expect(h).toHaveProperty("habits", "");
  expect(h).toHaveProperty("phrase", "");
  expect(g).toHaveProperty("role", "");
  expect(g).toHaveProperty("wish", "");
});
```

- [ ] **Step 2: Запустить — падает**

Run (из `frontend/studio/`): `npx vitest run src/state/SongWizardContext.test.tsx`
Expected: FAIL — свойств нет.

- [ ] **Step 3: Расширить интерфейсы**

В `frontend/studio/src/api/studio.ts` заменить строки 1-2:
```ts
export interface Hero { name: string; surname?: string; bio?: string; traits?: string; habits?: string; phrase?: string; }
export interface Guest { name: string; role?: string; wish?: string; audio_path?: string | null; transcript?: string | null; }
```

- [ ] **Step 4: Обновить дефолты стейта**

В `frontend/studio/src/state/SongWizardContext.tsx`:
- строка 25 `addHero`: `heroes: [...d.heroes, { name: "", surname: "", traits: "", habits: "", phrase: "" }]`
- строка 28 `addGuest`: `guests: [...d.guests, { name: "", role: "", wish: "" }]`

- [ ] **Step 5: Запустить — зелёный**

Run: `npx vitest run src/state/SongWizardContext.test.tsx`
Expected: PASS

- [ ] **Step 6: Коммит**

```bash
git add frontend/studio/src/api/studio.ts frontend/studio/src/state/SongWizardContext.tsx frontend/studio/src/state/SongWizardContext.test.tsx
git commit -m "feat(studio-fe): интерфейсы Hero/Guest с новыми полями + дефолты стейта"
```

---

## Task 6: Фронт — HeroCard с 3 подполями

**Files:**
- Modify: `frontend/studio/src/components/HeroCard.tsx:15` (Textarea bio → 3 поля)
- Modify: `frontend/studio/src/screens/HeroesScreen.test.tsx` (доп. проверка полей)

**Interfaces:**
- Consumes: `Hero{traits?,habits?,phrase?}` (Task 5).

- [ ] **Step 1: Падающий тест**

Добавить в `frontend/studio/src/screens/HeroesScreen.test.tsx` новый тест:
```tsx
test("ввод характера/привычек/фразы героя сохраняется", () => {
  render(<SongWizardProvider><HeroesScreen /></SongWizardProvider>);
  const traits = screen.getByPlaceholderText(/Какой он|характер/i);
  fireEvent.change(traits, { target: { value: "добрый" } });
  expect((traits as HTMLInputElement).value).toBe("добрый");
  const habits = screen.getByPlaceholderText(/Привычки|любимые дела/i);
  fireEvent.change(habits, { target: { value: "бегает" } });
  expect((habits as HTMLTextAreaElement).value).toBe("бегает");
  const phrase = screen.getByPlaceholderText(/фраза/i);
  fireEvent.change(phrase, { target: { value: "вперёд" } });
  expect((phrase as HTMLInputElement).value).toBe("вперёд");
});
```

- [ ] **Step 2: Запустить — падает**

Run: `npx vitest run src/screens/HeroesScreen.test.tsx`
Expected: FAIL — плейсхолдеров нет.

- [ ] **Step 3: Заменить bio на 3 поля**

В `frontend/studio/src/components/HeroCard.tsx` заменить строку 15 (`<Textarea placeholder="Что любит..." bio ... />`) на:
```tsx
      <Input placeholder="Какой он? (характер, качества)" value={hero.traits ?? ""} onChange={(e) => onChange({ traits: e.target.value })} />
      <Textarea placeholder="Привычки, любимые дела" value={hero.habits ?? ""} onChange={(e) => onChange({ habits: e.target.value })} />
      <Input placeholder="Коронная фраза (что вечно говорит)" value={hero.phrase ?? ""} onChange={(e) => onChange({ phrase: e.target.value })} />
```
Импорт `Textarea` оставить (используется в habits). Импорт `Input` уже есть.

- [ ] **Step 4: Запустить — зелёный**

Run: `npx vitest run src/screens/HeroesScreen.test.tsx`
Expected: PASS (включая старый тест про имя).

- [ ] **Step 5: Коммит**

```bash
git add frontend/studio/src/components/HeroCard.tsx frontend/studio/src/screens/HeroesScreen.test.tsx
git commit -m "feat(studio-fe): HeroCard — 3 подполя личности вместо bio"
```

---

## Task 7: Фронт — transcribeVoice (multipart)

**Files:**
- Modify: `frontend/studio/src/api/studio.ts` (добавить функцию)
- Test: `frontend/studio/src/api/studio.test.ts`

**Interfaces:**
- Produces: `transcribeVoice(blob: Blob) => Promise<{audio_path: string; transcript: string | null}>` — POST `/studio/stt`, FormData поле `file`.

- [ ] **Step 1: Падающий тест**

Добавить в `frontend/studio/src/api/studio.test.ts`:
```ts
test("transcribeVoice шлёт FormData на /studio/stt", async () => {
  const spy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(JSON.stringify({ audio_path: "/m/v.mp3", transcript: "привет" }),
                 { status: 200 }));
  const { transcribeVoice } = await import("./studio");
  const out = await transcribeVoice(new Blob(["x"], { type: "audio/webm" }));
  expect(out.transcript).toBe("привет");
  const [url, opts] = spy.mock.calls[0];
  expect(url).toBe("/studio/stt");
  expect((opts as RequestInit).body).toBeInstanceOf(FormData);
  spy.mockRestore();
});
```

- [ ] **Step 2: Запустить — падает**

Run: `npx vitest run src/api/studio.test.ts`
Expected: FAIL — `transcribeVoice` не экспортирован.

- [ ] **Step 3: Добавить функцию**

В `frontend/studio/src/api/studio.ts` добавить (после `getDraft`):
```ts
export async function transcribeVoice(blob: Blob): Promise<{ audio_path: string; transcript: string | null }> {
  const fd = new FormData();
  fd.append("file", blob, "voice.webm");
  const r = await fetch("/studio/stt", { method: "POST", body: fd });
  if (!r.ok) throw new ApiError(r.status, `HTTP ${r.status}`);
  return r.json() as Promise<{ audio_path: string; transcript: string | null }>;
}
```

- [ ] **Step 4: Запустить — зелёный**

Run: `npx vitest run src/api/studio.test.ts`
Expected: PASS

- [ ] **Step 5: Коммит**

```bash
git add frontend/studio/src/api/studio.ts frontend/studio/src/api/studio.test.ts
git commit -m "feat(studio-fe): transcribeVoice — multipart POST /studio/stt"
```

---

## Task 8: Фронт — GuestCard с ролью и записью голоса

**Files:**
- Modify: `frontend/studio/src/components/GuestCard.tsx` (роль + запись)
- Modify: `frontend/studio/src/test-setup.ts` (заглушки MediaRecorder/getUserMedia)
- Modify: `frontend/studio/src/screens/GuestsScreen.test.tsx`

**Interfaces:**
- Consumes: `Guest{role?,wish?}` (Task 5), `transcribeVoice` (Task 7).

- [ ] **Step 1: Заглушки в test-setup**

В `frontend/studio/src/test-setup.ts` добавить после блока EventSource:
```ts
if (!(globalThis as any).MediaRecorder) {
  (globalThis as any).MediaRecorder = class {
    ondataavailable: ((e: any) => void) | null = null;
    onstop: (() => void) | null = null;
    state = "inactive";
    start() { this.state = "recording"; }
    stop() {
      this.state = "inactive";
      this.ondataavailable?.({ data: new Blob(["x"], { type: "audio/webm" }) });
      this.onstop?.();
    }
  };
}
if (!(globalThis.navigator as any).mediaDevices) {
  (globalThis.navigator as any).mediaDevices = {
    getUserMedia: () => Promise.resolve({ getTracks: () => [] }),
  };
}
```

- [ ] **Step 2: Падающий тест**

Заменить содержимое `frontend/studio/src/screens/GuestsScreen.test.tsx`:
```tsx
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { SongWizardProvider } from "@/state/SongWizardContext";
import GuestsScreen from "./GuestsScreen";
import * as studioApi from "@/api/studio";
import { test, expect, vi } from "vitest";

test("добавление гостя, ввод имени и роли", () => {
  render(<SongWizardProvider><GuestsScreen /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/добавить гостя/));
  const name = screen.getByPlaceholderText(/Имя гостя/);
  fireEvent.change(name, { target: { value: "Пётр" } });
  expect((name as HTMLInputElement).value).toBe("Пётр");
  const role = screen.getByPlaceholderText(/кем приходится/i);
  fireEvent.change(role, { target: { value: "друг" } });
  expect((role as HTMLInputElement).value).toBe("друг");
});

test("запись голоса заполняет поле пожелания транскриптом", async () => {
  vi.spyOn(studioApi, "transcribeVoice").mockResolvedValue({
    audio_path: "/m/v.mp3", transcript: "счастья тебе" });
  render(<SongWizardProvider><GuestsScreen /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/добавить гостя/));
  fireEvent.click(screen.getByText(/Записать/));
  fireEvent.click(screen.getByText(/Стоп/));
  await waitFor(() =>
    expect((screen.getByPlaceholderText(/пожелание/i) as HTMLTextAreaElement).value)
      .toBe("счастья тебе"));
});
```

- [ ] **Step 3: Запустить — падает**

Run: `npx vitest run src/screens/GuestsScreen.test.tsx`
Expected: FAIL — роли и записи в GuestCard нет.

- [ ] **Step 4: Переписать GuestCard**

Заменить `frontend/studio/src/components/GuestCard.tsx`:
```tsx
import { useRef, useState } from "react";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { transcribeVoice, type Guest } from "@/api/studio";

export function GuestCard({ guest, index, onChange, onRemove }: {
  guest: Guest; index: number; onChange: (patch: Partial<Guest>) => void; onRemove: () => void;
}) {
  const [recording, setRecording] = useState(false);
  const [busy, setBusy] = useState(false);
  const recRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);

  async function startRec() {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const rec = new MediaRecorder(stream);
      chunksRef.current = [];
      rec.ondataavailable = (e) => chunksRef.current.push(e.data);
      rec.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        setBusy(true);
        try {
          const blob = new Blob(chunksRef.current, { type: "audio/webm" });
          const out = await transcribeVoice(blob);
          onChange({ wish: out.transcript ?? "", audio_path: out.audio_path });
        } catch { /* оставим поле пустым для ручного ввода */ }
        finally { setBusy(false); }
      };
      recRef.current = rec;
      rec.start();
      setRecording(true);
    } catch { /* нет доступа к микрофону — гость впишет руками */ }
  }

  function stopRec() {
    recRef.current?.stop();
    setRecording(false);
  }

  return (
    <div className="rounded-card border border-white/10 bg-card p-4 space-y-2">
      <div className="flex gap-2">
        <Input placeholder={`Имя гостя ${index + 1}`} value={guest.name} onChange={(e) => onChange({ name: e.target.value })} />
        <Input placeholder="кем приходится" value={guest.role ?? ""} onChange={(e) => onChange({ role: e.target.value })} />
        <Button variant="ghost" size="sm" onClick={onRemove}>✕</Button>
      </div>
      <div className="flex gap-2 items-center">
        {!recording
          ? <Button variant="ghost" size="sm" onClick={startRec} disabled={busy}>🎤 Записать</Button>
          : <Button variant="ghost" size="sm" onClick={stopRec}>⏹ Стоп</Button>}
        {busy && <span className="text-muted text-sm">Распознаю…</span>}
      </div>
      <Textarea placeholder="Пожелание герою (наговорите или впишите)" value={guest.wish ?? ""} onChange={(e) => onChange({ wish: e.target.value })} />
    </div>
  );
}
```

- [ ] **Step 5: Запустить — зелёный**

Run: `npx vitest run src/screens/GuestsScreen.test.tsx`
Expected: PASS

- [ ] **Step 6: Прогнать все фронт-тесты**

Run: `npx vitest run`
Expected: все PASS (15 старых + новые).

- [ ] **Step 7: Проверить сборку**

Run: `npx tsc -b && npm run build`
Expected: без ошибок типов, build успешен.

- [ ] **Step 8: Коммит**

```bash
git add frontend/studio/src/components/GuestCard.tsx frontend/studio/src/test-setup.ts frontend/studio/src/screens/GuestsScreen.test.tsx
git commit -m "feat(studio-fe): GuestCard — роль + запись голосового пожелания через MediaRecorder"
```

---

## Task 9: Финальная сверка и отчёт советнику

**Files:** нет правок.

- [ ] **Step 1: Прогнать все бэкенд-тесты**

Run: `.venv/bin/pytest tests/test_studio_api.py tests/test_song_agent.py -v`
Expected: все PASS.

- [ ] **Step 2: Прогнать все фронт-тесты + build**

Run (из `frontend/studio/`): `npx vitest run && npx tsc -b && npm run build`
Expected: всё зелёное.

- [ ] **Step 3: Обновить доску**

В `docs/agent-board.md` обновить свою строку: статус «готово к merge», указать SHA коммитов (диапазон).

- [ ] **Step 4: Отчёт советнику**

Краткий итог: что сделано (9 задач), ветка `feat/studio-hero-guest-fields`, диапазон коммитов, все тесты зелёные, готово к стоп-точке merge. НЕ мержить, НЕ пушить — это стоп-точки для Михаила.

---

## Self-Review (проведён советником при написании)

- **Покрытие спеки:** поля героя (Task 2,6) ✅; роль+пожелание гостя (Task 1,3,8) ✅; webm→mp3 (Task 4) ✅; промпт-инструкция осмысления (Task 3) ✅; fallback ручного ввода (Task 8 — Textarea всегда редактируем) ✅; все 7 граблей спеки покрыты (test_song_agent — Task 2; /stt .mp3 — Task 4; ffmpeg subprocess+timeout — Task 4; мок _to_mp3 — Task 4; MediaRecorder/getUserMedia заглушки — Task 8; transcribeVoice FormData — Task 7; .get() для JSONB — Task 2,3) ✅.
- **Плейсхолдеры:** нет — весь код приведён.
- **Согласованность типов:** `transcribeVoice`, `_to_mp3`, `Hero`/`Guest` поля совпадают между задачами.
- **Открытый вопрос (стоп-точка Task 0):** фронт в `feat/studio-fe-song`, бэкенд `/studio` в `deploy-merge` — свести в одну ветку решает Михаил.
