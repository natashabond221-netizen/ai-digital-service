# Instagram: публикация по кнопке, директ, комментарии — схема

18.11.2026. Ветка `feat/instagram`. Ключ Meta получен и проверен (системный, бессрочный, @gobunovmikhail,
IG user id 17841407097628413) — см. память `instagram-api-setup`.

## Зачем

Сейчас ролик живёт на Маке → AirDrop на телефон → подпись через «Избранное» Telegram → ручная публикация.
Цель Михаила — «полная автоматизация Instagram». Порядок этапов:

1. **Публикация по кнопке** (этот этап): рилс, карусель (до 10 слайдов, слайды — видео или картинки), фото.
2. Директ: входящие → ассистенту с черновиком ответа → отправка по кнопке.
3. Комментарий-слово под рилсом («АССИСТЕНТ») → приватный ответ в директ + уведомление.
4. Статистика роликов в утреннем отчёте.

Этапы 2–4 — после выката этапа 1, отдельной схемой вебхука.

## Human-in-the-loop

Публикация видна всем и не отматывается — уходит **только** после кнопки «✅ Опубликовать» Михаила.
Проверка в двух местах, как у `maps_search`: кнопка ставит `approved`, инструмент MCP публикует только
пост в статусе `approved` (ошибка в коде не опубликует без кнопки).

## Поток (этап 1)

```
VPS/Мак: собрал ролик/карусель + подпись
  └─ scripts/ig_push.py: файлы → IG_PUBLIC_DIR/<id>/ (отдаются по IG_PUBLIC_BASE),
        POST /leads/instagram/posts (basic auth панели, JSON со ссылками)
        прод: строка ig_posts(status=draft) — файлы на прод не грузятся
        └─ Telegram Михаилу (бот ассистента): превью-ссылки, подпись, кнопки
             ✅ Опубликовать (ig:pub:<id>) · ✖️ Отмена (ig:no:<id>)
             правка подписи — ответом (reply) на это сообщение: новый текст = новая подпись
  Михаил жмёт ✅ → status=approved → фоном MCP aids-instagram.ig_publish(post_id)
        → контейнеры Graph API (видео обрабатывается у Meta 30–120 с, опрос status_code)
        → media_publish → permalink → status=published → Telegram «Опубликовано: <ссылка>»
        ошибка → status=failed, текст ошибки Михаилу, кнопка «🔁 Ещё раз»
```

## Состояние (LangGraph не нужен)

Публикация — линейная цепочка без решений модели: граф LangGraph ради неё — лишняя абстракция
(принцип «простота»). Состояние — строка `ig_posts`, каждый шаг пишется в `steps` (наблюдаемость:
вход → вызов инструмента → результат). Когда появится агент, который сам предлагает посты
(этап «контент-план»), он вызовет те же инструменты MCP.

`ig_posts`: id (uuid), created_at, kind (`reel|carousel|image`), caption, media (JSONB: [{url, type}]),
cover_url, collaborators (JSONB, ≤3 логина), status (`draft|approved|publishing|published|failed|cancelled`),
ig_media_id, permalink, error, steps (JSONB), published_at. Правка подписи находит пост по метке «ig <8 знаков id>» в сообщении, на которое ответил Михаил.

## Инструменты (MCP `aids-instagram`, backend/mcp/instagram.py)

| Инструмент | Что делает | Деньги/внешнее |
|---|---|---|
| `ig_account` | логин, подписчики, число публикаций | чтение |
| `ig_publish(post_id)` | публикует пост в статусе approved | **публично**, только после кнопки |

Клиент Graph API — `backend/services/instagram_graph.py` (httpx, try/except на каждый вызов, таймауты).
База — `META_GRAPH_BASE_URL` (по умолчанию `https://graph.facebook.com`). Из Москвы graph.facebook.com,
вероятно, режется ТСПУ, как Telegram — тогда в .env прода URL Cloudflare-Worker-прокси
`deploy/cloudflare/meta-graph-proxy-worker.js` (тот же приём, что у Telegram и OpenRouter).

## Контракт Graph API (проверить живьём перед выкатом)

- Рилс: `POST /{ig}/media` media_type=REELS, video_url, caption, share_to_feed=true, [cover_url], [collaborators]
- Карусель: на каждый слайд `POST /{ig}/media` is_carousel_item=true + image_url или media_type=VIDEO + video_url;
  потом `POST /{ig}/media` media_type=CAROUSEL, children=<id,id>, caption
- Опрос: `GET /{container}?fields=status_code` до FINISHED (ERROR/EXPIRED — сбой)
- `POST /{ig}/media_publish` creation_id → id; `GET /{id}?fields=permalink`
- Лимит: 100 публикаций API в сутки (`content_publishing_limit`)
- Instagram сам скачивает файлы по ссылке. Почему не через прод: на api.* nginx пропускает тело
  до 10 МБ, а рилс весит десятки МБ (правка nginx прода рискованна — память nginx-prod-config-drift).
  Файлы лежат там, где собираются (VPS vibe), и отдаются публично: `files.aidigitalservice.ru`
  (туннель Cloudflare `vibe` → статический сервер на VPS, папка ~/ig-public). Видео: MP4 H.264 + AAC,
  ≤ 15 мин, 9:16; картинки только JPEG.
- Проверено 18.11 с VPS (чтение): аккаунт отдаётся, `content_publishing_limit` 0/100 за сутки.

## Что нужно от Михаила (стоп-точки)

1. Ключи `INSTAGRAM_ACCESS_TOKEN`, `INSTAGRAM_APP_SECRET`, `INSTAGRAM_USER_ID=17841407097628413` в `/etc/ai-sdr/.env` прода.
1а. Согласие на публичную папку `files.aidigitalservice.ru` на VPS (новое имя в туннеле Cloudflare).
2. Проверка из прода: доходит ли graph.facebook.com; если нет — Worker в Cloudflare.
3. merge, push, deploy, миграция.
4. Первая живая публикация — его кнопкой.
