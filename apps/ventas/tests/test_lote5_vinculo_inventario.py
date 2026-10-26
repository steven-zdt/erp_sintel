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


# --- Auditoria ventas #1 (2026-10-24): eliminar una venta vinculada devuelve el stock que ella saco ---


def _eliminar(api, venta):
    return api.delete(f"{VENTAS}{venta.uuid}/eliminar-sincronizada/")


@pytest.mark.django_db
def test_eliminar_devuelve_el_stock_al_mismo_costo(api, cliente):
    producto = _producto("10")
    venta = _venta(api, cliente, producto, cantidad="2")
    factura = _factura(cliente, venta.total_neto)
    assert _vincular(api, venta, factura).status_code == 200
    producto.refresh_from_db()
    assert producto.stock_actual == Decimal("8")

    resp = _eliminar(api, venta)
    assert resp.status_code == 200, resp.content
    assert "devolvio al inventario" in resp.json()["detail"]
    producto.refresh_from_db()
    assert producto.stock_actual == Decimal("10")
    entrada = MovimientoInventario.objects.get(producto=producto, tipo="ENTRADA_DEVOLUCION")
    assert entrada.cantidad == Decimal("2.000") and entrada.costo_unitario == Decimal("500.00")
    assert entrada.origen_referencia.startswith("Reversa venta")
    assert not Venta.objects.filter(uuid=venta.uuid).exists()
    assert Factura._default_manager.filter(uuid=factura.uuid).exists()  # la Factura no se toca


@pytest.mark.django_db
def test_si_la_eliminacion_falla_no_queda_nada_a_medias(api, cliente, monkeypatch):
    from apps.ventas.services import business_service as bs

    producto = _producto("10")
    venta = _venta(api, cliente, producto, cantidad="2")
    assert _vincular(api, venta, _factura(cliente, venta.total_neto)).status_code == 200

    def roto(_venta):
        raise RuntimeError("fallo simulado")

    monkeypatch.setattr(bs.VentaRetencionesService, "eliminar", roto)
    resp = _eliminar(api, venta)
    assert resp.status_code == 500
    producto.refresh_from_db()
    assert producto.stock_actual == Decimal("8")  # la devolucion se deshizo junto con todo lo demas
    assert not MovimientoInventario.objects.filter(
        producto=producto, tipo="ENTRADA_DEVOLUCION"
    ).exists()
    assert Venta.objects.filter(uuid=venta.uuid).exists()


# --- Decision del usuario (auditoria ventas #6, 2026-10-24): OPERADOR crea/edita; borrar es de ADMIN ---


@pytest.mark.django_db
def test_operador_crea_y_edita_ventas_y_resoluciones_pero_no_borra(
    api_operador, api_visor, api_admin, cliente
):
    cuerpo = {
        "cliente": str(cliente.uuid),
        "fecha_emision": str(HOY),
        "items": [
            {
                "descripcion": "Servicio",
                "cantidad": "1",
                "precio_unitario": "1000",
                "porcentaje_iva": "0",
            }
        ],
    }
    assert api_visor.post(VENTAS, cuerpo, format="json").status_code == 403
    creada = api_operador.post(VENTAS, cuerpo, format="json")
    assert creada.status_code == 201, creada.content
    uuid = creada.json()["uuid"]
    editada = api_operador.patch(f"{VENTAS}{uuid}/", {"observaciones": "editada"}, format="json")
    assert editada.status_code == 200, editada.content

    res = {
        "numero_resolucion": "RES-OP-1",
        "prefijo": "OP",
        "tipo": "FE",
        "fecha_resolucion": f"{HOY.year}-01-01",
        "fecha_desde": f"{HOY.year}-01-01",
        "fecha_hasta": f"{HOY.year + 2}-12-31",
        "rango_desde": 1,
        "rango_hasta": 50,
    }
    assert api_visor.post(f"{VENTAS}resoluciones/", res, format="json").status_code == 403
    r = api_operador.post(f"{VENTAS}resoluciones/", res, format="json")
    assert r.status_code == 201, r.content
    ruuid = r.json()["uuid"]
    assert api_operador.delete(f"{VENTAS}resoluciones/{ruuid}/").status_code == 403
    assert api_admin.delete(f"{VENTAS}resoluciones/{ruuid}/").status_code in (200, 204)
    # eliminar-sincronizada tambien es destructiva: el OPERADOR no la ejecuta
    assert api_operador.delete(f"{VENTAS}{uuid}/eliminar-sincronizada/").status_code == 403
