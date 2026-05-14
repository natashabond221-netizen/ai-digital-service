# Использование официального образа Python
FROM python:3.10-slim

# Настройка рабочей директории
WORKDIR /app

# Установка системных зависимостей.
#
# fonts-inter         — основной шрифт SoW-PDF (см. sow.css, var --primary-color).
# fonts-dejavu-core   — fallback для кириллицы, если Inter по какой-то причине
#                      не подцепится (см. fallback в sow.css).
# libpango/libcairo/  — системные либы для WeasyPrint (Sprint 6, SoW-Architect).
#   libharfbuzz/      — без них `import weasyprint` упадёт с OSError при
#   libgdk-pixbuf/    — попытке загрузить native-обёртки.
#   shared-mime-info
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
    && rm -rf /var/lib/apt/lists/*

# Копирование требований и установка
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Копирование кода проекта
COPY backend/ /app/backend/

# Установка переменных окружения
ENV PYTHONPATH=/app

# Порт для FastAPI
EXPOSE 8000

# Команда запуска
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
