"""
Configuracion de Celery para ERP SINTEL.

Single-tenant: las tareas operan directamente sobre la base de datos,
sin cambio de esquema (no hay schema_context).
"""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("config")
app.config_from_object("django.conf:settings", namespace="CELERY")

# Descubre <app>/tasks.py en todas las INSTALLED_APPS.
app.autodiscover_tasks()

# Los schedules periodicos (dashboard, facturas) se registran en
# CELERY_BEAT_SCHEDULE de settings a medida que se migran esas apps.
