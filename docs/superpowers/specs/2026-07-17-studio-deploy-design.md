# Дизайн: деплой Studio (wizard песни) на прод

**Дата:** 2026-07-17
**Автор:** советник (брейншторм с Михаилом)
**Статус:** одобрено, готов к чек-листу выполнения

## Цель

Выкатить на прод React-фронт Studio (wizard генерации песни, `frontend/studio/`) + бэкенд `/studio` API как отдельный продукт на поддомене `studio.aidigitalservice.ru`. Это первый выкат всего Studio-стека на прод (сейчас его на проде нет вообще).

## Жёсткие ограничения

1. **Панель Сценариста (порт 8502, `screenwriter-ui`) НЕ трогать** — работает, отдельный продукт. Studio получает СВОЮ инфру.
2. **Общий backend:8001** — `/studio` API уже там, отдельный backend НЕ заводим.
3. **scp/rsync под VPN не работают** → доставка статики через git.
4. **Node.js на VPS НЕТ** → фронт собирается локально на Маке, `dist` доставляется готовым.
5. **SSH под VPN не работает** → все VPS-команды Михаил выполняет через веб-консоль Timeweb (`aisdr@`).

## Архитектура

```
Пользователь → studio.aidigitalservice.ru (Cloudflare Tunnel, обход ТСПУ)
                        ↓
              nginx на VPS (basic-auth .htpasswd-studio)
                    ╱          ╲
   root /var/www/studio       location /studio/ и /media/
   (React dist, статика)       → proxy_pass http://127.0.0.1:8001
                                (ОБЩИЙ backend, где /studio API)
```

**Три части:**
1. **Фронт:** `npm run build` локально → `dist/` → коммит в git (папка `deploy/studio-dist/`) → на VPS `git pull` → `cp` в `/var/www/studio`.
2. **Backend:** ничего нового, `/studio` в общем образе backend (выкатывается с `deploy-merge→main`).
3. **Поддомен:** Cloudflare Tunnel ingress + CNAME + самоподписанный TLS + basic-auth. Инфра уже расписана в `deploy/nginx/studio.aidigitalservice.ru.conf` — переиспользуем, меняем только `location /`.

## Ключевое решение: nginx-конфиг переписать под статику

Существующий `studio.aidigitalservice.ru.conf` написан под СТАРУЮ задумку (studio = Сценарист-Streamlit на 8502). Меняем `location /`:
- было: `proxy_pass http://127.0.0.1:8502` (Streamlit + WebSocket).
- станет: `root /var/www/studio; try_files $uri /index.html;` (SPA-статика) + отдельные `location /studio/` и `location /media/` → `proxy_pass http://127.0.0.1:8001`.
- basic-auth, TLS, Cloudflare-инфра из комментариев — БЕЗ изменений.

**Развязка конфликта поддомена:** и Сценарист, и песенный Studio исторически метили на `studio.`. Решение: `studio.aidigitalservice.ru` → **песенный Studio** (этот продукт). Панель Сценариста остаётся на своём (app-путь или отдельный поддомен позже) — в рамках ЭТОГО деплоя Сценариста не трогаем вообще.

## Порядок выката (детали — в чек-листе плана)

**A. Локально (Мак) — стоп-точки Михаила:**
1. Собрать фронт: `cd frontend/studio && npm run build`.
2. Скопировать `dist` → `deploy/studio-dist/`, закоммитить в `deploy-merge`.
3. Поправить `deploy/nginx/studio.aidigitalservice.ru.conf` (статика вместо 8502), закоммитить.
4. `deploy-merge → main` (merge), `git push origin main`.

**B. На VPS (веб-консоль Timeweb, `aisdr@`):**
5. `cd ~/app && git pull` (принесёт backend-код + dist + nginx-конфиг).
6. `alembic upgrade head` — **3 миграции** (`content_script_providers`, `storyboard_providers`, `song_drafts_jobs`).
7. Пересобрать backend-образ: `make deploy` (или `docker compose ... build backend up -d`).
8. `mkdir -p /var/www/studio && cp -r deploy/studio-dist/* /var/www/studio/`.
9. TLS-cert (самоподписанный, команда в конфиге), `.htpasswd-studio` (basic-auth).
10. `cp` nginx-конфиг в sites-available + symlink + `nginx -t && systemctl reload nginx`.
11. Cloudflare: +ingress в `~/.cloudflared/config.yml` (studio → 127.0.0.1:443) + CNAME studio → туннель (Proxied).

