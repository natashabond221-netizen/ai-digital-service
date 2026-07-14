# Формат «закадр-нарратив» — план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Переучить `sales_reels` с диалога персонажей на закадр-нарратив — один голос-рассказчик боль→проблема→решение→выгода, субтитры короткими фразами, аутро-заставка.

**Architecture:** Сохраняем посценный конвейер. Меняем СОДЕРЖАНИЕ сцены: вместо реплик разных ролей — один фрагмент монолога роли `narrator` (служебная роль, как `assistant`), озвученный единым `NARRATOR_VOICE_ID`. Аутро — muted-сцена в `norm_paths` перед `build_concat_cmd` (не пост-проход). Субтитры — фразы 2-4 слова, окно ∝ числу слов.

**Tech Stack:** Python 3.11, LangGraph, ffmpeg (libx264/libass), pytest, ElevenLabs TTS v3, Kling silent (KIE).

## Global Constraints

- **Спека:** `docs/superpowers/specs/2026-07-14-voiceover-narrator-format-design.md` — источник истины.
- **Роль `narrator`** — служебная (по образцу `ASSISTANT_ROLE="assistant"` в `schemas.py:37`). НЕ в касте; в `line.role`, НЕ в `cast_in_scene`. Валидатор проверяет роли только по `cast_in_scene` (`validation.py:76-80`) → narrator в `line.role` не отклоняется.
- **Режим гейтится по `state["niche"]`** в production-слое (niche несёт mode: `validation.py` вызывается `is_music_clip=state["niche"]=="music_clip"`, `production_nodes.py:231`).
- **`has_dialogue` НЕ трогать** — поле читается только в `mode_registry.py` (grep-проверено), ни один потребитель не гейтит. Оставить `True`.
- **music_clip / sung_on_screen / Kling Avatar — побайтно цел.** Любая правка валидатора/озвучки/монтажа не должна менять music_clip-ветку (урок C1 прошлого поворота — проверять ВСЕ читатели контракта).
- **Голоса — ИМЕНА из каталога ElevenLabs v3, не hex** (hex → 422). `NARRATOR_VOICE_ID` — имя.
- **TDD, коммиты после каждой задачи.** Тесты: `pytest tests/... -v`.
- **Локально субтитры НЕ прожигаются** (ffmpeg на Mac без libass) — SMOKE-задача с субтитрами гоняется в docker-образе backend (libass в Dockerfile строки 16-17) или на VPS.

---

### Task 1: Роль `narrator` + константы аутро/голоса

**Files:**
- Modify: `backend/agents/content/factory/schemas.py:37` (рядом с `ASSISTANT_ROLE`)
- Modify: `backend/agents/content/factory/media_config.py:62` (рядом с `ASSISTANT_VOICE_ID`), `:87` (рядом с `MEDIA_DIR`)
- Test: `tests/test_narrator_config.py`

**Interfaces:**
- Produces: `schemas.NARRATOR_ROLE: str = "narrator"`; `media_config.NARRATOR_VOICE_ID: str`; `media_config.OUTRO_ENABLED: bool`; `media_config.OUTRO_EMBLEM_PATH: Path`; `media_config.OUTRO_DURATION_SEC: float`.

- [ ] **Step 0: Зафиксировать baseline красных ДО любой правки**

Run: `pytest tests/ -q 2>&1 | tail -20`
Записать точный список FAILED в блокнот сессии. Ожидаемые пре-существующие (память
`project_openrouter_providers_done_20260714`): `test_video_max_wait_from_env`,
`test_voice_cast_groups_and_fallback`, 2× `test_reengage_run_once`. Если список иной —
зафиксировать фактический. Task 8 Step 6 сверяет «ноль НОВЫХ падений» именно с этим baseline.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_narrator_config.py
from pathlib import Path
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.schemas import NARRATOR_ROLE


def test_narrator_role_constant():
    assert NARRATOR_ROLE == "narrator"


def test_narrator_voice_id_is_name_not_hex():
    # имя из каталога ElevenLabs v3 (hex → 422); непустое, без дефисов hex-id
    assert cfg.NARRATOR_VOICE_ID
    assert "-" not in cfg.NARRATOR_VOICE_ID


def test_outro_config_present():
    assert isinstance(cfg.OUTRO_ENABLED, bool)
    assert isinstance(cfg.OUTRO_EMBLEM_PATH, Path)
    assert cfg.OUTRO_DURATION_SEC > 0
    # эмблема лежит в media/brand/ (вне media/factory)
    assert cfg.OUTRO_EMBLEM_PATH.name == "outro_emblem.png"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_narrator_config.py -v`
Expected: FAIL — `ImportError: cannot import name 'NARRATOR_ROLE'`.

- [ ] **Step 3: Write minimal implementation**

В `schemas.py` после строки 38 (`ASSISTANT_ROLE`-докстринг):

```python
NARRATOR_ROLE = "narrator"
"""Служебная роль единого закадрового голоса-рассказчика (формат «закадр-нарратив»)."""
```

В `media_config.py` после `ASSISTANT_VOICE_ID = "Adam"` (строка 62):

```python
# Единый голос-рассказчик для формата «закадр-нарратив» (весь монолог одним голосом).
# Имя из каталога ElevenLabs v3 (probe 2026-07-10), НЕ hex-id (иначе 422).
NARRATOR_VOICE_ID = os.environ.get("NARRATOR_VOICE_ID", "Charlotte")
```

В `media_config.py` после `MEDIA_DIR = ...` (строка 87):

```python
# Аутро-заставка: статичная PNG-эмблема (неоновая A) → 3.5с muted-сцена в конце ролика.
OUTRO_ENABLED = True
OUTRO_EMBLEM_PATH = MEDIA_DIR.parent / "brand" / "outro_emblem.png"  # media/brand/outro_emblem.png
OUTRO_DURATION_SEC = 3.5
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_narrator_config.py -v`
Expected: PASS (3 теста).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/schemas.py backend/agents/content/factory/media_config.py tests/test_narrator_config.py
git commit -m "feat(narrator): роль narrator + константы NARRATOR_VOICE_ID/OUTRO_*"
```

