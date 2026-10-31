"""Hallazgo A7 (memoria.md, 2026-10-30): el escenario real que confirmo el hallazgo en vivo --
un ADMIN crea una Cotizacion, la envia a aprobacion y luego la autoaprueba el mismo. Cotizaciones
nunca tuvo ninguna politica de autoaprobacion (a diferencia de Requisiciones/Ordenes de Compra);
la correccion bloquea esto en el motor generico de `apps.approvals`, no aqui."""

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.approvals.models import SolicitudAprobacion
from apps.cotizaciones.tests.test_plantillas_cotizacion import COTIZACIONES, _cuerpo, perfil  # noqa: F401

APROBACIONES = "/api/v1/dashboard/aprobaciones/"


def _otro_admin():
    """La accion `aprobar` exige rol ADMIN -- un segundo ADMIN, no un OPERADOR."""
    user = get_user_model().objects.create_user(
        email="otro-admin-cot@sintel.co", password="x-Clave-123", rol="ADMIN"
    )
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.mark.django_db
def test_quien_solicita_no_puede_aprobar_su_propia_cotizacion(api_admin, perfil):  # noqa: F811
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil), format="json")
    assert r.status_code == 201, r.content
    uuid = r.json()["uuid"]

    r = api_admin.post(f"{COTIZACIONES}{uuid}/solicitar-aprobacion/", {}, format="json")
    assert r.status_code == 200, r.content

    solicitud = SolicitudAprobacion.objects.get(
        tipo_documento=SolicitudAprobacion.TipoDocumento.COTIZACION, objeto_uuid=uuid
    )
    r = api_admin.post(f"{APROBACIONES}{solicitud.uuid}/aprobar/", {}, format="json")
    assert r.status_code == 403, r.content
    assert r.json()["error"] == "autoaprobacion_no_permitida"
    solicitud.refresh_from_db()
    assert solicitud.estado == SolicitudAprobacion.Estado.PENDIENTE


@pytest.mark.django_db
def test_otro_admin_si_puede_aprobar_la_cotizacion(api_admin, perfil, empresa):  # noqa: F811
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil), format="json")
    uuid = r.json()["uuid"]
    api_admin.post(f"{COTIZACIONES}{uuid}/solicitar-aprobacion/", {}, format="json")

    solicitud = SolicitudAprobacion.objects.get(
        tipo_documento=SolicitudAprobacion.TipoDocumento.COTIZACION, objeto_uuid=uuid
    )
    r = _otro_admin().post(f"{APROBACIONES}{solicitud.uuid}/aprobar/", {}, format="json")
    assert r.status_code == 200, r.content
    solicitud.refresh_from_db()
    assert solicitud.estado == SolicitudAprobacion.Estado.APROBADA
