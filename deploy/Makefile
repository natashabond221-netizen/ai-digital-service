# Operational Makefile для VPS-хоста.
# Запускается из корня клона: /home/aisdr/app
#
# Цели разделены на три группы:
#   1. one-shot setup:   init
#   2. routine:          deploy, restart, logs, ps, shell-backend, shell-imap, db-shell
#   3. data:             backup, backup-list, alembic-current, alembic-history
#
# Все docker-команды используют compose-файл prod-варианта явно, чтобы
# случайный `docker compose ...` без -f не задействовал dev-конфиг (его нет,
# но привычка полезная).

COMPOSE      := docker compose -f docker-compose.prod.yml
ENV_FILE     := /etc/ai-sdr/.env
OUTPUTS_DIR  := /var/lib/ai-sdr/outputs
LOG_DIR      := /var/log/ai-sdr
BACKUP_DIR   := /var/backups/ai-sdr
DB_NAME      := ai_digital_service
DB_USER      := postgres

.PHONY: help init deploy build pull-only migrate up down restart logs ps \
        shell-backend shell-imap db-shell backup backup-list \
        alembic-current alembic-history health

help:
	@echo "Targets:"
	@echo "  init             — создать /etc/ai-sdr, /var/lib/ai-sdr, /var/log/ai-sdr, /var/backups/ai-sdr"
	@echo "  deploy           — git pull → build → alembic upgrade → up -d"
	@echo "  pull-only        — только git pull (без перезапуска)"
	@echo "  build            — пересобрать образ"
	@echo "  migrate          — alembic upgrade head внутри контейнера"
	@echo "  up / down        — поднять / остановить compose"
	@echo "  restart          — перезапустить оба сервиса"
	@echo "  logs             — tail -f логов compose"
	@echo "  ps               — статус контейнеров"
	@echo "  health           — curl /health на backend"
	@echo "  shell-backend    — bash в backend-контейнер"
	@echo "  shell-imap       — bash в imap-listener-контейнер"
	@echo "  db-shell         — psql в локальный Postgres"
	@echo "  backup           — pg_dump → \$$BACKUP_DIR/ai_digital_service-YYYYMMDD-HHMMSS.sql.gz"
	@echo "  backup-list      — последние 14 бэкапов"
	@echo "  alembic-current  — текущая ревизия миграций"
	@echo "  alembic-history  — история миграций"

init:
	@echo "==> Создаю каталоги (требуются sudo)"
	sudo mkdir -p $(dir $(ENV_FILE)) $(OUTPUTS_DIR) $(LOG_DIR) $(BACKUP_DIR)
	sudo chown -R 10001:10001 $(OUTPUTS_DIR) $(LOG_DIR)
	sudo chmod 755 $(OUTPUTS_DIR) $(LOG_DIR)
	sudo chmod 700 $(BACKUP_DIR)
	@echo "==> Готово. Теперь scp .env в $(ENV_FILE) (chown root:root, chmod 600)."
	@test -f $(ENV_FILE) && echo "    $(ENV_FILE) уже существует ✓" || echo "    $(ENV_FILE) ОТСУТСТВУЕТ — без него deploy упадёт."

deploy: pull-only build migrate up
	@echo "==> Deploy завершён. Проверь: make health"

pull-only:
	git pull --ff-only

build:
	$(COMPOSE) build

migrate:
	@# Запускаем alembic ОДНОРАЗОВЫМ контейнером, чтобы не зависеть от того,
	@# поднят ли backend. --rm чтобы не плодить остановленные контейнеры.
	$(COMPOSE) run --rm backend alembic upgrade head

up:
	$(COMPOSE) up -d

down:
	$(COMPOSE) down

restart:
	$(COMPOSE) restart

logs:
	$(COMPOSE) logs -f --tail=200

ps:
	$(COMPOSE) ps

health:
	@curl -sS -w "\nHTTP %{http_code}\n" http://127.0.0.1:8001/health || \
	  (echo "Backend не отвечает — make logs"; exit 1)

shell-backend:
	$(COMPOSE) exec backend /bin/bash

shell-imap:
	$(COMPOSE) exec imap-listener /bin/bash

db-shell:
	sudo -u postgres psql $(DB_NAME)

backup:
	@mkdir -p $(BACKUP_DIR)
	@TS=$$(date -u +%Y%m%d-%H%M%S); \
	OUT=$(BACKUP_DIR)/$(DB_NAME)-$${TS}.sql.gz; \
	echo "==> pg_dump → $$OUT"; \
	sudo -u postgres pg_dump $(DB_NAME) | gzip -9 > $$OUT; \
	echo "==> $$(du -h $$OUT | cut -f1) записано"; \
	echo "==> Ротация (оставляем 14 последних)"; \
	ls -1t $(BACKUP_DIR)/$(DB_NAME)-*.sql.gz 2>/dev/null | tail -n +15 | xargs -r rm -v

backup-list:
	@ls -lh $(BACKUP_DIR)/$(DB_NAME)-*.sql.gz 2>/dev/null | tail -14 || echo "Бэкапов нет"

alembic-current:
	$(COMPOSE) run --rm backend alembic current

alembic-history:
	$(COMPOSE) run --rm backend alembic history --verbose
