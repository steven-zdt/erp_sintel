"""Caida de Redis como cache (plan post-auditoria, caso 15): se puede entrar, consultar y guardar."""

import runpy

import pytest
from django.core.cache import cache

from apps.contabilidad import sincronizacion
from apps.empleados.models import Devengo
from apps.empleados.tests.test_lote5_anular_pagada import _devengo

pytestmark = pytest.mark.django_db


@pytest.fixture
def redis_caido(settings, monkeypatch):
    """La cache y las sesiones tal como las define base.py, apuntando a un puerto sin nadie escuchando."""
    monkeypatch.setenv("REDIS_CACHE_URL", "redis://127.0.0.1:1/1")
    produccion = runpy.run_path(str(settings.BASE_DIR / "config" / "settings" / "base.py"))
    opciones = produccion["CACHES"]["default"]["OPTIONS"]
    opciones.update(SOCKET_CONNECT_TIMEOUT=0.05, SOCKET_TIMEOUT=0.05)
    settings.CACHES = produccion["CACHES"]
    settings.SESSION_ENGINE = produccion["SESSION_ENGINE"]
    assert cache.get("prueba") is None


@pytest.mark.parametrize(
    "ruta",
    [
        "/api/v1/contabilidad/asientos-contables/reporte-conciliaciones/?corte=2026-01-31",
        "/api/v1/dashboard/metricas/",
    ],
)
def test_se_inicia_sesion_y_se_consulta(redis_caido, usuario_admin, client, ruta):
    entrada = client.post("/login/", {"username": usuario_admin.email, "password": "x-Clave-123"})

    assert entrada.status_code == 302
    assert client.get(ruta).status_code == 200


def test_se_guarda_un_documento_con_la_contabilizacion_automatica(
    redis_caido, settings, django_capture_on_commit_callbacks
):
    settings.CONTABILIDAD_CONTABILIZACION_AUTOMATICA = True

    with django_capture_on_commit_callbacks(execute=True) as pendientes:
        devengo = _devengo("APROBADO")

    assert sincronizacion._encolar in pendientes
    assert Devengo.objects.filter(pk=devengo.pk).exists()
