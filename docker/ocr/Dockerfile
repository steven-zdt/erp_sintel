# ERP SINTEL - servicio OCR del RUT (RapidOCR). Imagen aparte porque onnxruntime no publica ruedas para
# Python 3.15 (la imagen del ERP): este contenedor usa Python 3.12 y solo se alcanza por la red interna del compose.
# Contexto de build: la raiz del repo (docker compose build ocr). Ver PLAN_RUT_DIGEST.md.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    RUT_OCR_PORT=8100 \
    RUT_OCR_DIR=/tmp/rut

WORKDIR /app

# libgl1 + libglib2.0-0: las necesita opencv (dependencia de rapidocr) aunque no abra ventanas.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements/ocr.txt requirements/ocr.txt
RUN pip install -r requirements/ocr.txt

# Solo el servidor y el motor, como scripts sueltos (el resto del paquete usa sintaxis de Python 3.14+ y no hace falta aqui).
COPY services/rut_digest/ocr_server.py services/rut_digest/ocr_worker.py ./

RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /tmp/rut \
    && chown -R appuser:appuser /tmp/rut
USER appuser

EXPOSE 8100
CMD ["python", "ocr_server.py"]
