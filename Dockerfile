# Использование официального образа Python
FROM python:3.10-slim

# Настройка рабочей директории
WORKDIR /app

# Установка системных зависимостей
RUN apt-get update && apt-get install -y \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Копирование требований и установка
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Копирование кода проекта
COPY backend/ /app/backend/
COPY agents/ /app/agents/

# Установка переменных окружения
ENV PYTHONPATH=/app

# Порт для FastAPI
EXPOSE 8000

# Команда запуска
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
