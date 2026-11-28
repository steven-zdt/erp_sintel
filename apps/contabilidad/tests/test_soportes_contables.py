"""Soportes pendientes de ajustes contables: siembra, carga y descarga por API."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.contabilidad.models import SoporteContable

BASE = "/api/v1/contabilidad/soportes-contables/"
pytestmark = pytest.mark.django_db


@pytest.fixture
def soporte():
    return SoporteContable.objects.get_or_create(
        codigo="SOP-T1", defaults={"titulo": "Prueba", "orden": 99}
    )[0]


def _pdf(nombre="soporte.pdf"):
    return SimpleUploadedFile(nombre, b"%PDF-1.4 prueba", content_type="application/pdf")


def test_la_siembra_deja_los_16_soportes_pendientes():
    from importlib import import_module

    from django.apps import apps as django_apps

    mod = import_module("apps.contabilidad.migrations.0007_sembrar_soportes_contables")
    mod.sembrar(django_apps, None)
    mod.sembrar(django_apps, None)  # idempotente
    assert (
        SoporteContable.objects.filter(codigo__startswith="SOP-").exclude(codigo="SOP-T1").count()
        == 16
    )


def test_los_textos_desfasados_se_actualizan_sin_pisar_lo_editado():
    from importlib import import_module

    from django.apps import apps as django_apps

    siembra = import_module("apps.contabilidad.migrations.0007_sembrar_soportes_contables")
    cambio = import_module("apps.contabilidad.migrations.0013_actualizar_textos_soportes")
    SoporteContable.objects.filter(codigo__in=["SOP-10", "SOP-16"]).delete()
    siembra.sembrar(django_apps, None)
    SoporteContable.objects.filter(codigo="SOP-16").update(ajuste="Texto editado a mano")

    cambio.actualizar(django_apps, None)

    pila = SoporteContable.objects.get(codigo="SOP-10")
    assert pila.ajuste == cambio.VIGENTE["SOP-10"]["ajuste"] and pila.valor is None
    assert SoporteContable.objects.get(codigo="SOP-16").ajuste == "Texto editado a mano"
    cambio.restaurar(django_apps, None)
    pila.refresh_from_db()
    assert pila.ajuste == cambio.SEMBRADO["SOP-10"]["ajuste"]


def test_subir_y_descargar_un_soporte(api_admin, api_visor, soporte):
    lista = api_admin.get(BASE).json()
    fila = next(s for s in lista if s["codigo"] == "SOP-T1")
    assert fila["estado"] == "PENDIENTE"
    r = api_admin.post(f"{BASE}{soporte.uuid}/archivos/", {"archivo": _pdf()}, format="multipart")
    assert r.status_code == 201, r.content
    archivo_uuid = r.json()["uuid"]
    fila = next(s for s in api_admin.get(BASE).json() if s["codigo"] == "SOP-T1")
    assert fila["estado"] == "CARGADO" and len(fila["archivos"]) == 1
    d = api_admin.get(f"{BASE}{soporte.uuid}/archivos/{archivo_uuid}/descargar/")
    assert d.status_code == 200 and b"".join(d.streaming_content).startswith(b"%PDF")
    assert api_visor.get(BASE).status_code == 200
    assert (
        api_visor.post(
            f"{BASE}{soporte.uuid}/archivos/", {"archivo": _pdf()}, format="multipart"
        ).status_code
        == 403
    )


def test_rechaza_extension_invalida_y_falta_de_archivo(api_admin, soporte):
    malo = SimpleUploadedFile("virus.exe", b"MZ")
    assert api_admin.post(
        f"{BASE}{soporte.uuid}/archivos/", {"archivo": malo}, format="multipart"
    ).status_code in (400, 422)
    assert api_admin.post(
        f"{BASE}{soporte.uuid}/archivos/", {}, format="multipart"
    ).status_code in (400, 422)
