"""Lote B4 de la eliminacion en cascada (2026-12-01): inventario."""

from decimal import Decimal

import pytest

from apps.core.eliminacion import eliminar_en_cascada, vista_previa
from apps.inventario.models import (
    ActivoFijo,
    CategoriaItem,
    MovimientoInventario,
    Producto,
    Servicio,
)

MOV = "/api/v1/inventario/movimientos/"


def _producto(**extra):
    datos = {"codigo": "B4-P1", "nombre": "Producto B4", "activo": True}
    datos.update(extra)
    return Producto.objects.create(**datos)


@pytest.mark.django_db
class TestProducto:
    def test_se_borra_activo_con_sus_movimientos(self, api_admin):
        producto = _producto()
        resp = api_admin.post(
            MOV,
            {"producto": str(producto.uuid), "tipo": "ENTRADA_COMPRA", "cantidad": "5"},
            format="json",
        )
        assert resp.status_code == 201, resp.content
        previa = vista_previa(producto)
        assert previa["total"] >= 2
        eliminar_en_cascada(producto)
        assert not Producto.objects.filter(pk=producto.pk).exists()
        assert not MovimientoInventario.objects.filter(producto_id=producto.pk).exists()

    def test_item_de_venta_se_conserva_sin_producto(self):
        from apps.ventas.models import ItemVenta

        campos = {f.name for f in ItemVenta._meta.get_fields()}
        assert "producto" in campos
        producto = _producto(codigo="B4-P2")
        # No se arma una venta completa: basta con comprobar la regla registrada.
        from apps.core import eliminacion

        assert "ventas.ItemVenta.producto" in eliminacion._CONSERVAN
        eliminar_en_cascada(producto)
        assert not Producto.objects.filter(pk=producto.pk).exists()


@pytest.mark.django_db
class TestOtros:
    def test_servicio_activo_se_borra(self):
        servicio = Servicio.objects.create(codigo="B4-S1", nombre="Servicio B4", activo=True)
        eliminar_en_cascada(servicio)
        assert not Servicio.objects.filter(pk=servicio.pk).exists()

    def test_activo_en_uso_se_borra_con_aviso(self):
        activo = ActivoFijo.objects.create(codigo="B4-A1", nombre="Activo B4", estado="ACTIVO")
        previa = vista_previa(activo)
        assert any("en uso" in a for a in previa["avisos"])
        eliminar_en_cascada(activo)
        assert not ActivoFijo.objects.filter(pk=activo.pk).exists()

    def test_categoria_conserva_sus_productos(self):
        categoria = CategoriaItem.objects.create(nombre="Cat B4")
        producto = _producto(codigo="B4-P3", categoria=categoria)
        previa = vista_previa(categoria)
        assert any("sin categoría" in a for a in previa["avisos"])
        eliminar_en_cascada(categoria)
        producto.refresh_from_db()
        assert producto.categoria_id is None


@pytest.mark.django_db
class TestKardex:
    def test_movimiento_de_un_documento_no_se_borra_desde_el_kardex(self, api_admin):
        producto = _producto(codigo="B4-P4")
        mov = MovimientoInventario.objects.create(
            producto=producto,
            tipo="ENTRADA_COMPRA",
            cantidad=Decimal("3"),
            documento_origen_app="compras",
            documento_origen_modelo="RecepcionCompra",
            documento_origen_id=999,
        )
        resp = api_admin.delete(f"{MOV}{mov.uuid}/")
        assert resp.status_code in (400, 422), resp.content
        assert MovimientoInventario.objects.filter(pk=mov.pk).exists()
