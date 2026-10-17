"""
Tests del endpoint DataTables server-side de Cotizaciones (piloto
DataTables 3.x extendido a Cotizaciones, ver
docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md).

POST /api/v1/cotizaciones/dt/ -- contrato DataTables {draw, recordsTotal,
recordsFiltered, data}, filtro por columna (estado EXACT) y busqueda
global (numero_cotizacion/codigo_unico/cliente). Fixtures: `factory_empresa()`
(empresa + superusuario admin@test.local), APIClient + force_authenticate.
"""

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.cotizaciones.models import Cotizacion

User = get_user_model()

DT_URL = "/api/v1/cotizaciones/dt/"


def _dt_payload(**overrides):
    payload = {
        "draw": 1,
        "start": 0,
        "length": 10,
        "search": {"value": ""},
        "order": [],
        "columns": [],
    }
    payload.update(overrides)
    return payload


def _api_client_autenticado(empresa, user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.mark.django_db
def test_cotizacion_dt_requiere_autenticacion(empresa):
    client = APIClient()
    resp = client.post(DT_URL, data=_dt_payload(), format="json")
    assert resp.status_code in (401, 403)


@pytest.mark.django_db
def test_cotizacion_dt_contrato_basico(empresa, factory_empresa):
    empresa = factory_empresa()
    Cotizacion.objects.create(
        numero_cotizacion="COT-DT-1",
        fecha_vencimiento="2026-12-31",
        estado="BORRADOR",
        total_con_impuestos="1000.00",
    )
    user = User.objects.get(email="admin@test.local")

    client = _api_client_autenticado(empresa, user)
    resp = client.post(DT_URL, data=_dt_payload(), format="json")
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert set(body.keys()) == {"draw", "recordsTotal", "recordsFiltered", "data"}
    numeros = [row["numero_cotizacion"] for row in body["data"]]
    assert "COT-DT-1" in numeros


@pytest.mark.django_db
def test_cotizacion_dt_filtro_columna_estado_exact(empresa, factory_empresa):
    """
    Regresion cubierta por el fix de apps/core/datatable.py
    (_coerce_exact_value) -- un <select value="ACEPTADA"> (choice
    CharField, no booleano) debe seguir funcionando tal cual.
    """
    empresa = factory_empresa()
    Cotizacion.objects.create(
        numero_cotizacion="COT-BORRADOR",
        fecha_vencimiento="2026-12-31",
        estado="BORRADOR",
        total_con_impuestos="1000.00",
    )
    Cotizacion.objects.create(
        numero_cotizacion="COT-ACEPTADA",
        fecha_vencimiento="2026-12-31",
        estado="ACEPTADA",
        total_con_impuestos="2000.00",
    )
    user = User.objects.get(email="admin@test.local")

    client = _api_client_autenticado(empresa, user)
    payload = _dt_payload(columns=[{}, {}, {}, {}, {"search": {"value": "ACEPTADA"}}])
    resp = client.post(DT_URL, data=payload, format="json")
    assert resp.status_code == 200, resp.content
    numeros = [row["numero_cotizacion"] for row in resp.json()["data"]]
    assert "COT-ACEPTADA" in numeros
    assert "COT-BORRADOR" not in numeros


@pytest.mark.django_db
def test_cotizacion_dt_busqueda_global(empresa, factory_empresa):
    empresa = factory_empresa()
    Cotizacion.objects.create(
        numero_cotizacion="COT-SEARCH-UNICA",
        fecha_vencimiento="2026-12-31",
        estado="BORRADOR",
        total_con_impuestos="1000.00",
    )
    Cotizacion.objects.create(
        numero_cotizacion="COT-OTRA",
        fecha_vencimiento="2026-12-31",
        estado="BORRADOR",
        total_con_impuestos="1000.00",
    )
    user = User.objects.get(email="admin@test.local")

    client = _api_client_autenticado(empresa, user)
    payload = _dt_payload(search={"value": "SEARCH-UNICA"})
    resp = client.post(DT_URL, data=payload, format="json")
    assert resp.status_code == 200, resp.content
    numeros = [row["numero_cotizacion"] for row in resp.json()["data"]]
    assert "COT-SEARCH-UNICA" in numeros
    assert "COT-OTRA" not in numeros
