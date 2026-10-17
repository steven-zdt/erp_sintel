"""
POST /api/v1/inventario/historial-servicios/{uuid}/vincular-proyecto/

Hasta el paso 10 (proyectos) respondia 400 "modulo no disponible"; con
proyectos instalado verifica que el proyecto exista (DSV de la soft-reference)
antes de guardar proyecto_uuid/proyecto_nombre.
"""

import uuid

import pytest

from apps.inventario.models import HistorialServicio, Servicio
from apps.proyectos.models import Proyecto


@pytest.fixture
def historial(db):
    servicio = Servicio.objects.create(nombre="Instalacion", codigo="SRV-VINC")
    return HistorialServicio.objects.create(servicio=servicio)


def _url(historial):
    return f"/api/v1/inventario/historial-servicios/{historial.uuid}/vincular-proyecto/"


def test_vincula_proyecto_existente(api_admin, historial):
    proyecto = Proyecto.objects.create(nombre="Proyecto Vinculo")

    resp = api_admin.post(
        _url(historial),
        {"proyecto_uuid": str(proyecto.uuid), "proyecto_nombre": proyecto.nombre},
        format="json",
    )

    assert resp.status_code == 200, resp.content
    historial.refresh_from_db()
    assert historial.proyecto_uuid == proyecto.uuid
    assert historial.proyecto_nombre == "Proyecto Vinculo"


def test_proyecto_inexistente_no_se_guarda(api_admin, historial):
    resp = api_admin.post(_url(historial), {"proyecto_uuid": str(uuid.uuid4())}, format="json")

    assert resp.status_code == 400
    assert "no existe" in resp.json()["detail"]
    historial.refresh_from_db()
    assert historial.proyecto_uuid is None