---

### Task 2: PNG-эмблема аутро в репо

**Files:**
- Create: `media/brand/outro_emblem.png` (прислан Михаилом — неоновая A, тёмный фон, «AI DIGITAL SERVICE»)

**Interfaces:**
- Consumes: `media_config.OUTRO_EMBLEM_PATH` (Task 1) — путь, куда кладём файл.
- Produces: файл-ассет `media/brand/outro_emblem.png`.

- [ ] **Step 1: Создать директорию и положить PNG**

Файл эмблемы прислан Михаилом в сессии брейншторма. Сохранить его как `media/brand/outro_emblem.png`. Если файл недоступен в этой сессии — запросить у Михаила ещё раз ДО реализации Task 7 (SMOKE): аутро graceful (нет файла → ролик без аутро), но SMOKE-проверка эмблемы без файла не пройдёт.

```bash
mkdir -p media/brand
# положить присланный PNG как media/brand/outro_emblem.png
```

- [ ] **Step 2: Проверить, что файл — валидный PNG нужной ориентации**

Run: `python3 -c "from PIL import Image; im=Image.open('media/brand/outro_emblem.png'); print(im.format, im.size)"`
Expected: `PNG (W, H)` — вертикальный (H > W) для 9:16.

- [ ] **Step 3: Commit**

```bash
git add media/brand/outro_emblem.png
git commit -m "chore(narrator): PNG-эмблема аутро (media/brand/outro_emblem.png)"
```

---

### Task 3: `mode_registry` + промпт Сценариста → монолог-нарратив

**Files:**
- Modify: `backend/agents/content/factory/mode_registry.py:33-38` (запись `sales_reels`)
- Modify: `backend/agents/content/factory/screenwriter_prompts.py:6-27` (SYSTEM_PROMPT), `:44-57` (build)
- Test: `tests/test_screenwriter_registry.py` (дополнить), `tests/test_screenwriter_scripts.py` (дополнить)

**Interfaces:**
- Consumes: `get_mode("sales_reels").formula` (обновлённая).
- Produces: промпт Сценариста инструктирует монолог (не диалог).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_screenwriter_registry.py — дополнить
from backend.agents.content.factory.mode_registry import get_mode


def test_sales_reels_formula_is_monolog():
    formula = get_mode("sales_reels").formula
    assert "рассказчик" in formula.lower() or "монолог" in formula.lower()
    assert "боль" in formula.lower()


def test_sales_reels_has_dialogue_unchanged():
    # has_dialogue НЕ трогаем (не читается потребителями; music_clip=False реально без речи)
    assert get_mode("sales_reels").has_dialogue is True
```

```python
# tests/test_screenwriter_scripts.py — дополнить
from backend.agents.content.factory.screenwriter_prompts import SCREENWRITER_SYSTEM_PROMPT


def test_system_prompt_forbids_dialogue():
    p = SCREENWRITER_SYSTEM_PROMPT.lower()
    assert "не диалог" in p or "не пиши диалог" in p or "монолог" in p
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_screenwriter_registry.py::test_sales_reels_formula_is_monolog tests/test_screenwriter_scripts.py::test_system_prompt_forbids_dialogue -v`
Expected: FAIL — старая формула про «покажи боль → снимает → выгода» без слова «рассказчик»; SYSTEM_PROMPT без «монолог».

- [ ] **Step 3: Write minimal implementation**

В `mode_registry.py` запись `sales_reels` (строки 33-38) — заменить `formula`:

```python
    "sales_reels": ScriptMode(
        "sales_reels",
        "Формат «закадр-нарратив»: ОДИН закадровый голос-рассказчик ведёт весь ролик. "
        "Боль владельца бизнеса → почему это проблема → как AI-агент её решает → выгода. "
        "НЕ диалог: реплики НЕ распределяй между персонажами, весь текст произносит "
        "рассказчик одной непрерывной мыслью на бит.",
        "icp", "9:16", True, 20.0,
    ),
```

В `screenwriter_prompts.py` в `SCREENWRITER_SYSTEM_PROMPT` — добавить в описание бита (после строки про `line`, ~строка 18) явный запрет диалога. Заменить фрагмент `"line (реплика ОДНОЙ строкой ИЛИ null; ...)"` дополнением:

```python
    "who (массив ролей в кадре, [] если нет), line (для нарративных режимов — "
    "фрагмент МОНОЛОГА рассказчика ОДНОЙ строкой, НЕ реплика персонажа и НЕ диалог; "
    "для музыкального клипа — фрагмент лирики сцены; ИЛИ null), sung_on_screen "
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_screenwriter_registry.py tests/test_screenwriter_scripts.py -v`
Expected: PASS (включая существующие тесты — регрессий нет).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/mode_registry.py backend/agents/content/factory/screenwriter_prompts.py tests/test_screenwriter_registry.py tests/test_screenwriter_scripts.py
git commit -m "feat(narrator): sales_reels formula + промпт Сценариста → монолог-нарратив"
```

---

### Task 4: Промпт Режиссёра → 1 narrator-реплика/сцена + бюджет длины

**Files:**
- Modify: `backend/agents/content/factory/director_prompts.py:11-49` (SYSTEM_PROMPT), `:52-102` (build)
- Test: `tests/test_director_with_script.py` (дополнить)

**Interfaces:**
- Consumes: `NARRATOR_ROLE` (Task 1).
- Produces: промпт требует `lines` = ровно 1 `{role:"narrator", text}`, бюджет ~12-14 слов/сцену.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_director_with_script.py — дополнить
from backend.agents.content.factory.director_prompts import DIRECTOR_SYSTEM_PROMPT


def test_director_prompt_narrator_one_line():
    p = DIRECTOR_SYSTEM_PROMPT.lower()
    assert "narrator" in p or "рассказчик" in p
    # бюджет длины фрагмента (H1): явное ограничение слов на сцену
    assert "слов" in p and ("12" in p or "14" in p)


