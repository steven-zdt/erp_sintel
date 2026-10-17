"""
Tests del endpoint DataTables server-side de Ventas (piloto DataTables 3.x +
ColumnControl, ver docs/ux/TABLES_FORMS_RELEASE_GATE.md y
apps/shared/datatable.py).

POST /api/v1/ventas/dt/ -- contrato DataTables {draw, recordsTotal,
recordsFiltered, data}, aislamiento de tenant (DSV), whitelist de
orden/filtro por columna.
"""

import pytest
from django.contrib.auth import get_user_model
from rest_framework import status

from apps.clientes.models import Cliente
from apps.empresa.models import Empresa
from apps.ventas.models import Venta

User = get_user_model()

DT_URL = "/api/v1/ventas/dt/"


def _crear_cliente(numero_documento, razon_social):
    return Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento=numero_documento,
        razon_social=razon_social,
        regimen_tributario="ORDINARIO",
    )


def _login_tenant(client, username):
    emp = Empresa.objects.first()
    user = User.objects.create_user(
        username=username, email=f"{username}@t.com", password="password"
    )
    client.force_login(user)
    return emp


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


@pytest.mark.django_db
def test_venta_dt_requiere_autenticacion(client, tenant1):
    resp = client.post(
        DT_URL,
        data=_dt_payload(),
        content_type="application/json",
    )
    assert resp.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN)


@pytest.mark.django_db
def test_venta_dt_contrato_basico(client, tenant1):
    _login_tenant(client, "user_dt_contrato")
    cliente = _crear_cliente("9001", "Cliente Contrato SAS")
    Venta.objects.create(
        cliente=cliente,
        fecha_emision="2026-06-01",
        numero_factura="DT-CONTRATO-1",
        subtotal="100.00",
        total_neto="100.00",
    )

    resp = client.post(
        DT_URL,
        data=_dt_payload(),
        content_type="application/json",
    )
    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()
    assert set(body.keys()) == {"draw", "recordsTotal", "recordsFiltered", "data"}
    assert body["draw"] == 1
    assert body["recordsTotal"] >= 1
    assert any(
        row["numero_factura"] == "DT-CONTRATO-1" or row.get("factura_numero") == "DT-CONTRATO-1"
        for row in body["data"]
    )


@pytest.mark.django_db
def test_venta_dt_filtro_columna_estado_exact(client, tenant1):
    _login_tenant(client, "user_dt_estado")
    cliente = _crear_cliente("9201", "Cliente Estado SAS")
    Venta.objects.create(
        cliente=cliente,
        fecha_emision="2026-06-01",
        numero_factura="DT-BORRADOR",
        subtotal="10.00",
        total_neto="10.00",
        estado=Venta.Estado.BORRADOR,
    )
    Venta.objects.create(
        cliente=cliente,
        fecha_emision="2026-06-01",
        numero_factura="DT-ANULADA",
        subtotal="10.00",
        total_neto="10.00",
        estado=Venta.Estado.ANULADA,
    )

    payload = _dt_payload(
        columns=[
            {},
            {},
            {"search": {"value": "ANULADA"}},
            {},
            {},
        ]
    )
    resp = client.post(
        DT_URL,
        data=payload,
        content_type="application/json",
    )
    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()
    numeros = [row["numero_factura"] for row in body["data"]]
    assert "DT-ANULADA" in numeros
    assert "DT-BORRADOR" not in numeros
    assert body["recordsFiltered"] == 1


