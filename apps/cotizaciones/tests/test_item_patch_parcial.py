"""
T-02 (plan_accion_logicanegocio.md): un PATCH parcial de un item de cotizacion no reinicia su precio,
su subtotal ni el total de la cotizacion (antes cambiar solo la descripcion los dejaba en 0).
"""

from decimal import Decimal

import pytest

from apps.cotizaciones.models import Cotizacion, CotizacionItem

ITEMS = "/api/v1/cotizaciones/items/"


@pytest.mark.django_db
class TestItemPatchParcial:
    def _item(self):
        cot = Cotizacion.objects.create(
            numero_cotizacion="COT-PP-1", fecha_vencimiento="2026-12-31"
        )
        item = CotizacionItem.objects.create(
            cotizacion=cot,
            tipo_item="PRODUCTO",
            descripcion="original",
            cantidad=Decimal("10"),
            costo_unitario=Decimal("1000"),
            porcentaje_utilidad=Decimal("10"),
            precio_unitario_venta=Decimal("1100"),
            subtotal_linea=Decimal("11000"),
            orden=1,
        )
        return cot, item

    def test_cambiar_la_descripcion_conserva_precio_y_subtotal(self, api_admin):
        cot, item = self._item()

        resp = api_admin.patch(f"{ITEMS}{item.uuid}/", {"descripcion": "nueva"}, format="json")

        assert resp.status_code == 200, resp.content
        item.refresh_from_db()
        cot.refresh_from_db()
        assert item.descripcion == "nueva"
        assert item.precio_unitario_venta == Decimal("1100.00")
        assert item.subtotal_linea == Decimal("11000.00")
        assert cot.total_con_impuestos > 0

    def test_cambiar_la_cantidad_recalcula_con_el_resto_conservado(self, api_admin):
        _, item = self._item()

        resp = api_admin.patch(f"{ITEMS}{item.uuid}/", {"cantidad": "20"}, format="json")

        assert resp.status_code == 200, resp.content
        item.refresh_from_db()
        assert item.precio_unitario_venta == Decimal("1100.00")
        assert item.subtotal_linea == Decimal("22000.00")
