"""Hallazgo S4 (memoria.md): el Reporting Hub (services/reporting) exigia solo estar
autenticado -- VISOR podia consultar y exportar cualquier dataset. Decision del usuario
(2026-10-30): VISOR no accede a nada aqui, mismo criterio que DIAN ("son cifras contables").
ADMIN/OPERADOR tienen acceso completo (el Reporting Hub es de solo lectura por naturaleza)."""

import pytest
from rest_framework import status

pytestmark = pytest.mark.django_db

CATALOGO = "/api/v1/reporting/"
QUERY = "/api/v1/reporting/query/"


def test_visor_no_puede_ver_el_catalogo(api_visor):
    r = api_visor.get(CATALOGO)
    assert r.status_code == status.HTTP_403_FORBIDDEN


def test_visor_no_puede_consultar(api_visor):
    r = api_visor.post(QUERY, {"dataset_id": "ventas.resumen"}, format="json")
    assert r.status_code == status.HTTP_403_FORBIDDEN


def test_admin_si_puede_ver_el_catalogo(api_admin):
    r = api_admin.get(CATALOGO)
    assert r.status_code == status.HTTP_200_OK


def test_operador_si_puede_ver_el_catalogo(api_operador):
    r = api_operador.get(CATALOGO)
    assert r.status_code == status.HTTP_200_OK


def test_anonimo_no_puede_ver_el_catalogo(client):
    r = client.get(CATALOGO)
    assert r.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN)
