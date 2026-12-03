"""
Regresiones de la pasada de flujos de Inventario:

- I-02: stock minimo, costo de adquisicion, cantidad/costo de movimiento y de historial no admiten
  negativos (stock_minimo -5 se aceptaba).
- I-03: la cantidad de un movimiento conserva sus 3 decimales (el normalizador la redondeaba a 2).
- I-04: no se crean a mano movimientos de traslado; los movimientos de un documento (compra,
  traslado) no se editan ni se borran desde el Kardex.
- I-05: editar/borrar un movimiento no puede dejar el stock negativo.
- I-06: un activo dado de baja/vendido no admite mas movimientos.
- I-07: la ingesta masiva rechaza negativos y, al reingestar, no pisa costo promedio, categoria ni
  unidad cuando la fila no los trae.
"""

from decimal import Decimal

import pytest

from apps.inventario.models import (
    ActivoFijo,
    CategoriaItem,
    MovimientoInventario,
    Producto,
)

INV = "/api/v1/inventario/"
MOV = INV + "movimientos/"


@pytest.fixture
def producto(db):
    return Producto.objects.create(codigo="REG-P1", nombre="Cable", activo=True)


def _mov(api, producto, tipo, cantidad, **extra):
    cuerpo = {"producto": str(producto.uuid), "tipo": tipo, "cantidad": str(cantidad)}
    cuerpo.update(extra)
    return api.post(MOV, cuerpo, format="json")


@pytest.mark.django_db
class TestRangos:
    def test_producto_con_stock_minimo_negativo(self, api_admin):
        resp = api_admin.post(
            INV + "productos/",
            {"codigo": "REG-N", "nombre": "x", "stock_minimo": "-5"},
            format="json",
        )
        assert resp.status_code == 400, resp.content
        assert not Producto.objects.filter(codigo="REG-N").exists()

    def test_activo_con_costo_negativo(self, api_admin):
        resp = api_admin.post(
            INV + "activos/",
            {"codigo": "REG-A", "nombre": "x", "costo_adquisicion": "-1"},
            format="json",
        )
        assert resp.status_code == 400, resp.content

    @pytest.mark.parametrize("cambio", [{"cantidad": "0"}, {"costo_unitario": "-3"}])
    def test_movimiento_fuera_de_rango(self, api_admin, producto, cambio):
        resp = _mov(api_admin, producto, "ENTRADA_COMPRA", cambio.pop("cantidad", 5), **cambio)
        assert resp.status_code in (400, 422), resp.content
        assert not MovimientoInventario.objects.exists()

    def test_cantidad_conserva_tres_decimales(self, api_admin, producto):
        assert _mov(api_admin, producto, "ENTRADA_COMPRA", "10.125").status_code == 201
        producto.refresh_from_db()
        assert producto.stock_actual == Decimal("10.125")
        # 10.126 supera el stock de 10.125: antes se redondeaba a 10.13 / 10.12 sin avisar
        assert _mov(api_admin, producto, "SALIDA_CONSUMO", "10.126").status_code in (400, 422)

    def test_historial_servicio_fuera_de_rango(self, api_admin):
        from apps.inventario.models import Servicio

        srv = Servicio.objects.create(codigo="REG-S", nombre="s")
        for cambio in ({"cantidad": "0"}, {"valor_cobrado": "-1"}):
            resp = api_admin.post(
                INV + "historial-servicios/",
                {"servicio": str(srv.uuid), "cantidad": "1", "valor_cobrado": "10", **cambio},
                format="json",
            )
            assert resp.status_code == 400, resp.content


@pytest.mark.django_db
class TestKardex:
    def test_no_se_crea_movimiento_de_traslado_a_mano(self, api_admin, producto):
        resp = _mov(api_admin, producto, "TRASLADO_SALIDA", 1)
        assert resp.status_code in (400, 422), resp.content
        assert not MovimientoInventario.objects.exists()

    def test_movimiento_de_documento_no_se_edita_ni_borra(self, api_admin, producto):
        mov = MovimientoInventario.objects.create(
            producto=producto,
            tipo="ENTRADA_COMPRA",
            cantidad=10,
            documento_origen_app="compras",
            documento_origen_modelo="RecepcionCompraItem",
            documento_origen_id=99,
        )
        assert api_admin.patch(
            f"{MOV}{mov.uuid}/", {"cantidad": "5"}, format="json"
        ).status_code in (
            400,
            422,
        )
        assert api_admin.delete(f"{MOV}{mov.uuid}/").status_code in (400, 422)
        assert MovimientoInventario.objects.filter(pk=mov.pk).exists()

    def test_bajar_o_borrar_entrada_consumida_no_deja_stock_negativo(self, api_admin, producto):
        ent = _mov(api_admin, producto, "ENTRADA_COMPRA", 10).json()["id"]
        assert _mov(api_admin, producto, "SALIDA_CONSUMO", 10).status_code == 201
        assert api_admin.patch(f"{MOV}{ent}/", {"cantidad": "3"}, format="json").status_code in (
            400,
            422,
        )
        assert api_admin.patch(
            f"{MOV}{ent}/", {"tipo": "SALIDA_VENTA"}, format="json"
        ).status_code in (400, 422)
        producto.refresh_from_db()
        assert producto.stock_actual == Decimal("0")
        assert MovimientoInventario.objects.get(uuid=ent).cantidad == Decimal("10")
        # Borrar la entrada si se permite (decision del usuario 2026-11-30): avisa del stock negativo.
        resp = api_admin.delete(f"{MOV}{ent}/")
        assert resp.status_code == 200, resp.content
        assert any("negativa" in a for a in resp.json()["avisos"])
        producto.refresh_from_db()
        assert producto.stock_actual == Decimal("-10")

    def test_activo_dado_de_baja_no_admite_movimientos(self, api_admin):
        activo = ActivoFijo.objects.create(codigo="REG-A2", nombre="a", estado="BAJA")
        resp = api_admin.post(
            MOV,
            {
                "activo_fijo": str(activo.uuid),
                "tipo": "TRASLADO_MANTENIMIENTO",
                "cantidad": "1",
            },
            format="json",
        )
        assert resp.status_code in (400, 422), resp.content


@pytest.mark.django_db
class TestIngestaMasiva:
    ING = INV + "productos/ingesta-masiva/"

    def test_precio_negativo_rechaza_la_carga(self, api_admin):
        resp = api_admin.post(
            self.ING,
            {"items": [{"codigo": "REG-I", "nombre": "x", "precio_venta": "-1"}]},
            format="json",
        )
        assert resp.status_code == 400, resp.content
        assert not Producto.objects.filter(codigo="REG-I").exists()

    def test_reingesta_no_pisa_costo_categoria_ni_unidad(self, api_admin):
        cat = CategoriaItem.objects.create(nombre="Cables", aplicacion="PRODUCTO")
        Producto.objects.create(
            codigo="REG-I2",
            nombre="Viejo",
            categoria=cat,
            unidad="MT",
            costo_promedio=Decimal("1234.00"),
            precio_venta=Decimal("10"),
        )
        resp = api_admin.post(
            self.ING,
            {"items": [{"codigo": "REG-I2", "nombre": "Nuevo", "precio_venta": "99"}]},
            format="json",
        )
        assert resp.status_code == 200, resp.content
        p = Producto.objects.get(codigo="REG-I2")
        assert p.nombre == "Nuevo"
        assert p.precio_venta == Decimal("99")
        assert p.costo_promedio == Decimal("1234.00")
        assert p.categoria_id == cat.id
        assert p.unidad == "MT"
        assert not CategoriaItem.objects.filter(nombre="General").exists()
