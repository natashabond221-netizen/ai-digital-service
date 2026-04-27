# CLAUDE.md — AI Digital Service Platform

Этот файл — оперативный гайд для Claude Code и других ассистентов по проекту.

## Что это

Мультиагентная B2B-платформа: автономно ищет компании в РФ, выявляет их «боли» через LLM, генерирует персонализированные PDF-презентации и (в перспективе) внедряет ИИ-решения. Целевая ниша из текущих слайдов — нефтесервис / промышленный комплаенс (упоминается ГОСТ 33213-2014, API 13B).

Стадия: **ранний MVP / прототип**. Есть один работающий агент на mock-данных, PDF-фабрика, заглушка FastAPI.

## Стек

- **Backend:** FastAPI + Uvicorn, PostgreSQL + pgvector (заявлено, не подключено)
- **LLM-слой:** OpenRouter через OpenAI SDK; маршрутизация модели по типу задачи (см. `LLMRouter`)
- **Агенты:** CrewAI / LangChain в `requirements.txt`, но фактически пока используется прямой вызов OpenRouter
- **PDF:** ReportLab + Jinja2
- **Frontend:** Next.js / React / Three.js / Tailwind (заявлено, папка пустая)
- **Контейнер:** Python 3.10-slim
- **Compliance:** заявлено 152-ФЗ / Yandex Cloud (мер пока нет)

## Структура

```
.
├── backend/
│   ├── main.py             # FastAPI app, только /  и /health
│   ├── core/
│   │   └── llm_router.py   # LLMRouter — Hybrid Brain (OpenRouter) с fallback
│   ├── requirements.txt    # без пинов версий
│   └── .env                # OPENROUTER_API_KEY и т.п. (не коммитить!)
├── agents/
│   └── hunter.py           # HunterAgent: поиск + квалификация лидов + PDF
├── build_pdf.py            # PDFFactory: рендер слайдов из slides.json
├── slides.json             # шаблоны слайдов с Jinja-переменными
├── outputs/                # сгенерированные PDF
├── frontend/               # пусто
├── docs/                   # пусто
├── Dockerfile              # запуск uvicorn на 8000
└── README.md
```

## Ключевые компоненты

### `backend/core/llm_router.py` — LLMRouter
- 4 «роли»: `architect` (Claude 3.5 Sonnet), `coder` (DeepSeek Coder), `analyst` (DeepSeek Chat), `fast` (Gemini Flash 1.5)
- Fallback: если основная модель упала → пробует `fast`
- Глобальный singleton `router` экспортируется из модуля
- ⚠️ Использует **синхронный** OpenAI client внутри потенциально async-контекста

### `agents/hunter.py` — HunterAgent
- Имитация поиска компаний по ОКВЭД (mock-данные внутри `search_by_okved`)
- Фильтрация по выручке
- LLM-квалификация «боли» через `router.complete(task_type="analyst")`
- Опционально — генерация PDF через `PDFFactory`
- ⚠️ `contact_email` синтезируется (`ceo@<name>.ru`) — для реального outreach неприменимо (152-ФЗ + спам)

### `build_pdf.py` — PDFFactory
- Landscape A4, 4 цвета фирстиля (золото / графит / серый / белый)
- Подложка glassmorphism, шрифт Arial с macOS, иначе Helvetica
- Подстановка через Jinja2: `{{ target_company }}`, `{{ pain_point }}`, `{{ revenue }}`
- ⚠️ Хардкод пути шрифта `/System/Library/Fonts/Supplemental/Arial.ttf` — не работает в Docker

### `backend/main.py` — FastAPI
- Только `GET /` и `GET /health`
- ⚠️ CORS открыт на `["*"]` со всеми методами — допустимо только пока нет аутентификации; при включении авторизации `allow_origins=["*"]` + `allow_credentials=True` браузер игнорирует молча
- Эндпоинтов под агентов **нет**

## Запуск

### Локально
```bash
cd backend
pip install -r requirements.txt
uvicorn backend.main:app --reload --port 8000
```

### Hunter standalone
```bash
# из корня проекта
python -m agents.hunter
# или
python agents/hunter.py
```
Требуется `OPENROUTER_API_KEY` в `backend/.env`.

### Docker
```bash
docker build -t ai-digital-service .
docker run -p 8000:8000 --env-file backend/.env ai-digital-service
```

## Конвенции и привычки

- **Язык кода:** комментарии и docstrings — на русском (так уже принято в коде)
- **Логи:** сейчас `print()` → при росте проекта переходить на `logging` или `loguru`
- **Конфиг:** через `python-dotenv` + `os.getenv`. Settings-класс ещё не введён
- **Имена:** PascalCase для классов, snake_case для функций (стандартный Python-стиль)
- **Mock vs real:** mock-данные сейчас зашиты прямо в коде агента — отделять при первом же реальном источнике

## Важно знать (gotchas)

1. **`backend/.env`** содержит секреты. В deny-листе Claude Code уже запрещено его читать. Убедись, что есть `.gitignore` с `*.env`
2. **`sys.path.append`** в `agents/hunter.py:10` — костыль для импорта `build_pdf`. При появлении пакетной структуры заменить на нормальные импорты
3. **`requirements.txt`** без пинов и с дублем `python-dotenv` (строки 6 и 12)
4. **CrewAI / LangChain в зависимостях, но не используются** — либо подключить, либо удалить
5. **Postgres / pgvector в стеке заявлены, но БД-моделей нет** — слой персистентности отсутствует
6. **PDF-фабрика хардкодит macOS-путь** — в Docker отрисует Helvetica и кириллица сломается. Класть Arial/DejaVu в образ
7. **Async vs sync:** FastAPI ждёт async, но `LLMRouter` блокирующий. При росте RPS будет затыкать event loop

## Roadmap (минимальный)

- [ ] Async LLM (`AsyncOpenAI`)
- [ ] Реальный источник лидов (Rusprofile / Контур.Фокус API)
- [ ] Persistence: SQLAlchemy + Alembic + Postgres + pgvector
- [ ] FastAPI-эндпоинты для запуска агентов и забора результатов
- [ ] Auth (JWT / API-ключ) и rate-limit
- [ ] Тесты (pytest), хотя бы на LLMRouter, PDFFactory, Hunter
- [ ] CI: ruff + mypy + pytest
- [ ] `.gitignore` с `*.env`, `outputs/`, `__pycache__/`
- [ ] Settings-модуль (Pydantic Settings)
- [ ] Логирование вместо `print`
- [ ] Шрифты в Docker-образ
- [ ] Frontend-скелет (Next.js)
- [ ] Реальная 152-ФЗ-обвязка: согласия, ретеншен, договор-обработчик

## Тесты

Пока нет. Когда появятся — запускать `pytest -q` из корня.