@pytest.mark.django_db
def test_venta_dt_filtro_columna_numero_factura_icontains(client, tenant1):
    _login_tenant(client, "user_dt_numfact")
    cliente = _crear_cliente("9601", "Cliente NumFactura SAS")
    Venta.objects.create(
        cliente=cliente,
        fecha_emision="2026-06-01",
        numero_factura="FST-9001",
        subtotal="10.00",
        total_neto="10.00",
    )
    Venta.objects.create(
        cliente=cliente,
        fecha_emision="2026-06-01",
        numero_factura="OTRO-1234",
        subtotal="10.00",
        total_neto="10.00",
    )

    payload = _dt_payload(
        columns=[
            {},
            {},
            {},
            {"search": {"value": "FST-9"}},
        ]
    )
    resp = client.post(
        DT_URL,
        data=payload,
        content_type="application/json",
    )
    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()
    numeros = [row["numero_factura"] for row in body["data"]]
    assert "FST-9001" in numeros
    assert "OTRO-1234" not in numeros
    assert body["recordsFiltered"] == 1


@pytest.mark.django_db
def test_venta_dt_filtro_columna_numero_range(client, tenant1):
    _login_tenant(client, "user_dt_range")
    cliente = _crear_cliente("9301", "Cliente Range SAS")
    Venta.objects.create(
        cliente=cliente,
        fecha_emision="2026-06-01",
        numero_factura="DT-BARATA",
        subtotal="50.00",
        total_neto="50.00",
    )
    Venta.objects.create(
        cliente=cliente,
        fecha_emision="2026-06-01",
        numero_factura="DT-CARA",
        subtotal="5000.00",
        total_neto="5000.00",
    )

    payload = _dt_payload(
        columns=[
            {},
            {},
            {},
            {},
            {"search": {"value": "1000~"}},
        ]
    )
    resp = client.post(
        DT_URL,
        data=payload,
        content_type="application/json",
    )
    assert resp.status_code == status.HTTP_200_OK
    numeros = [row["numero_factura"] for row in resp.json()["data"]]
    assert "DT-CARA" in numeros
    assert "DT-BARATA" not in numeros


@pytest.mark.django_db
def test_venta_dt_whitelist_columna_y_orden_no_declarados(client, tenant1):
    _login_tenant(client, "user_dt_whitelist")
    cliente = _crear_cliente("9401", "Cliente Whitelist SAS")
    Venta.objects.create(
        cliente=cliente,
        fecha_emision="2026-06-01",
        numero_factura="DT-WL",
        subtotal="10.00",
        total_neto="10.00",
    )

    payload = _dt_payload(
        order=[{"column": 99, "dir": "asc"}],
        columns=[{"search": {"value": "x"}}] * 3
        + [{}, {"search": {"value": "y"}}]
        + [{"search": {"value": "z"}}] * 10,
    )
    resp = client.post(
        DT_URL,
        data=payload,
        content_type="application/json",
    )
    # No debe romper (500) ni filtrar por columnas no declaradas (indice 0 es
    # "cliente__razon_social" con ICONTAINS real -- "x" no matchea nada, es el
    # comportamiento esperado de un filtro DECLARADO; el punto de este test es
    # que columnas fuera de rango (>=5, "acciones" en adelante) y el orden por
    # columna 99 no rompan).
    assert resp.status_code == status.HTTP_200_OK


@pytest.mark.django_db
def test_venta_dt_busqueda_global(client, tenant1):
    _login_tenant(client, "user_dt_search")
    cliente = _crear_cliente("9501", "Cliente Buscable SAS")
    Venta.objects.create(
        cliente=cliente,
        fecha_emision="2026-06-01",
        numero_factura="DT-SEARCH-1",
        subtotal="10.00",
        total_neto="10.00",
    )
    otro_cliente = _crear_cliente("9502", "Otro Cliente SAS")
    Venta.objects.create(
        cliente=otro_cliente,
        fecha_emision="2026-06-01",
        numero_factura="DT-SEARCH-2",
        subtotal="10.00",
        total_neto="10.00",
    )

    payload = _dt_payload(search={"value": "Buscable"})
    resp = client.post(
        DT_URL,
        data=payload,
        content_type="application/json",
    )
    assert resp.status_code == status.HTTP_200_OK
    numeros = [row["numero_factura"] for row in resp.json()["data"]]
    assert "DT-SEARCH-1" in numeros
    assert "DT-SEARCH-2" not in numeros
