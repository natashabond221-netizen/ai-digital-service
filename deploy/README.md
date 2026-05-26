# Sprint 7 — VPS-деплой `api.aidigitalservice.ru`

Step-by-step инструкция первого деплоя. Этапы B-G из плана Sprint 7.
Все команды выполняются в SSH-сессии на VPS, если не указано иное.

## Целевая раскладка

```
VPS (Ubuntu 24.04, 2 vCPU / 4 GB / 50 GB)
├── /home/aisdr/app/                 ← клон репо (git pull сюда)
├── /etc/ai-sdr/.env                 ← прод-секреты (root:root, 0600)
├── /var/lib/ai-sdr/outputs/         ← SoW PDF (volume для backend-контейнера)
├── /var/log/ai-sdr/                 ← логи приложения (bind-mount)
├── /var/backups/ai-sdr/             ← pg_dump .sql.gz (14 шт. ротация)
├── /etc/nginx/sites-enabled/api.aidigitalservice.ru.conf
└── Postgres 16 (хост, localhost:5432)
```

Контейнеры:
- `ai-sdr-backend` — uvicorn на 127.0.0.1:8001 (nginx проксирует)
- `ai-sdr-imap` — `python -m backend.agents.replies.imap_listener --watch 60`

---

## B. Покупка VPS и DNS (твои руки, ~30 минут)

### B.1 Заказ VPS на Timeweb

- Тариф: **Premium NVMe, 2 vCPU / 4 GB / 50 GB / 1 Гбит/с, Москва, Ubuntu 24.04**
- **Снять галочку «Бэкапы 300₽/мес»** — делаем pg_dump сами.
- Итого: 1 000 ₽/мес.

