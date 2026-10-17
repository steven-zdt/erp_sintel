"""
Test del Directorio de Proveedores, migrado a DataTables (ver
docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md, patron extendido aqui) --
POST /api/v1/proveedores/dt/ (ProveedorViewSet.dt()).

Verifica:
1. El endpoint responde 200 tras login por sesion, con el contrato DataTables.
2. cuentas_pagar_resumen usa ProveedorSelector.get_cuentas_pagar_resumen
   (misma logica que ProveedorViewSet.list() en la API DRF, via
   serializer_context) — un proveedor sin facturas de compra muestra
   cuentas_pagar_resumen.total_count == 0.
3. La busqueda global por razon_social/numero_documento filtra la grilla.
"""

import pytest
from django.contrib.auth import get_user_model

from apps.proveedores.models import Proveedor

User = get_user_model()

DT_URL = "/api/v1/proveedores/dt/"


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


@pytest.fixture
def _dos_proveedores(empresa):
    Proveedor.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="800111222",
        razon_social="Proveedor Alfa SAS",
        regimen_tributario="ORDINARIO",
        activo=True,
    )
    Proveedor.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="800333444",
        razon_social="Proveedor Beta SAS",
        regimen_tributario="ORDINARIO",
        activo=False,
    )
    return empresa


@pytest.fixture
def _admin_proveedores(empresa, _dos_proveedores):
    return User.objects.create(
        username="admin_prov", email="admin_prov@example.com", rol="ADMIN"
    )


@pytest.mark.django_db
def test_dt_proveedores_contrato_y_cartera_vacia(client, empresa, _admin_proveedores):
    client.force_login(_admin_proveedores)

    resp = client.post(
        DT_URL,
        data=_dt_payload(),
        content_type="application/json",
    )
    assert resp.status_code == 200, f"Status inesperado: {resp.status_code}: {resp.content[:500]}"
    body = resp.json()
    nombres = [row["razon_social"] for row in body["data"]]
    assert "Proveedor Alfa SAS" in nombres
    assert "Proveedor Beta SAS" in nombres
    for row in body["data"]:
        assert row["cuentas_pagar_resumen"]["total_count"] == 0


@pytest.mark.django_db
def test_dt_proveedores_busqueda_global(client, empresa, _admin_proveedores):
    client.force_login(_admin_proveedores)

    resp = client.post(
        DT_URL,
        data=_dt_payload(search={"value": "Alfa"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    nombres = [row["razon_social"] for row in resp.json()["data"]]
    assert "Proveedor Alfa SAS" in nombres
    assert "Proveedor Beta SAS" not in nombres
