
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=config.settings.production \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Dhaka

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        gcc \
        libpq-dev \
        libjpeg62-turbo-dev \
        zlib1g-dev \
        tzdata \
    && rm -rf /var/lib/apt/lists/*

# Verify timezone database during image build
RUN python -c "from zoneinfo import ZoneInfo; print(ZoneInfo('Asia/Dhaka'))"

COPY requirements/ /app/requirements/

RUN pip install --upgrade pip \
    && pip install -r requirements/production.txt

COPY . /app/

RUN python manage.py collectstatic --noinput

EXPOSE 8000

CMD ["sh", "-c", "gunicorn config.wsgi:application --workers 2 --bind 0.0.0.0:$PORT"]
