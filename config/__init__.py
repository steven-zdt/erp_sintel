# Carga la app de Celery al iniciar Django para que @shared_task la use.
# https://docs.celeryq.dev/en/stable/django/first-steps-with-django.html
from .celery import app as celery_app

__all__ = ("celery_app",)