def test_director_prompt_few_shot_is_narrator_not_dialogue():
    # C1: few-shot пример НЕ должен быть диалоговым (role:мастер + cast_in_scene:[мастер]),
    # иначе LLM копирует его сильнее инструкции → генерит role:мастер → narrator-инвариант
    # (Task 8) бракует → цикл перегенераций, жжём кредиты. Пример обязан быть narrator.
    assert '"role": "мастер"' not in DIRECTOR_SYSTEM_PROMPT
    assert '"role": "narrator"' in DIRECTOR_SYSTEM_PROMPT
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_director_with_script.py -k "narrator_one_line or few_shot_is_narrator" -v`
Expected: FAIL — текущий промпт про role из труппы/assistant без narrator/бюджета; few-shot пример (строки 41-47) несёт `"role": "мастер"`.

- [ ] **Step 3: Write minimal implementation**

В `director_prompts.py` в `DIRECTOR_SYSTEM_PROMPT` заменить блок про `lines` (строки 27-31) на:

```python
    "- lines (массив объектов): реплики сцены. Для формата «закадр-нарратив» — "
    "РОВНО ОДНА реплика {\"role\": \"narrator\", \"text\": <фрагмент монолога RU>}: "
    "весь ролик ведёт единый голос-рассказчик ЗАКАДРОМ (не персонажи, не диалог). "
    "Реплика нарратора КОРОТКАЯ — ~12-14 слов, чтобы уложиться в длину видеосцены "
    "(~5с) и голос не уехал в следующую сцену. Немая сцена — lines: [];\n"
```

**C1 — заменить few-shot пример валидной сцены (строки 41-47) на narrator-сцену** (иначе
диалоговый пример перебивает инструкцию):

```python
    "Пример одной валидной сцены:\n"
    "{\"index\": 0, \"visual_desc\": \"владелец за прилавком не успевает отвечать на телефон\", "
    "\"motion\": \"медленный наезд камеры\", \"shot_type\": \"средний\", "
    "\"duration_sec\": 5.0, \"cast_in_scene\": [], "
    "\"lines\": [{\"role\": \"narrator\", \"text\": \"Заявки теряются, пока вы заняты делом\"}], "
    "\"subtitle_ru\": \"Заявки теряются\", "
    "\"sfx\": null, \"continuity_from_prev\": false, \"last_frame_desc\": \"телефон продолжает звонить\"}\n"
    "Верни ТОЛЬКО JSON без пояснений."
```

В `build_director_prompt` (после строки 100, в финальной инструкции) добавить:

```python
        f"Каждая сцена несёт ровно одну реплику рассказчика (role \"narrator\"), "
        f"визуал сцены иллюстрирует смысл её текста. "
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_director_with_script.py -v`
Expected: PASS (включая существующие).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/director_prompts.py tests/test_director_with_script.py
git commit -m "feat(narrator): промпт Режиссёра → 1 narrator-реплика/сцена + бюджет ~12-14 слов"
```

---

### Task 5: Озвучка narrator одним голосом

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py:102-107` (ветка выбора голоса в `generate_voices_node`)
- Test: `tests/test_b2a_media_nodes.py` (дополнить)

**Interfaces:**
- Consumes: `NARRATOR_ROLE`, `cfg.NARRATOR_VOICE_ID` (Task 1).
- Produces: реплика с `role=="narrator"` озвучивается `NARRATOR_VOICE_ID` (не из каста).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_b2a_media_nodes.py — дополнить
import asyncio
from unittest.mock import AsyncMock
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory import media_nodes as mn
from backend.agents.content.factory.schemas import HeroProfile, Line, Scene, VideoBrief


def _brief_with_narrator():
    sc = Scene(index=0, visual_desc="боль", motion="наезд", shot_type="средний",
               duration_sec=5.0, lines=[Line(role="narrator", text="Заявки теряются каждый день")],
               cast_in_scene=[])
    hero = HeroProfile(name="X", appearance="a"*30, voice_desc="d", role="мастер", voice_id="Adam")
    return VideoBrief(world="w", style_preset="cinematic", scenes=[sc], hero=hero, cast=[hero],
                      niche="sales_reels", topic="t")


def test_narrator_line_uses_narrator_voice(monkeypatch):
    captured = {}

    class FakeClient:
        async def create_and_wait(self, *, model, input, max_wait, poll_interval):
            captured["voice"] = input["dialogue"][0]["voice"]
            return "http://x/v.mp3", {}

    async def fake_dl(url, dest):
        return None
    monkeypatch.setattr(mn, "_download", fake_dl)

    state = {"brief": _brief_with_narrator(), "niche": "sales_reels",
             "errors": [], "scene_voices": [], "audio_retry_indices": []}
    asyncio.run(mn.generate_voices_node(state, client=FakeClient()))
    assert captured["voice"] == cfg.NARRATOR_VOICE_ID
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_b2a_media_nodes.py::test_narrator_line_uses_narrator_voice -v`
Expected: FAIL — narrator сейчас идёт в else-ветку (`by_role.get("narrator")` → None → `VOICE_FALLBACK`="River"), не `NARRATOR_VOICE_ID`.

- [ ] **Step 3: Write minimal implementation**

В `media_nodes.py` в `generate_voices_node` расширить ветку выбора голоса (строки 103-107). Импортировать `NARRATOR_ROLE` (рядом с `ASSISTANT_ROLE` в импортах файла), затем:

