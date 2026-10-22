"""
Lote 5 (decisiones recomendadas) en Ventas:

- V-10: vincular la venta a su factura genera la salida de inventario (SALIDA_VENTA); sin stock
  suficiente el vinculo se rechaza y no queda nada a medias.
- V-11: si el total de la venta no coincide con el de la factura, se vincula pero se advierte.
"""

import datetime as dt
from decimal import Decimal

import pytest

from apps.clientes.models import Cliente
from apps.facturas.models import Factura
from apps.inventario.models import MovimientoInventario, Producto
from apps.inventario.services.business_service import KardexService
from apps.ventas.models import Venta

VENTAS = "/api/v1/ventas/"
HOY = dt.date.today()


@pytest.fixture
def api(client, admin_user, empresa):
    client.force_login(admin_user)
    return client


@pytest.fixture
def cliente(db):
    return Cliente.objects.create(
        tipo_persona="NATURAL",
        tipo_documento="CC",
        numero_documento="800500001",
        razon_social="Cliente L5",
        regimen_tributario="ORDINARIO",
    )


def _producto(stock):
    producto = Producto.objects.create(codigo="L5-P", nombre="Cable", costo_promedio=Decimal("500"))
    if stock:
        KardexService.registrar_movimiento(
            producto_id=producto.id,
            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
            cantidad=Decimal(stock),
            costo_unitario=Decimal("500"),
        )
    return producto


def _venta(api, cliente, producto, cantidad="2"):
    resp = api.post(
        VENTAS,
        data={
            "cliente": str(cliente.uuid),
            "fecha_emision": str(HOY),
            "fecha_vencimiento": str(HOY + dt.timedelta(days=30)),
            "items": [
                {
                    "descripcion": "Cable",
                    "producto_id": str(producto.uuid),
                    "cantidad": cantidad,
                    "precio_unitario": "1000",
                    "porcentaje_iva": "19",
                }
            ],
        },
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    return Venta.objects.get(uuid=resp.json()["uuid"])


def _factura(cliente, total):
    return Factura._default_manager.create(
        numero="L5-F1",
        prefijo="L5",
        consecutivo=1,
        tipo="FE",
        naturaleza="VENTA",
        estado="ACEPTADA",
        fecha_emision=HOY,
        emisor_nit="900123456",
        emisor_razon_social="Empresa",
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        subtotal=total,
        impuestos=0,
        total=total,
        cufe="L5CUFE0000000000000001",
    )


def _vincular(api, venta, factura):
    return api.post(
        f"{VENTAS}{venta.uuid}/vincular-factura/",
        data={"factura_uuid": str(factura.uuid)},
        content_type="application/json",
    )


@pytest.mark.django_db
class TestVinculoGeneraSalida:
    def test_vincular_baja_el_stock(self, api, cliente):
        producto = _producto("10")
        venta = _venta(api, cliente, producto, cantidad="2")
        resp = _vincular(api, venta, _factura(cliente, venta.total_neto))
        assert resp.status_code == 200, resp.content
        producto.refresh_from_db()
        assert producto.stock_actual == Decimal("8")
        assert MovimientoInventario.objects.filter(
            producto=producto, tipo="SALIDA_VENTA", documento_origen_modelo="ItemVenta"
        ).exists()
        assert "advertencias" not in resp.json()

    def test_sin_stock_suficiente_no_vincula(self, api, cliente):
        producto = _producto("1")
        venta = _venta(api, cliente, producto, cantidad="2")
        resp = _vincular(api, venta, _factura(cliente, venta.total_neto))
        assert resp.status_code == 422, resp.content
        assert "inventario" in resp.content.decode().lower()
        venta.refresh_from_db()
        producto.refresh_from_db()
        assert venta.factura_asociada_id is None
        assert producto.stock_actual == Decimal("1")

    def test_total_distinto_advierte_pero_vincula(self, api, cliente):
        producto = _producto("10")
        venta = _venta(api, cliente, producto)
        resp = _vincular(api, venta, _factura(cliente, Decimal("5.00")))
        assert resp.status_code == 200, resp.content
        assert resp.json()["advertencias"]
        venta.refresh_from_db()
        assert venta.factura_asociada_id is not None
