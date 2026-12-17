FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    POETRY_VERSION=2.5.2 \
    POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_CREATE=false

WORKDIR /app

# Системні бібліотеки для pyzbar та OpenCV
RUN apt-get update && apt-get install -y --no-install-recommends \
    libzbar0 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Встановлення Poetry
RUN pip install --upgrade pip && pip install "poetry==$POETRY_VERSION"

# Копіюємо файли конфігурації Poetry для кешування залежностей
COPY pyproject.toml poetry.lock* ./

# Встановлюємо продакшн-залежності напряму в системний Python
RUN poetry install --only main --no-root

# Встановлюємо Chromium та його системні залежності для парсингу чеків ДПС через Playwright
# RUN playwright install --with-deps chromium

# Копіюємо код проєкту
COPY . .

EXPOSE 8050

CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8050"]