```python
            if ln.role == ASSISTANT_ROLE:
                voice = cfg.ASSISTANT_VOICE_ID
            elif ln.role == NARRATOR_ROLE:
                voice = cfg.NARRATOR_VOICE_ID
            else:
                hero = by_role.get(ln.role)
                voice = hero.voice_id if (hero and hero.voice_id) else cfg.VOICE_FALLBACK
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_b2a_media_nodes.py -v`
Expected: PASS (включая существующие — assistant/каст-ветки не тронуты).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/media_nodes.py tests/test_b2a_media_nodes.py
git commit -m "feat(narrator): generate_voices_node — role=narrator → NARRATOR_VOICE_ID"
```

---

### Task 6: `split_into_chunks` + `build_outro_cmd` (чистые функции assembler)

**Files:**
- Modify: `backend/agents/content/factory/assembler.py` (добавить 2 функции после `build_ass`, ~строка 386)
- Test: `tests/test_b2b_assembler.py` (дополнить)

**Interfaces:**
- Produces: `assembler.split_into_chunks(text: str, max_words: int = 3) -> list[str]`; `assembler.build_outro_cmd(emblem_png: str, dur: float, aspect_ratio: str, dest: str) -> list[str]`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_b2b_assembler.py — дополнить
from backend.agents.content.factory import assembler as asm


def test_split_into_chunks_basic():
    assert asm.split_into_chunks("раз два три четыре пять шесть") == ["раз два три", "четыре пять шесть"]


def test_split_into_chunks_one_word():
    assert asm.split_into_chunks("привет") == ["привет"]


def test_split_into_chunks_empty():
    assert asm.split_into_chunks("") == []
    assert asm.split_into_chunks("   ") == []


def test_split_into_chunks_multiple_spaces_no_empty_tokens():
    # двойные пробелы не дают пустых чанков
    out = asm.split_into_chunks("раз  два   три")
    assert out == ["раз два три"]


def test_split_into_chunks_preserves_all_words():
    text = "AI-агент отвечает клиентам 24/7 и не теряет заявки"
    out = asm.split_into_chunks(text, max_words=3)
    # сумма слов чанков == числу слов исходника (ничего не потеряно/не задвоено)
    assert sum(len(c.split()) for c in out) == len(text.split())
    # дефис-слова и числа не разорваны
    assert "AI-агент" in " ".join(out)
    assert "24/7" in " ".join(out)


def test_build_outro_cmd_args():
    cmd = asm.build_outro_cmd("emblem.png", 3.5, "9:16", "outro.mp4")
    joined = " ".join(cmd)
    assert "emblem.png" in joined
    assert "3.5" in joined                 # длительность
    assert "scale=720:1280" in joined      # нормализация под 9:16
    assert "outro.mp4" == cmd[-1]
    # своего fade нет — переход даёт xfade concat
    assert "fade=" not in joined
    # H1: длительность задана и в anullsrc (конечный аудиовход для -shortest)
    assert "anullsrc=r=48000:cl=stereo:d=3.5" in joined
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_b2b_assembler.py -k "split_into_chunks or build_outro_cmd" -v`
Expected: FAIL — `AttributeError: module ... has no attribute 'split_into_chunks'`.

- [ ] **Step 3: Write minimal implementation**

В `assembler.py` после `build_ass` (строка 385) добавить:

```python
def split_into_chunks(text: str, max_words: int = 3) -> list[str]:
    """Бьёт текст на короткие фразы по ≤max_words СЛОВ (для субтитров-фраз).

    Работает по СЛОВАМ (str.split), не по символам: дефис-слова («AI-агент») и
    числа («24/7», «30%») остаются одним словом; множественные пробелы не дают
    пустых токенов. Сумма слов всех чанков равна числу слов исходника.

    Args:
        text: исходный текст фрагмента.
        max_words: максимум слов в одной фразе-субтитре.

    Returns:
        Список фраз; пустой список для пустой/пробельной строки.
    """
    words = text.split()
    return [" ".join(words[i:i + max_words]) for i in range(0, len(words), max_words)]


def build_outro_cmd(emblem_png: str, dur: float, aspect_ratio: str = "9:16",
                    dest: str = "outro.mp4") -> list[str]:
    """PNG-эмблема → немой mp4-клип dur сек (loop статичного кадра), нормализованный.

    Своего fade НЕ добавляет — переход в аутро даёт xfade из build_concat_cmd
    (аутро идёт последней muted-сценой в norm_paths). Звук — сгенерированная
    тишина (клип пойдёт в общий concat как немая сцена).

    Args:
        emblem_png: путь к PNG-эмблеме.
        dur: длительность клипа (сек).
        aspect_ratio: целевая ориентация "9:16"|"16:9"|"1:1".
        dest: путь выходного mp4.

    Returns:
        Список аргументов ffmpeg (без запуска).
    """
    # H1: длительность задана И в anullsrc (d={dur}), И через -t → -shortest опирается
    # на КОНЕЧНЫЙ аудиовход, не только на -t; убирает хрупкость «1 кадр / зависание»
    # при -loop 1 (бесконечная картинка) + бесконечный anullsrc.
    return [
        "ffmpeg", "-y", "-loop", "1", "-i", emblem_png,
        "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={dur}",
        "-t", str(dur),
        "-vf", norm_target(aspect_ratio),
        "-map", "0:v", "-map", "1:a", "-shortest",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k", dest,
    ]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_b2b_assembler.py -v`
Expected: PASS (все, включая существующие).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/assembler.py tests/test_b2b_assembler.py
git commit -m "feat(narrator): assembler.split_into_chunks + build_outro_cmd"
```

---

### Task 7: `_subtitle_scenes` фразами (окно ∝ словам) + аутро-сцена в concat

**Files:**
- Modify: `backend/agents/content/factory/assembly_nodes.py:198-239` (`_subtitle_scenes`), `:82-96` (нормализация в `assemble_node`)
- Test: `tests/test_b2b_assembly_nodes.py` (дополнить)

**Interfaces:**
- Consumes: `asm.split_into_chunks`, `asm.build_outro_cmd`, `asm.build_norm_cmd`, `cfg.OUTRO_ENABLED`, `cfg.OUTRO_EMBLEM_PATH`, `cfg.OUTRO_DURATION_SEC` (Tasks 1, 6).
- Produces: `_subtitle_scenes` возвращает фразовые события (окно ∝ словам); `assemble_node` добавляет аутро как muted-сцену в `norm_paths` перед `build_concat_cmd`.

- [ ] **Step 1: Write the failing test (субтитры фразами)**

```python
# tests/test_b2b_assembly_nodes.py — дополнить
from backend.agents.content.factory import assembly_nodes as an
from backend.agents.content.factory.schemas import HeroProfile, Line, Scene, VideoBrief


