"""El listado de items de factura acepta el UUID publico de la factura (antes: 500 por ValueError)."""

from decimal import Decimal

import pytest

from apps.facturas.models import Factura, ItemFactura

pytestmark = pytest.mark.django_db

URL = "/api/v1/facturas/items-factura/"


@pytest.fixture
def factura():
    f = Factura.objects.create(
        numero="UI-ITM",
        prefijo="UI",
        consecutivo=1,
        tipo="FE",
        naturaleza="VENTA",
        estado="ACEPTADA",
        fecha_emision="2026-10-01",
        emisor_nit="1",
        emisor_razon_social="A",
        receptor_nit="2",
        receptor_razon_social="B",
        subtotal=Decimal("1"),
        impuestos=Decimal("0"),
        total=Decimal("1"),
    )
    ItemFactura.objects.create(
        factura=f,
        linea_id="1",
        codigo="X",
        descripcion="Item",
        cantidad=Decimal("1"),
        valor_unitario=Decimal("1"),
        subtotal=Decimal("1"),
        total=Decimal("1"),
        orden=1,
    )
    return f


def _n(resp):
    assert resp.status_code == 200, resp.content
    data = resp.json()
    return len(data["results"] if isinstance(data, dict) else data)


def test_filtra_por_uuid_y_por_id(api_admin, factura):
    assert _n(api_admin.get(URL, {"factura": str(factura.uuid)})) == 1
    assert _n(api_admin.get(URL, {"factura": factura.id})) == 1


def test_un_valor_invalido_no_revienta(api_admin, factura):
    assert _n(api_admin.get(URL, {"factura": "no-es-un-uuid"})) == 0
