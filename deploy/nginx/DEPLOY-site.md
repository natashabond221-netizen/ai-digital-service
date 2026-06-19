# Деплой сайта-витрины — ручной чек-лист (human-in-the-loop)

Сайт-витрина (`frontend/site/`) публикуется на **aidigitalservice.ru (+www)** как
статика через nginx. Деплой выполняет оператор вручную — ничего не публикуется
автоматом (CLAUDE.md). Бэкенд `/webhooks/cold-lead` уже в проде на api.* (Фаза 1).

## Предусловия
- Фаза 1 (бэкенд) задеплоена: миграция `20260618_1000` применена на прод-БД
  (`alembic upgrade head` на VPS), `/webhooks/cold-lead` отвечает.
- CORS: `aidigitalservice.ru` + `www` уже в `settings.cors_allowed_origins`
  (Sprint 7) — менять не нужно.
- DNS: A-запись `aidigitalservice.ru` и `www` → IP VPS (72.56.248.131).

## Шаги (на VPS)
1. Скопировать статику:
   ```
   rsync -av --delete frontend/site/ aisdr@<vps>:/var/www/ai-sdr-site/
   ```
2. Положить конфиг и включить:
   ```
   sudo cp deploy/nginx/aidigitalservice.ru.conf /etc/nginx/sites-available/
   sudo ln -s /etc/nginx/sites-available/aidigitalservice.ru.conf /etc/nginx/sites-enabled/
   sudo nginx -t
   sudo systemctl reload nginx
   ```
3. Выпустить TLS (как для app.* — см. project_sprint75; если HTTP-01 не идёт,
   использовать DNS-01):
   ```
   sudo certbot --nginx -d aidigitalservice.ru -d www.aidigitalservice.ru
   ```
4. Перезагрузить nginx после certbot:
   ```
   sudo systemctl reload nginx
   ```

## Финальный E2E на проде (после деплоя)
1. Открыть https://aidigitalservice.ru — сайт грузится, неон-дизайн, анимации.
2. На мобиле / с `prefers-reduced-motion` — тяжёлое движение выключено.
3. Заполнить холодную форму (ветка B, без ИНН) → модалка показывает ROII →
   проверить запись в прод-БД:
   ```
   psql "$DATABASE_URL" -c "SELECT email, niche_type, computed_roi_rub, status, utm FROM inbound_leads ORDER BY created_at DESC LIMIT 3;"
   ```
   Ожидание: строка `status=new`, `computed_roi_rub` посчитан, `utm` записан (если
   заходили с `?utm_source=...`).
4. Проверить, что заявка видна в Streamlit-вкладке «📨 Входящие холодные»
   (app.aidigitalservice.ru).
5. Удалить тестовую запись (как чистили АСОИК):
   ```
   psql "$DATABASE_URL" -c "DELETE FROM inbound_leads WHERE email='<тестовый>';"
   ```

## Открытые пункты (до финала, спека «ноль плейсхолдеров»)
- `hero-visual` в index.html — временный CSS-глоу. Заменить лицензионным
  3D-ассетом (своя генерация / сток с коммерческой лицензией). Зафиксировать
  лицензию ассета.