def _state_one_narrator_scene(text):
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=5.0, lines=[Line(role="narrator", text=text)], cast_in_scene=[])
    hero = HeroProfile(name="X", appearance="a"*30, voice_desc="d", role="r", voice_id="Adam")
    brief = VideoBrief(world="w", style_preset="c", scenes=[sc], hero=hero, cast=[hero],
                       niche="sales_reels", topic="t")
    scene_voices = [{"index": 0, "lines": [{"role": "narrator", "on_screen": False, "path": "/v0.mp3"}]}]
    return {"brief": brief, "scene_voices": scene_voices, "niche": "sales_reels"}


def test_subtitle_scenes_splits_into_phrases():
    # 6 слов, max 3/фраза → 2 события; голос сцены 6с → окна пропорциональны словам
    state = _state_one_narrator_scene("раз два три четыре пять шесть")
    survived = [{"index": 0, "path": "/vid0.mp4"}]
    out = an._subtitle_scenes(state, survived, [0.0], [6.0], probe=lambda p: 6.0)
    assert len(out) == 2
    assert out[0]["text"] == "раз два три"
    assert out[1]["text"] == "четыре пять шесть"
    # окна пропорциональны словам (тут поровну по 3 слова → по 3с)
    assert abs((out[0]["end"] - out[0]["start"]) - 3.0) < 0.1
    # первое окно стартует с начала голоса сцены, последнее кончается на конце голоса
    assert abs(out[0]["start"] - 0.0) < 0.01
    assert abs(out[-1]["end"] - 6.0) < 0.1


def test_subtitle_scenes_window_proportional_to_words():
    # «раз» (1 слово) vs «двадцать четыре часа семь» (4 слова, max_words=4) → окна ∝ словам
    state = _state_one_narrator_scene("раз двадцать четыре часа семь")
    survived = [{"index": 0, "path": "/vid0.mp4"}]
    # max_words по умолчанию 3: «раз двадцать четыре» + «часа семь» → 3 и 2 слова
    out = an._subtitle_scenes(state, survived, [0.0], [5.0], probe=lambda p: 5.0)
    w0 = out[0]["end"] - out[0]["start"]
    w1 = out[1]["end"] - out[1]["start"]
    # 3 слова vs 2 слова → w0/w1 ≈ 3/2
    assert w0 > w1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_b2b_assembly_nodes.py -k "splits_into_phrases or window_proportional" -v`
Expected: FAIL — текущий `_subtitle_scenes` даёт ОДНО событие на реплику (весь текст), не фразы.

- [ ] **Step 3: Write minimal implementation (субтитры)**

В `assembly_nodes.py` в `_subtitle_scenes` заменить тело цикла событий (строки 217-229), где сейчас каждое `ev` → одно `out.append({...text: sc.lines[li].text})`. Развернуть в фразы с окнами ∝ словам:

```python
        if sc and li < len(sc.lines):
            full_text = sc.lines[li].text
            chunks = asm.split_into_chunks(full_text)
            total_words = sum(len(c.split()) for c in chunks)
            window = ev["end"] - ev["start"]
            cur = ev["start"]
            for ch in chunks:
                frac = len(ch.split()) / total_words if total_words else 0.0
                seg = window * frac
                out.append({"start": cur, "end": cur + seg, "text": ch})
                cur += seg
```

(Импорт `assembler as asm` в файле уже есть — строка 15.)

- [ ] **Step 4: Run subtitle test to verify it passes**

Run: `pytest tests/test_b2b_assembly_nodes.py -k "splits_into_phrases or window_proportional or subtitle" -v`
Expected: PASS (включая существующие `test_subtitle_scenes_*` — fallback `subtitle_ru` цел; для одной реплики одним словом chunks=1 → одно событие, совместимо со старыми ассертами по тексту).

> ⚠️ Существующие `test_subtitle_scenes_per_line` / `test_subtitle_scenes_text_matches_voiced_line_not_positional_index` проверяют, что событие несёт полный `line.text`. После правки короткий текст (≤3 слов) даёт 1 чанк = тот же текст → тесты проходят. Если существующий тест использует текст >3 слов и ждёт одно событие — обновить его ассерт на объединение чанков: `" ".join(e["text"] for e in out) == full_text`. Проверить при запуске.

- [ ] **Step 5: Write the failing test (аутро в concat)**

```python
# tests/test_b2b_assembly_nodes.py — дополнить
def test_assemble_appends_outro_scene(monkeypatch, tmp_path):
    from backend.agents.content.factory import media_config as cfg
    calls = []

    def fake_run(cmd):
        calls.append(cmd)

    def fake_probe(path):
        return 3.5 if "outro" in path else 5.0

    # эмблема существует
    emblem = tmp_path / "outro_emblem.png"
    emblem.write_bytes(b"\x89PNG")
    monkeypatch.setattr(cfg, "OUTRO_ENABLED", True)
    monkeypatch.setattr(cfg, "OUTRO_EMBLEM_PATH", emblem)
    monkeypatch.setattr(cfg, "MEDIA_DIR", tmp_path)

    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=5.0, lines=[Line(role="narrator", text="боль")], cast_in_scene=[])
    hero = HeroProfile(name="X", appearance="a"*30, voice_desc="d", role="r", voice_id="Adam")
    brief = VideoBrief(world="w", style_preset="c", scenes=[sc], hero=hero, cast=[hero],
                       niche="sales_reels", topic="t")
    state = {"brief": brief, "niche": "sales_reels", "errors": [],
             "scene_videos": [{"index": 0, "path": str(tmp_path/"v0.mp4"), "muted": True}],
             "scene_voices": [{"index": 0, "lines": [{"role": "narrator", "on_screen": False, "path": None}]}],
             "scene_prompts": [], "music_path": None, "subtitles_enabled": False,
             "aspect_ratio": "9:16", "mode": "sales_reels", "final_video_path": None}
    an.assemble_node(state, run=fake_run, probe=fake_probe)
    # среди вызовов ffmpeg есть build_outro_cmd (loop эмблемы)
    assert any("outro_emblem.png" in " ".join(c) for c in calls)
    # аутро прошло через нормализацию (build_norm_cmd) — есть norm-вызов с outro-источником
    joined_all = [" ".join(c) for c in calls]
    assert any("outro" in j and "scale=720:1280" in j for j in joined_all)
