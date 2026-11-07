"""G7-04 / D4: "Mis solicitudes" -- cada usuario ve solo lo que el envio, en solo lectura."""

import uuid

import pytest

from apps.approvals.models import SolicitudAprobacion
from apps.perfil.services.crud_service import PerfilCRUDService

pytestmark = pytest.mark.django_db

URL = "/api/v1/dashboard/mis-solicitudes/"


def _solicitud(usuario, numero, estado="PENDIENTE", **extra):
    return SolicitudAprobacion.objects.create(
        tipo_documento="ORDEN_COMPRA",
        objeto_uuid=uuid.uuid4(),
        estado=estado,
        solicitante=PerfilCRUDService.perfil_de(usuario),
        snapshot_financiero={"numero": numero, "valor": "150000.00", "dato_interno": "no"},
        **extra,
    )


def test_el_operador_ve_solo_sus_solicitudes(api_operador, usuario_operador, usuario_admin):
    _solicitud(usuario_operador, "OC-1")
    _solicitud(usuario_admin, "OC-AJENA")

    resp = api_operador.get(URL)

    assert resp.status_code == 200
    filas = resp.json()
    assert [f["numero"] for f in filas] == ["OC-1"]
    assert filas[0]["estado"] == "PENDIENTE" and filas[0]["valor"] == "150000.00"
    assert "snapshot_financiero" not in filas[0]


def test_muestra_el_motivo_de_la_devolucion(api_operador, usuario_operador, usuario_admin):
    _solicitud(
        usuario_operador,
        "OC-2",
        estado="DEVUELTA_CORRECCION",
        aprobador=PerfilCRUDService.perfil_de(usuario_admin),
        comentario_devolucion="Falta cotizacion de respaldo",
    )

    fila = api_operador.get(URL).json()[0]

    assert fila["estado_display"] == "Devuelta para corrección"
    assert fila["comentario_devolucion"] == "Falta cotizacion de respaldo"
    assert fila["aprobador_nombre"]


def test_es_solo_lectura_y_el_visor_no_ve_nada(api_operador, api_visor):
    assert api_operador.post(URL, {}, format="json").status_code == 405
    assert api_visor.get(URL).json() == []


def test_requiere_autenticacion(client):
    assert client.get(URL).status_code in (401, 403)


def test_el_centro_de_aprobaciones_sigue_siendo_solo_admin(api_operador):
    assert api_operador.get("/api/v1/dashboard/aprobaciones/resumen/").status_code == 403
