# ERP SINTEL - imagen unica para web (gunicorn), worker y beat de Celery.
# Ver docker-compose.yaml (produccion) y docker-compose.dev.yaml (desarrollo).
FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DJANGO_SETTINGS_MODULE=config.settings.prod

WORKDIR /app

# curl: healthcheck. libpq no hace falta (psycopg[binary]); libxml2/libxslt vienen en las wheels de lxml.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

# Dependencias de ejecucion con las versiones exactas del lock (-c) y sin las de
# desarrollo (pytest, ruff). REQUIREMENTS=requirements/dev.txt para la imagen de dev.
# PyYAML no publica wheel cp315: se construye la version puro-Python.
COPY requirements/ requirements/
ARG REQUIREMENTS=requirements/base.txt
RUN PYYAML_FORCE_LIBYAML=0 pip install -r ${REQUIREMENTS} -c requirements/lock-py315.txt

COPY . .

# Estaticos dentro de la imagen (WhiteNoise los sirve). collectstatic no toca la BD;
# la clave solo existe durante este paso.
RUN DJANGO_SECRET_KEY=solo-build-collectstatic-$(python -c "import secrets; print(secrets.token_hex(32))") \
    python manage.py collectstatic --noinput

# Usuario sin privilegios; media/ y media_private/ se montan como volumenes.
RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p media media_private .cache \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000
CMD ["sh", "-c", "gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers ${GUNICORN_WORKERS:-3} --timeout ${GUNICORN_TIMEOUT:-120} --access-logfile -"]
