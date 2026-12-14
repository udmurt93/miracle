FROM python:3.12-slim

# Предсказуемый вывод логов и отсутствие мусора в образе.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Зависимости отдельным слоем: меняются реже исходников.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Исходники приложения.
COPY backend ./backend
COPY bot ./bot
COPY bot_shared ./bot_shared
COPY vk_bot ./vk_bot
COPY frontend ./frontend
# Токены дизайн-системы отдаются по /app/css/tokens.css из docs/design.
COPY docs/design ./docs/design
COPY alembic.ini ./alembic.ini
COPY entrypoint.py ./entrypoint.py

# Непривилегированный пользователь и папка вложений (для локального запуска
# контейнера с STORAGE_BACKEND=local; на Railway используется S3-бакет).
RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /app/storage/attachments \
    && chown -R appuser:appuser /app/storage

USER appuser

EXPOSE 8000

CMD ["python", "entrypoint.py"]