```

- [ ] **Step 6: Run to verify it fails**

Run: `pytest tests/test_b2b_assembly_nodes.py::test_assemble_appends_outro_scene -v`
Expected: FAIL — аутро сейчас не собирается вовсе.

- [ ] **Step 7: Write minimal implementation (аутро-сцена)**

В `assembly_nodes.py` в `assemble_node` в блоке «1) нормализация уцелевших сцен» (после цикла по `survived`, строки 83-90, ПЕРЕД `build_concat_cmd` на строке 94) добавить аутро как ещё одну muted-сцену:

```python
    # аутро: PNG-эмблема → mp4 → нормализация → последняя muted-сцена в concat.
    # НЕ пост-проход: так total (для -shortest музыки и -t voice-over) включает аутро.
    if cfg.OUTRO_ENABLED and cfg.OUTRO_EMBLEM_PATH.exists():
        outro_raw = str(workdir / "outro_raw.mp4")
        run(asm.build_outro_cmd(str(cfg.OUTRO_EMBLEM_PATH), cfg.OUTRO_DURATION_SEC, aspect, outro_raw))
        outro_norm = str(workdir / "outro_norm.mp4")
        run(asm.build_norm_cmd(outro_raw, outro_norm, muted=True, aspect_ratio=aspect))
        norm_paths.append(outro_norm)
        durations.append(probe(outro_norm))
    elif cfg.OUTRO_ENABLED:
        errors.append(f"assemble: аутро включено, но нет эмблемы {cfg.OUTRO_EMBLEM_PATH} — ролик без аутро")
```

> **Аутро НЕ в `survived`/`scene_voices`** — значит `_voiceover_events` и `_subtitle_scenes` (работают по `survived`/`scene_voices`) его не покрывают → на аутро голос молчит, субтитров нет. `scene_starts = [0.0] + offs` считается по `durations`, включающим аутро → музыка `atrim=0:total` тянется поверх эмблемы. Это и есть фикс C1+C2.

- [ ] **Step 8: Run to verify it passes**

Run: `pytest tests/test_b2b_assembly_nodes.py -v`
Expected: PASS (все — существующие assemble-тесты не задеты, т.к. по умолчанию в них `OUTRO_EMBLEM_PATH` не существует → аутро-ветка пропускается через `elif` в errors; проверить, что старые тесты не падают на новом errors-элементе — они ассертят `final_video_path`, не длину errors).

> ⚠️ Если существующий `test_assemble_builds_final` ассертит точное содержимое `errors` — обновить: аутро добавит warning при отсутствии эмблемы. Смягчить или замокать `OUTRO_ENABLED=False` в старых тестах.

- [ ] **Step 9: Commit**

```bash
git add backend/agents/content/factory/assembly_nodes.py tests/test_b2b_assembly_nodes.py
git commit -m "feat(narrator): субтитры фразами (окно ∝ словам) + аутро muted-сцена в concat"
```

---

### Task 8: narrator-инвариант в `validate_brief` + полный сьют + SMOKE

**Files:**
- Modify: `backend/agents/content/factory/validation.py:20-82` (добавить narrator-ветку)
- Test: `tests/test_narrator_validation.py` (создать)
- Test: SMOKE — `scripts/e2e_assembly_smoke.py` (дополнить или прогнать вручную в docker)

**Interfaces:**
- Consumes: `NARRATOR_ROLE` (Task 1).
- Produces: `validate_brief(..., is_narrator=True)` требует ровно 1 narrator-реплику/сцену; music_clip-инвариант цел.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_narrator_validation.py
from backend.agents.content.factory.validation import validate_brief
from backend.agents.content.factory.schemas import HeroProfile, Line, Scene, VideoBrief


def _brief(lines):
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=5.0, lines=lines, cast_in_scene=[])
    hero = HeroProfile(name="X", appearance="a"*30, voice_desc="d", role="r")
    return VideoBrief(world="w", style_preset="c", scenes=[sc], hero=hero, cast=[hero],
                      niche="sales_reels", topic="t")


def test_narrator_brief_valid_with_one_narrator_line():
    brief = _brief([Line(role="narrator", text="боль клиента")])
    assert validate_brief(brief, is_narrator=True) == []


def test_narrator_brief_rejects_two_lines():
    brief = _brief([Line(role="narrator", text="a"), Line(role="narrator", text="b")])
    errs = validate_brief(brief, is_narrator=True)
    assert any("narrator" in e.lower() or "рассказчик" in e.lower() or "одна" in e.lower() for e in errs)


def test_narrator_brief_rejects_non_narrator_role():
    brief = _brief([Line(role="мастер", text="привет")])
    errs = validate_brief(brief, is_narrator=True)
    assert errs  # роль не narrator → ошибка


def test_music_clip_invariant_unchanged():
    # регресс: music_clip-ветка не задета narrator-логикой. Бриф, который при
    # is_narrator=True упал бы (роль не narrator), при is_music_clip=True НЕ должен
    # падать ПО NARRATOR-ПРИЧИНЕ (инварианты не пересеклись).
    brief = _brief([Line(role="assistant", text="a", on_screen=False)])
    errs = validate_brief(brief, is_music_clip=True)
    assert not any("narrator" in e.lower() or "нарратив" in e.lower() for e in errs)
    # тот же бриф под is_narrator=True — падает по narrator-причине (контроль)
    errs_n = validate_brief(brief, is_narrator=True)
    assert any("narrator" in e.lower() or "нарратив" in e.lower() for e in errs_n)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_narrator_validation.py -v`
Expected: FAIL — `validate_brief` не принимает `is_narrator`.

