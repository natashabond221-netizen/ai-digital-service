# Персистентность медиа фабрики: bind-mount `/app/media`

**Дата:** 2026-07-10
**Ветка:** `fix/factory-media-volume`
**Затрагивает:** `docker-compose.prod.yml` (только)

## Проблема

Медиа контент-фабрики (`/app/media/factory` — сгенерированные сцены, референсы,
`mixed.mp4`) **не персистится**: в `docker-compose.prod.yml` у сервиса `backend`
нет bind-mount для `/app/media`. Файлы живут в эфемерном слое контейнера, поэтому
любой пересбор образа (`docker compose build backend`) стирает все ролики.

**Доказано 2026-07-10:** после `docker compose build backend` папка
`/app/media/factory` в контейнере пропала, `MEDIA_DIR.exists() == False`.

## Причина

`docker-compose.prod.yml` монтирует `backend` два bind-volume:

```
- /var/lib/ai-sdr/outputs:/app/outputs   # SoW PDF переживают рестарт
- /var/log/ai-sdr:/app/logs              # логи на хост
```

`/app/media` среди них нет → эфемерно.

`MEDIA_DIR` в коде указывает верно:
- `backend/agents/content/factory/media_config.py:82` → `/app/media/factory`
- `backend/agents/content/config.py:17` → `/app/media/content_drafts` (агент-контентщик)

Путь в коде **не меняем** — чиним только монтирование.

## Кто работает с `/app/media` на диске (разбор развилки «сколько сервисов монтировать»)

| Сервис | Образ | Трогает media-файлы на ФС? |
|---|---|---|
| **`backend`** | `ai-sdr-backend:latest` | **ДА** — пишет и читает |
| `imap-listener` | `ai-sdr-backend:latest` | нет (обработка почты) |
| `streamlit` | `ai-sdr-streamlit:latest` | нет (ходит в media через HTTP к backend) |
| `screenwriter-ui` | `ai-sdr-streamlit:latest` | нет (ходит в media через HTTP к backend) |

Обоснование по коду:
- **produce-воркер** (`run_produce_job` в `produce_job.py`) исполняется **внутри процесса
  `backend`** через FastAPI BackgroundTasks (см. docstring `produce_job.py:4`) — он пишет
  сцены/референсы/`mixed.mp4` в `MEDIA_DIR`. Отдельного produce-сервиса в compose нет.
- **раздача статики**: `backend/main.py:64` монтирует всю `/app/media` как
  `StaticFiles` — backend же **читает** media с диска при HTTP-запросах.
- **UI-панели** (`screenwriter_app.py`, `streamlit_app.py`) обращаются к media
  **только по HTTP** через `AIDS_API_BASE`/`API_BASE` → `http://backend:8001`.
  Свой диск не читают, поэтому mount им не нужен.

**Вывод:** bind-mount нужен **только сервису `backend`**. Монтировать в
imap/streamlit/screenwriter — лишнее (YAGNI).

## Решение

Добавить в секцию `volumes:` сервиса `backend` один bind-mount по образцу
существующих (тот же стиль `- host:container   # комментарий`):

```yaml
- /var/lib/ai-sdr/media:/app/media       # ролики фабрики переживают пересбор
```

Host-путь `/var/lib/ai-sdr/media` — в той же `/var/lib/ai-sdr`, где уже лежит
`outputs` (единое место под тяжёлые артефакты).

Монтируем `/app/media` **целиком** (не только `/app/media/factory`) — под ним
живут и `factory/`, и `content_drafts/` (агент-контентщик), оба пишутся тем же
процессом `backend`. Один mount спасает оба.

## Действия Михаила на VPS при деплое

1. **ПЕРЕД `docker compose up`** создать host-каталог, иначе Docker создаст пустой
   root-owned каталог автоматически:
   ```bash
   mkdir -p /var/lib/ai-sdr/media
   ```
2. Пересобрать и поднять backend:
   ```bash
   docker compose -f docker-compose.prod.yml up -d --build backend
   ```

## Ожидаемое поведение после фикса

- **Медиа прошлых прогонов НЕ восстановятся** — они уже стёрты предыдущими
  пересборками. Это ожидаемо. Первый ролик после деплоя будет чистым прогоном
  produce.
- Все последующие ролики переживают любой `docker compose build`/деплой.

## Критерий успеха

- `docker compose -f docker-compose.prod.yml config` показывает mount
  `/var/lib/ai-sdr/media:/app/media` у сервиса `backend` и **только** у него
  (парсинг compose локально, сеть/VPS не нужны).

## Границы (что НЕ трогаем)

- `MEDIA_DIR` в коде — путь верный.
- Никакого кода, миграций, `.env`.
- Только `docker-compose.prod.yml` + эта спека.