**C. Проверка:**
12. `https://studio.aidigitalservice.ru` — wizard грузится, basic-auth спрашивает пароль.
13. **Проверить Сценариста (8502) — не задет** (открыть его URL, убедиться что работает).
14. Полный e2e песни: wizard → Suno (KIE_API_KEY на VPS есть) → mp3 играет и скачивается.

## Проверено до выката (advisor)

- ✅ Регрессия `NARRATOR_VOICE_ID` Charlotte→Laura закрыта (коммит `cc4c9b0`), иначе выкат сломал бы озвучку Сценариста.
- ✅ `deploy-merge` — надмножество прода (все прод-фиксы покрыты покоммитно).
- ✅ 3 миграции в наборе, env новых нет, Dockerfile не менялся (ffmpeg уже в образе для `/stt`).

## Критические точки деплоя (усиление после аудита Makefile)

1. **`git pull --ff-only` на VPS УПАДЁТ.** `make deploy` → `pull-only` → `git pull --ff-only`. Но прод-`main` (HEAD `bcdc521`) разошёлся с нашим деревом: содержит `bcdc521`, `4218a93`, merge-обёртки, которых нет в `deploy-merge` (хотя их СОДЕРЖИМОЕ у нас есть под SHA `1267aac`/`73f9e5e`). git видит расходящиеся ветки → ff невозможен. **Нельзя просто `make deploy`.** Развязать ДО деплоя (способ выбирает Михаил, см. ниже) — иначе шаг встанет.

2. **`make deploy` перезапускает ОБА сервиса, включая Сценариста — но код его НЕ меняется.** `build` = весь compose, `up -d` = все сервисы (`backend`, `imap`, `streamlit`, `screenwriter-ui`/8502). ПРОВЕРЕНО: `screenwriter_app.py`/`screenwriter.py` относительно общего предка `bc1fdd8` в `deploy-merge` НЕ менялись (дельта пустая) — то что уже на проде. Значит Сценарист получит только ПЕРЕЗАПУСК контейнера (~секунды даунтайма), НЕ новый код. Логика Сценариста не трогается. **Всё равно проверить Сценариста после деплоя (шаг C13)** — на случай побочек от пересборки backend-образа (он общий склад).

3. **Грязное дерево на VPS.** Если на проде есть незакоммиченные правки (правили напрямую) — `git pull`/reset конфликтнут. Проверить `git status --short` на VPS ПЕРЕД любой git-операцией.

4. **Бэкап БД перед миграциями.** 3 миграции меняют схему. `make backup` ДО `make migrate` — обязательно (откат при сбое).

**Развязка расхождения git (способы, выбор Михаила):**
- **A. Force-reset прода на main** (после push нашего main): на VPS `git fetch && git reset --hard origin/main`. Прод-коммиты `bcdc521`/`4218a93` пропадут — НО их содержимое уже в нашем main (Laura, лимит-слов, gpt-audio проверены). Простой, но требует уверенности, что НИЧЕГО прод-уникального не теряется (советник проверил — не теряется).
- **B. Merge на VPS:** `git pull` без `--ff-only` (обычный merge) — создаст merge-коммит, разрешив расхождение. Может дать конфликт в media_config (Laura vs Laura — совпадут). Безопаснее для сохранения прод-истории.
- Рекомендация советника: **A (reset --hard)** — чище, прод-содержимое доказанно покрыто; предварительно `make backup`.

## Явно НЕ делаем (YAGNI)

- Систему подписок/биллинга (Studio платный — отдельная большая фича на потом).
- Установку Node на VPS (dist доставляем готовым).
- Перенос/изменение Сценариста.
- CI-автосборку фронта (пока ручной `npm run build`).

## Открытые вопросы для чек-листа

- Точная команда пересборки backend на VPS (`make deploy` vs ручной docker compose) — сверить с `deploy/Makefile`.
- Существует ли `/etc/nginx/ssl/` и `~/.cloudflared/config.yml` на VPS — проверить перед раскладкой.