- [ ] **Step 3: Write minimal implementation**

В `validation.py` в сигнатуре `validate_brief` (строка 20-22) добавить параметр:

```python
def validate_brief(
    brief: VideoBrief, known_roles: set[str] | None = None,
    is_music_clip: bool = False, is_narrator: bool = False,
) -> list[str]:
```

Импортировать `NARRATOR_ROLE` (строка 9, рядом с `ASSISTANT_ROLE`). **M1 — точка вставки:**
внутри ПЕРВОГО цикла `for pos, sc in enumerate(scenes)` (строки 43-67), сразу ПОСЛЕ
закрытия блока `if is_music_clip:` (после строки 67), с ТЕМ ЖЕ отступом, что `if is_music_clip`.
НЕ на «строке 68» буквально — это пустая строка уже ВНЕ цикла (за ней `total = sum(...)` на 69),
вставка там даст `NameError` (`sc`/`pos` вне скоупа). Добавить:

```python
        if is_narrator:
            narrator_lines = [ln for ln in sc.lines if ln.role == NARRATOR_ROLE]
            if len(narrator_lines) != 1:
                errors.append(
                    f"сцена {pos}: формат нарратив требует ровно 1 реплику narrator, "
                    f"получено {len(narrator_lines)}")
            non_narrator = [ln for ln in sc.lines if ln.role != NARRATOR_ROLE]
            if non_narrator:
                errors.append(
                    f"сцена {pos}: в нарративе допустима только роль '{NARRATOR_ROLE}', "
                    f"найдены другие: {[ln.role for ln in non_narrator]}")
```

- [ ] **Step 4: Прокинуть `is_narrator` из production_nodes**

В `production_nodes.py:230-231` расширить вызов:

```python
        errors = validate_brief(
            brief, known_roles=known_roles,
            is_music_clip=state["niche"] == "music_clip",
            is_narrator=state["niche"] == "sales_reels",
        )
```

- [ ] **Step 5: Run test to verify it passes**

Run: `pytest tests/test_narrator_validation.py -v`
Expected: PASS (4 теста).

- [ ] **Step 6: Baseline красных ДО старта + полный сьют**

**Baseline фиксируется в Task 1 Step 0** (см. ниже) — точный список пре-существующих красных
записан ДО первой правки. Здесь сравниваем с ним.

Run: `pytest tests/ -q`
Expected: ноль НОВЫХ падений против baseline. Особое внимание: `test_b2b_*`, `test_screenwriter_*`,
`test_director_*`, music_clip-тесты.

- [ ] **Step 7: SMOKE как КОД — `scripts/e2e_narrator_smoke.py` (C2)**

Юнит-тесты гоняют `fake_run` (ffmpeg НЕ запускается) → грабли монтажа (-shortest режет аутро,
xfade рвётся на muted-эмблеме, музыкальный atrim не дотягивается, freeze-tail даёт часовой ролик)
юнитами НЕ ловятся. Существующий `e2e_assembly_smoke.py` — только `build_norm_cmd`/`build_concat_cmd`
на 2 клипах, НЕ вызывает `assemble_node`. Нужен отдельный smoke, который гоняет РЕАЛЬНЫЙ
`assemble_node` на настоящем ffmpeg и проверяет финал ffprobe-АССЕРТАМИ (не «глазами»).

Создать `scripts/e2e_narrator_smoke.py`:

```python
"""E2E-smoke формата «закадр-нарратив»: реальный assemble_node на ffmpeg + ffprobe-ассерты.

Ловит грабли монтажа, невидимые юнитам (fake_run): аутро срезано -shortest, xfade на
muted-эмблеме, обрыв музыки на аутро, часовой ролик от freeze-tail. Требует ffmpeg
(+libass для субтитров — на Mac субтитры не прожгутся, гнать в docker backend/на VPS).
Запуск: .venv/bin/python scripts/e2e_narrator_smoke.py
"""
import subprocess
import tempfile
from pathlib import Path

from backend.agents.content.factory import assembly_nodes as an
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.schemas import HeroProfile, Line, Scene, VideoBrief

N_SCENES = 3
CLIP_DUR = 5.0
VOICE_DUR = 3.0


def _make_silent_clip(path: str, color: str) -> None:
    """Немой видеоклип (цвет) нужной длительности."""
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c={color}:s=640x360:d={CLIP_DUR}",
         "-c:v", "libx264", "-t", str(CLIP_DUR), path],
        check=True, capture_output=True)


def _make_voice(path: str, freq: int) -> None:
    """mp3-«голос» с реальной ненулевой длительностью (ffprobe даст VOICE_DUR)."""
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={VOICE_DUR}",
         "-c:a", "libmp3lame", path],
        check=True, capture_output=True)


def _make_music(path: str) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=30",
         "-c:a", "libmp3lame", path],
        check=True, capture_output=True)


def _probe_dur(path: str) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        check=True, capture_output=True, text=True)
    return float(out.stdout.strip())


def _probe_audio_dur(path: str) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
        check=True, capture_output=True, text=True)
    return float(out.stdout.strip())


def main() -> None:
    d = Path(tempfile.mkdtemp())
    # media_config.MEDIA_DIR → tmp (assemble_node пишет туда workdir)
    cfg.MEDIA_DIR = d
    # фейковая эмблема (реальный PNG через ffmpeg — нужен настоящий кадр для -loop)
    emblem = d / "outro_emblem.png"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=navy:s=720x1280:d=0.1",
                    "-frames:v", "1", str(emblem)], check=True, capture_output=True)
    cfg.OUTRO_ENABLED = True
    cfg.OUTRO_EMBLEM_PATH = emblem
    cfg.OUTRO_DURATION_SEC = 3.5

    scenes, scene_videos, scene_voices = [], [], []
    for i in range(N_SCENES):
        vid = str(d / f"vid{i}.mp4")
        _make_silent_clip(vid, ["red", "green", "blue"][i])
        voice = str(d / f"voice_{i}_0.mp3")
        _make_voice(voice, 300 + i * 100)
        scenes.append(Scene(index=i, visual_desc=f"сцена {i}", motion="наезд",
                            shot_type="средний", duration_sec=CLIP_DUR,
                            lines=[Line(role="narrator", text=f"фрагмент рассказа номер {i} про боль бизнеса")],
                            cast_in_scene=[]))
        scene_videos.append({"index": i, "path": vid, "muted": True})
        scene_voices.append({"index": i, "lines": [{"role": "narrator", "on_screen": False, "path": voice}]})

    hero = HeroProfile(name="X", appearance="a" * 30, voice_desc="d", role="r", voice_id="Adam")
    brief = VideoBrief(world="w", style_preset="cinematic", scenes=scenes, hero=hero,
                       cast=[hero], niche="sales_reels", topic="t")
    music = str(d / "music.mp3")
    _make_music(music)

    state = {"brief": brief, "niche": "sales_reels", "errors": [],
             "scene_videos": scene_videos, "scene_voices": scene_voices,
             "scene_prompts": [], "music_path": music, "subtitles_enabled": True,
             "aspect_ratio": "9:16", "mode": "sales_reels", "final_video_path": None}

    result = an.assemble_node(state)
    final = result["final_video_path"]
    assert Path(final).exists() and Path(final).stat().st_size > 0, "финал не собран"

    total = _probe_dur(final)
    audio = _probe_audio_dur(final)
    # аутро реально в конце: total ≈ Σклипов(с PAD) + аутро − xfade-нахлёсты, но точно
    # БОЛЬШЕ суммы одних клипов (аутро не срезано -shortest)
    approx_clips = N_SCENES * (CLIP_DUR + an.asm.PAD)
    assert total > approx_clips, f"аутро срезано? total={total:.1f} <= клипы={approx_clips:.1f}"
    # НЕ «часовой» ролик (регресс freeze-tail 2026-07-13)
    assert total < 120, f"часовой ролик — freeze-tail сломан: total={total:.1f}с"
    # музыка не оборвалась на аутро: аудио ≈ длине видео (±1с на xfade/кодек)
    assert abs(audio - total) < 1.5, f"музыка оборвана: audio={audio:.1f} vs video={total:.1f}"

    print(f"OK: narrator-ролик собран {final}")
    print(f"    total={total:.2f}с audio={audio:.2f}с (клипы≈{approx_clips:.1f}, +аутро 3.5с)")
    print(f"    errors={state['errors']}")


if __name__ == "__main__":
    main()
```

