# Pin на bookworm (Debian 12), а не на default 3.11-slim (Trixie/13).
# Trixie переименовал libgdk-pixbuf2.0-0 → libgdk-pixbuf-2.0-0 — апгрейд
# сломает apt-install. На bookworm все имена под WeasyPrint известные.
FROM python:3.11-slim-bookworm

# Системные зависимости.
#
# fonts-inter         — основной шрифт SoW-PDF (см. sow.css, var --primary-color).
# fonts-dejavu-core   — fallback для кириллицы.
# libpango/libcairo/  — нужны WeasyPrint (Sprint 6); без них import weasyprint
#   libharfbuzz/         падает с OSError при загрузке native-обёрток.
#   libgdk-pixbuf/
#   shared-mime-info
# curl                — для HEALTHCHECK.
# ffmpeg              — монтаж контент-фабрики B2b (нормализация/склейка/микс/
#   сегменты липсинка) + прожиг субтитров (-vf subtitles=, требует libass;
#   пакет ffmpeg из bookworm собран с --enable-libass).
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    fonts-inter \
    fonts-dejavu-core \
    libpango-1.0-0 \
    libpangoft2-1.0-0 \
    libharfbuzz0b \
    libcairo2 \
    libgdk-pixbuf2.0-0 \
    shared-mime-info \
    curl \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Зависимости ставим отдельным слоем — пересобирается только при их изменении.
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

# Аудио-QA STT: whisper выключен флагом WHISPER_ENABLED=False (РФ-VPS, HF режется
# ТСПУ → предзагрузка модели висла по таймауту и морозила сборку ~40 мин). Аудио-QA
# идёт на OpenRouter-фолбэк. HF_HOME оставлен на будущее (безвреден): если whisper
# вернут при GPU/HF-доступе, кэш ляжет вне /root и /home/app — общий путь для
# build-time (root) и рантайма (USER app, см. ниже).
ENV HF_HOME=/opt/hf-cache

# Код приложения и alembic для миграций.
COPY backend/ /app/backend/
COPY alembic/ /app/alembic/
COPY alembic.ini /app/alembic.ini
# Ad-hoc-скрипты (send_pilot.py и т.д.). См. docs/sprint9_outreach_safety.md.
COPY scripts/ /app/scripts/

# Non-root юзер. uid 10001 фиксирован, чтобы права на bind-mount'ы (logs,
# outputs) на хосте можно было предсказуемо выставить chown.
# Home-каталог нужен для fontconfig — без него WeasyPrint при первом рендере
# плюётся "No writable cache directories" и теряет ~1 сек на каждый PDF.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /home/app --create-home --shell /sbin/nologin app \
    && mkdir -p /app/outputs/sow /app/logs \
    && chown -R app:app /app /home/app

USER app

ENV PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/home/app \
    XDG_CACHE_HOME=/home/app/.cache

EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl --fail --silent http://127.0.0.1:8001/health || exit 1

# --workers 4: без этого uvicorn запускает ОДИН процесс, который при
# LLM-запросе (2-3с через прокси, до 30с при неудаче) блокирует обработку
# ВСЕХ остальных запросов — /health, /chat/register и другие клиенты встают
# в очередь и ловят timeout («чат работает через раз», «временные неполадки»).
# 4 независимых процесса: один занят LLM — остальные продолжают отвечать.
# 4 × ~250MiB = ~1Gi при 3.8Gi RAM на VPS — большой запас. imap-контейнер
# делит этот образ, но переопределяет команду в docker-compose.prod.yml,
# поэтому воркеры его не касаются.
# --no-access-log: uvicorn пишет полный URL в access-логи (включая ?token=...),
# а nginx уже делает то же самое с маскировкой для /webhooks/audit-tilda
# (формат api_secret_safe). Поэтому дубль не нужен — отключаем, чтобы токен
# не утекал в `docker logs ai-sdr-backend`. См. project_etap_f_findings.md.
# --proxy-headers --forwarded-allow-ips: адрес клиента из X-Forwarded-For.
# Соединение от nginx приходит в контейнер через docker-proxy с адреса
# шлюза докер-сети (172.16.0.0/12), а не с 127.0.0.1 — без доверия к нему
# request.client.host у ВСЕХ запросов был адресом шлюза, и лимиты по IP
# не держали ничего (аудит 02.10.2026). '*' ставить нельзя: тогда uvicorn
# берёт самый левый адрес цепочки, а его подделывает клиент (nginx
# дописывает настоящий адрес в конец, $proxy_add_x_forwarded_for).
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8001", "--no-access-log", "--workers", "4", "--proxy-headers", "--forwarded-allow-ips=127.0.0.1,172.16.0.0/12"]