Перед заказом или сразу после — добавить SSH-ключ через панель Timeweb
(не пароль root'а). Локально:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/aidigitalservice_vps -C "aidigitalservice@laptop"
cat ~/.ssh/aidigitalservice_vps.pub
# вставить в Timeweb → Профиль → SSH-ключи
```

После создания VPS Timeweb пишет IP. Записать как `$VPS_IP`.

### B.2 DNS — A-запись для api-поддомена

В личке регистратора `aidigitalservice.ru`:

```
Type:  A
Name:  api
Value: <VPS_IP>
TTL:   300
```

Проверка propagation (с локали):

```bash
dig +short api.aidigitalservice.ru
# должно вернуть VPS_IP в течение 5-15 минут
```

### B.3 GitHub deploy-key

Локально создать ключ-пару:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/ai-sdr-deploy -N "" -C "ai-sdr-deploy@vps"
cat ~/.ssh/ai-sdr-deploy.pub
```

Публичный ключ скопировать в GitHub:
`https://github.com/natashabond221-netizen/ai-digital-service/settings/keys`
→ **Add deploy key**, **Allow write access = НЕТ** (read-only).

Приватный ключ пока остаётся на ноуте — перенесём на VPS в шаге C.4.

### Checkpoint #2

- [ ] VPS куплен, IP записан
- [ ] DNS A `api.aidigitalservice.ru → VPS_IP` отвечает в `dig`
- [ ] `ssh root@$VPS_IP` работает
- [ ] GitHub deploy-key создан и добавлен в репо

---

## C. Базовая настройка VPS (~40 минут)

Все команды — на VPS под root, если не сказано иное.

### C.1 Пользователь и SSH-харднинг

```bash
adduser --disabled-password --gecos "" aisdr
usermod -aG sudo aisdr
mkdir -p /home/aisdr/.ssh
cp /root/.ssh/authorized_keys /home/aisdr/.ssh/
chown -R aisdr:aisdr /home/aisdr/.ssh
chmod 700 /home/aisdr/.ssh
chmod 600 /home/aisdr/.ssh/authorized_keys

# Запретить root SSH и password-вход
sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config
sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
systemctl restart ssh
```

Проверка с локали — открыть НОВУЮ вкладку терминала (не закрывая текущую под root):

```bash
ssh aisdr@$VPS_IP
# должно пустить по ключу, sudo -i должен работать
```

### C.2 Firewall

```bash
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable
ufw status
```

### C.3 Базовый софт

```bash
apt update && apt upgrade -y
apt install -y \
  ca-certificates curl gnupg git make \
  postgresql-16 \
  nginx \
  certbot python3-certbot-nginx

# Docker engine + compose v2 (по официальной инструкции Docker)
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
  | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
chmod a+r /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
  https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" \
  > /etc/apt/sources.list.d/docker.list
apt update
apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

# Разрешить aisdr запускать docker без sudo
usermod -aG docker aisdr
```

После добавления в группу docker — выйти и зайти заново под `aisdr`.

### C.4 Deploy-key для git pull

```bash
# Под aisdr
mkdir -p ~/.ssh
chmod 700 ~/.ssh
# С локали:
#   scp ~/.ssh/ai-sdr-deploy aisdr@$VPS_IP:~/.ssh/ai-sdr-deploy
# затем на VPS:
chmod 600 ~/.ssh/ai-sdr-deploy

cat >> ~/.ssh/config <<'EOF'
Host github-ai-sdr
  HostName github.com
  User git
  IdentityFile ~/.ssh/ai-sdr-deploy
  IdentitiesOnly yes
EOF
chmod 600 ~/.ssh/config

# Проверка
ssh -T github-ai-sdr
# должно вернуть "Hi natashabond221-netizen/ai-digital-service! You've successfully authenticated"
```

### C.5 Postgres

```bash
# Под root
sudo -u postgres psql <<'SQL'
CREATE DATABASE ai_digital_service;
ALTER USER postgres WITH PASSWORD 'СГЕНЕРИРУЙ_СИЛЬНЫЙ_ПАРОЛЬ';
SQL

# Postgres слушает только localhost (дефолт Ubuntu) — это правильно.
# Проверим:
ss -tlnp | grep 5432
# должно быть 127.0.0.1:5432, НЕ 0.0.0.0:5432
```

Сильный пароль придумать и сохранить в менеджере паролей — он пойдёт в `.env`.

### C.6 Перенос секретов (.env)

**Перед переносом** — обязательно отредактировать локально копию `.env` под прод
(не правь оригинал, скопируй):

```bash
# Локально
cp backend/.env /tmp/.env.prod
# Открой /tmp/.env.prod и поправь следующие ключи под прод:
```

Чек-лист переменных, которые меняются при переезде на VPS:

| Ключ | Локаль | VPS |
|---|---|---|
| `DATABASE_URL` | `...@localhost:5432/...` | `...:<PROD_PG_PASSWORD>@host.docker.internal:5432/ai_digital_service` |
| `AUDIT_URL` | `https://<ngrok>.ngrok-free.app/...` или Tilda | `https://aidigitalservice.ru/audit` (или актуальный Tilda-URL) |
| `BACKEND_BASE_URL` | `http://localhost:8001` | `https://api.aidigitalservice.ru` |
| `ENVIRONMENT` | `dev` | `prod` |
| `OUTREACH_CHANNEL` | `manual` (на старте) | `manual` сперва, потом `email` после первого ручного теста |
| `AUTO_SEND_OUTREACH` | `false` | **`false`** на старте — НЕ включать сразу |
| `IMAP_USER`/`IMAP_PASSWORD` | как локально | те же (a.inbox@aidigitalservice.ru) |
| `UNISENDER_GO_API_KEY` | как локально | тот же |
| `OPENROUTER_API_KEY` | как локально | тот же |
| `AUDIT_WEBHOOK_SECRET` | как локально | **сгенерировать новый** для прода (`openssl rand -hex 32`) |

После того как `/tmp/.env.prod` готов:

```bash
# Локально
scp /tmp/.env.prod aisdr@$VPS_IP:/tmp/.env

# На VPS под root
mkdir -p /etc/ai-sdr
mv /tmp/.env /etc/ai-sdr/.env
chown root:root /etc/ai-sdr/.env
chmod 600 /etc/ai-sdr/.env

# Локально стереть копию
shred -u /tmp/.env.prod
```

### Checkpoint #3

- [ ] `ssh aisdr@$VPS_IP` работает, root SSH запрещён
- [ ] `docker ps` под aisdr без sudo возвращает пустой список (норм)
- [ ] `ssh -T github-ai-sdr` пустил
- [ ] Postgres слушает 127.0.0.1:5432
- [ ] `/etc/ai-sdr/.env` лежит с правами `-rw------- root root`

---

## D. Первый деплой (~20 минут)

```bash
# Под aisdr
cd ~
git clone github-ai-sdr:natashabond221-netizen/ai-digital-service.git app
cd app
make -f deploy/Makefile init
# init создаст /var/lib/ai-sdr/outputs, /var/log/ai-sdr, /var/backups/ai-sdr
# и проверит наличие /etc/ai-sdr/.env

make -f deploy/Makefile deploy
# pull-only (уже свежо) → build (~3-5 мин, weasyprint собирается) → migrate → up -d
```

Проверка:

```bash
make -f deploy/Makefile ps        # оба контейнера healthy
make -f deploy/Makefile health    # HTTP 200 {"status":"healthy"...}
make -f deploy/Makefile logs      # Ctrl+C чтобы выйти
```

### D.2 Nginx config

```bash
# Под root
cp /home/aisdr/app/deploy/nginx/api.aidigitalservice.ru.conf \
   /etc/nginx/sites-available/
ln -s /etc/nginx/sites-available/api.aidigitalservice.ru.conf \
      /etc/nginx/sites-enabled/

# Удалить дефолтный сайт, чтобы не было конфликта по 80
rm -f /etc/nginx/sites-enabled/default

# Каталог для ACME-challenge
mkdir -p /var/www/certbot

nginx -t   # должен сказать "syntax is ok" + "test is successful"
systemctl reload nginx
```

### Checkpoint #4

- [ ] `curl http://api.aidigitalservice.ru/health` отвечает 200
- [ ] `curl http://api.aidigitalservice.ru/nginx-health` отвечает "ok"

---

## E. TLS через Let's Encrypt (~10 минут)

```bash
# Под root
certbot --nginx \
  -d api.aidigitalservice.ru \
  --non-interactive \
  --agree-tos \
  --email lqaz991@gmail.com \
  --redirect
```

certbot допишет server-блок для 443 и редирект 80→443 прямо в наш файл
`/etc/nginx/sites-enabled/api.aidigitalservice.ru.conf`. Auto-renew
устанавливается через systemd timer `certbot.timer` — проверить:

```bash
systemctl status certbot.timer
certbot renew --dry-run   # должен сказать "Congratulations, all simulated renewals succeeded"
```

### Checkpoint #5

- [ ] `curl https://api.aidigitalservice.ru/health` отвечает 200 с валидным TLS
- [ ] `curl -I http://api.aidigitalservice.ru/health` отдаёт 301 на https
- [ ] `certbot renew --dry-run` зелёный

---

## F. Обновление внешних интеграций (~20 минут)

### F.1 Tilda Webhook

В админке Tilda → Контент → Формы → твой Briefer-аудит:

- URL Webhook: меняешь с ngrok/локали на
  `https://api.aidigitalservice.ru/webhooks/audit-tilda?token=<AUDIT_WEBHOOK_SECRET_ИЗ_PROD_ENV>`
- **Опубликовать сайт** (без публикации Tilda НЕ начнёт слать на новый URL).

### F.2 UniSender Go

Если используются event webhooks (для replies через webhook, а не только IMAP):

- В UniSender Go → Настройки → Webhooks: новый URL под прод-домен.

### F.3 Тест Tilda submit

С браузера заполни Tilda-форму на любом тестовом ИНН.
На VPS:

```bash
make -f deploy/Makefile logs | grep audit-tilda
# должна быть строка с POST /webhooks/audit-tilda?token=... → 200
```

### Checkpoint #6

- [ ] Tilda submit доходит до VPS (видно в логах backend)
- [ ] Лид в БД получил запись в `enrichment.audit_submissions` (проверь через `make db-shell`)

---

## G. Бэкапы и мониторинг (~15 минут)

### G.1 Cron pg_dump

```bash
# Под root
cp /home/aisdr/app/deploy/cron.d/ai-sdr-backup /etc/cron.d/ai-sdr-backup
chown root:root /etc/cron.d/ai-sdr-backup
chmod 644 /etc/cron.d/ai-sdr-backup

# Проверка — запустить руками
sudo -u aisdr bash -c 'cd /home/aisdr/app && make -f deploy/Makefile backup'
make -f deploy/Makefile backup-list
```

### G.2 Что мониторить руками (пока без Prometheus/Grafana)

- `make health` — раз в день после первого боевого E2E
- `make ps` — оба контейнера должны быть `healthy`/`Up`
- `df -h /var/lib /var/log /var/backups` — диск
- `journalctl -u nginx --since "1 hour ago"`
- `make logs` при разборе инцидентов

### Checkpoint #7 (через сутки)

- [ ] В `/var/backups/ai-sdr/` появился свежий `.sql.gz` после ночи
- [ ] `make ps` — оба контейнера healthy
- [ ] Tilda тестовый submit за сутки прошёл хотя бы один раз

---

## H. Sprint 12 — Re-engagement Agent (~15 минут)

Этот раздел применяется **после** базового деплоя из A-G. Re-engagement Agent — отдельный cron-job, который запускает агент через одноразовый docker-контейнер (тот же образ `ai-sdr-backend:latest`, что и API). Хостовый Python и venv не нужны.

### H.1 Установка cron-файла

```bash
# Под root
cp /home/aisdr/app/deploy/cron.d/ai-sdr-reengage /etc/cron.d/ai-sdr-reengage
chown root:root /etc/cron.d/ai-sdr-reengage
chmod 644 /etc/cron.d/ai-sdr-reengage

# Проверить, что cron подхватил
systemctl status cron --no-pager | head -5
```

### H.2 Включение в `.env`

Добавить в `/etc/ai-sdr/.env`:

```bash
REENGAGEMENT_ENABLED=false      # на первый запуск ОБЯЗАТЕЛЬНО false
REENGAGEMENT_HOURLY_LIMIT=50    # дефолт, можно опустить
```

### H.3 UniSender admin — webhook на /webhooks/unisender

В админке UniSender Go → Настройки → Webhooks:

- URL: `https://api.aidigitalservice.ru/webhooks/unisender`
  (тот же endpoint, что и для bounce/delivery с Sprint 4 — теперь он ещё пишет в `email_events`)
- Включить события: `opened`, `clicked`, `hard_bounce`, `soft_bounce`, `spam`, `unsubscribed`, `delivered`

### H.4 Smoke-test runner'а (через docker)

```bash
# Под aisdr — ручной dry-run в одноразовом контейнере.
# dry_run=True игнорирует REENGAGEMENT_ENABLED.
cd /home/aisdr/app
docker compose -f docker-compose.prod.yml run --rm --no-deps backend \
    python -m backend.agents.re_engagement.runner --dry-run

# Ожидаемый вывод:
#   reengage: запуск (dry_run=True), кандидатов=N
#   reengage: завершён sent=0 skipped=N
# (N = 0 на пустом проде; если уже есть лиды в окне 48-72h — будет >0)
```

Если падает на `DATABASE_URL` — `.env` не подхватился из `/etc/ai-sdr/.env`. Проверь `cat docker-compose.prod.yml | grep env_file`.

### H.5 Включение

После того как H.4 отработал:

```bash
# Под root — переключить REENGAGEMENT_ENABLED в /etc/ai-sdr/.env
sudo sed -i 's/^REENGAGEMENT_ENABLED=false/REENGAGEMENT_ENABLED=true/' /etc/ai-sdr/.env
```

Cron подхватит на следующем тике (:15 каждого часа). Можно дёрнуть руками сразу:

```bash
cd /home/aisdr/app
docker compose -f docker-compose.prod.yml run --rm --no-deps backend \
    python -m backend.agents.re_engagement.runner

# Мониторинг
tail -f /var/log/ai-sdr/reengage.log
```

Heartbeat-файл `/tmp/reengage_alive` создаётся **внутри одноразового контейнера** и исчезает с его остановкой — поэтому на хосте его нет. Признак живости вместо heartbeat'а — свежие записи в `/var/log/ai-sdr/reengage.log` после каждого :15 тика (cron перенаправляет stdout/stderr).

### Checkpoint #8

- [ ] cron-файл установлен и `systemctl status cron` не показывает ошибок
- [ ] `--dry-run` (H.4) отрабатывает без падений
- [ ] UniSender админка отдаёт события на webhook (видно в `email_events` после тестового письма)
- [ ] После включения `REENGAGEMENT_ENABLED=true` первый тик сработал (новые строки `reengage:` в /var/log/ai-sdr/reengage.log)

---

## Откат / disaster recovery

### Откат деплоя

```bash
cd ~/app
git log --oneline -10           # найти предыдущий коммит
git reset --hard <SHA>
make -f deploy/Makefile build
make -f deploy/Makefile up
```

(Миграции БД не откатываются автоматически — если в неудачном деплое были
несовместимые миграции, нужен `alembic downgrade <revision>` вручную внутри
`make shell-backend`.)

### Восстановление БД из бэкапа

```bash
ls -lt /var/backups/ai-sdr/
gunzip -c /var/backups/ai-sdr/ai_digital_service-20260520-031701.sql.gz \
  | sudo -u postgres psql ai_digital_service
```

### Полное восстановление на новом VPS

1. Заказать новый VPS, повторить этапы C.
2. `scp /var/backups/ai-sdr/<latest>.sql.gz` со старого VPS (или из локального архива).
3. Создать БД, восстановить.
4. `make deploy`.

---

## Что НЕ входит в Sprint 7

- Второй боевой E2E на новом лиде (после VPS, отдельно).
- Перенос данных с локали на прод-БД (прод стартует с пустой схемы).
- Прогон Researcher / Pain-Mapper / outreach на пермских лидах.
- GitHub Actions / CI (используем ручной `make deploy`).
- Prometheus / Grafana / alerting (Sprint 7.5+, когда появятся клиенты).