Запуск (docker backend — там libass для субтитров; на Mac субтитры-проход упадёт без libass,
тогда временно `subtitles_enabled=False` для локальной проверки монтажа+аутро):
```bash
docker compose -f docker-compose.prod.yml exec backend python3 -u scripts/e2e_narrator_smoke.py
```
Expected: `OK: narrator-ролик собран …`, все ассерты прошли. Финал глазами — на VPS по
`api.aidigitalservice.ru/media/...?v=N` (кэш браузера — менять `?v=`): эмблема последним кадром,
переход в неё плавный (xfade), субтитры фразами синхронны, музыка звучит до конца.

- [ ] **Step 8: Commit**

```bash
git add backend/agents/content/factory/validation.py backend/agents/content/factory/production_nodes.py tests/test_narrator_validation.py scripts/e2e_narrator_smoke.py
git commit -m "feat(narrator): narrator-инвариант validate_brief + прокидка + e2e_narrator_smoke; сьют зелёный"
```

---

## Self-Review

**Spec coverage:**
- ✅ Замена sales_reels (не новый режим) — Task 3 (mode_registry).
- ✅ narrator-роль + один голос — Tasks 1, 5.
- ✅ Сцена = фрагмент нарратива — Tasks 3, 4 (промпты).
- ✅ Субтитры фразами 2-4 слова, окно ∝ словам (M1) — Tasks 6, 7.
- ✅ Аутро PNG-эмблема как muted-сцена в concat (C1+C2) — Tasks 2, 6, 7.
- ✅ Бюджет длины фрагмента (H1) — Task 4.
- ✅ split по словам/дефисам/числам (H2) — Task 6.
- ✅ has_dialogue не трогаем (C4) — Task 3 (тест-инвариант).
- ✅ narrator-инвариант в validate_brief, music_clip цел — Task 8.
- ✅ SMOKE как КОД (e2e_narrator_smoke.py, реальный assemble_node + ffprobe-ассерты: аутро не
  срезано, не часовой, музыка не оборвана) — Task 8 Step 7. Ловит грабли монтажа, невидимые юнитам.

**Ревью-правки плана (проверено по коду):**
- ✅ C1 — few-shot пример Режиссёра стал narrator (был диалог role:мастер) + тест — Task 4.
- ✅ C2 — SMOKE расписан как код с ffprobe-ассертами — Task 8 Step 7.
- ✅ H1 — `build_outro_cmd`: длительность и в `anullsrc=…:d={dur}` — Task 6.
- ✅ M1 — narrator-блок валидатора вставлять ВНУТРИ первого цикла (не «строка 68») — Task 8 Step 3.
- ✅ LOW — baseline красных ДО старта (Task 1 Step 0); усилен music_clip регресс-тест (Task 8).

**Placeholder scan:** нет TBD/TODO — весь код в шагах. Task 2 (PNG) зависит от файла Михаила — явно отмечено как условие, graceful-fallback описан.

**Type consistency:** `split_into_chunks(text, max_words=3)`, `build_outro_cmd(emblem_png, dur, aspect_ratio, dest)`, `validate_brief(..., is_narrator=False)`, `NARRATOR_ROLE`, `NARRATOR_VOICE_ID`, `OUTRO_ENABLED/OUTRO_EMBLEM_PATH/OUTRO_DURATION_SEC` — имена согласованы между задачами.

**Порядок задач:** конфиг (1) → ассет (2) → промпты (3,4) → озвучка (5) → assembler-функции (6) → монтаж (7) → валидатор+сьют+SMOKE (8). Каждая задача независимо тестируема; 7 зависит от 6, 8 — финальная интеграция.
