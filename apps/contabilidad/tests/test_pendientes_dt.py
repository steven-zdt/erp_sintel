"""
Tests del endpoint DataTables MANUAL de Documentos Pendientes de
Contabilizar (piloto DataTables 3.x extendido a Contabilidad, ver
docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md y
DocumentosPendientesViewSet.dt()).

POST /api/v1/contabilidad/pendientes/dt/ -- contrato DataTables {draw,
recordsTotal, recordsFiltered, data}, aislamiento de tenant (DSV), filtro
por columna 0 (tipo_doc) y busqueda global (numero/tercero_nombre). No pasa
por apps/shared/datatable.py::DataTableServer -- la fuente mezcla 4 modelos
de 4 apps en una lista Python (ver docstring de dt()).
"""

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from rest_framework import status

from apps.empresa.models import Empresa
from apps.facturas.models import Factura

User = get_user_model()

DT_URL = "/api/v1/contabilidad/pendientes/dt/"


def _crear_factura_pendiente(empresa, numero, receptor="Cliente Pendiente SAS"):
    # naturaleza=VENTA: _construir_pendientes() usa receptor_razon_social
    # como tercero_nombre en ese caso (es_venta=True) -- ver
    # DocumentosPendientesViewSet._construir_pendientes().
    return Factura.objects.create(
        numero=numero,
        prefijo="FAC",
        consecutivo=1,
        tipo="FE",
        estado="BORRADOR",
        fecha_emision="2026-06-01",
        emisor_nit="900123456",
        emisor_razon_social="Empresa Emisora SAS",
        receptor_nit="800654321",
        receptor_razon_social=receptor,
        subtotal=Decimal("100000.00"),
        impuestos=Decimal("19000.00"),
        total=Decimal("119000.00"),
        naturaleza="VENTA",
    )


def _login_tenant(client, empresa, username):
    emp = Empresa.objects.first()
    user = User.objects.create_user(
        username=username, email=f"{username}@t.com", password="password", rol="ADMIN"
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
def test_pendientes_dt_requiere_autenticacion(client, empresa):
    resp = client.post(
        DT_URL,
        data=_dt_payload(),
        content_type="application/json",
    )
    assert resp.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN)


@pytest.mark.django_db
def test_pendientes_dt_contrato_basico(client, empresa):
    emp = _login_tenant(client, empresa, "user_pend_contrato")
    _crear_factura_pendiente(emp, "FAC-PEND-1")

    resp = client.post(
        DT_URL,
        data=_dt_payload(),
        content_type="application/json",
    )
    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()
    assert set(body.keys()) == {"draw", "recordsTotal", "recordsFiltered", "data"}
    assert body["draw"] == 1
    numeros = [row["numero"] for row in body["data"]]
    assert "FAC-PEND-1" in numeros
    fila = next(r for r in body["data"] if r["numero"] == "FAC-PEND-1")
    assert fila["tipo_doc"] == "FACTURA"
    assert fila["app_label"] == "facturas"


@pytest.mark.django_db
def test_pendientes_dt_busqueda_global(client, empresa):
    emp = _login_tenant(client, empresa, "user_pend_search")
    _crear_factura_pendiente(emp, "FAC-SEARCH-1", receptor="Buscable SAS")
    _crear_factura_pendiente(emp, "FAC-SEARCH-2", receptor="Otro Cliente SAS")

    payload = _dt_payload(search={"value": "Buscable"})
    resp = client.post(
        DT_URL,
        data=payload,
        content_type="application/json",
    )
    assert resp.status_code == status.HTTP_200_OK
    numeros = [row["numero"] for row in resp.json()["data"]]
    assert "FAC-SEARCH-1" in numeros
    assert "FAC-SEARCH-2" not in numeros


@pytest.mark.django_db
def test_pendientes_dt_filtro_tipo_doc(client, empresa):
    emp = _login_tenant(client, empresa, "user_pend_tipo")
    _crear_factura_pendiente(emp, "FAC-TIPO-1")

    payload = _dt_payload(columns=[{"search": {"value": "GASTO"}}])
    resp = client.post(
        DT_URL,
        data=payload,
        content_type="application/json",
    )
    assert resp.status_code == status.HTTP_200_OK
    numeros = [row["numero"] for row in resp.json()["data"]]
    assert "FAC-TIPO-1" not in numeros
