"""
Q-01 (plan_accion_logicanegocio.md): los items de una cotizacion siguen la regla de su cabecera:
solo se crean, editan y borran con la cotizacion en BORRADOR y sin aprobacion pendiente.
"""

from decimal import Decimal

import pytest

from apps.cotizaciones.models import Cotizacion, CotizacionItem

ITEMS = "/api/v1/cotizaciones/items/"


def _cotizacion(estado="BORRADOR", numero="COT-ITEMS-1"):
    cot = Cotizacion.objects.create(
        numero_cotizacion=numero, fecha_vencimiento="2026-12-31", estado=estado
    )
    CotizacionItem.objects.create(
        cotizacion=cot,
        tipo_item="PRODUCTO",
        descripcion="item",
        cantidad=Decimal("2"),
        costo_unitario=Decimal("1000"),
        porcentaje_utilidad=Decimal("0"),
        precio_unitario_venta=Decimal("1000"),
        subtotal_linea=Decimal("2000"),
        orden=1,
    )
    return cot


def _payload(cot, **extra):
    return {
        "cotizacion": cot.id,
        "tipo_item": "PRODUCTO",
        "descripcion": "nuevo",
        "cantidad": "1",
        "costo_unitario": "500",
        "porcentaje_utilidad": "10",
        "orden": 2,
        **extra,
    }


@pytest.mark.django_db
class TestItemsDeCotizacion:
    @pytest.mark.parametrize("estado", ["ENVIADA", "APROBADA", "RECHAZADA", "ARCHIVADA"])
    def test_cotizacion_no_borrador_rechaza_crear_editar_y_borrar(self, api_admin, estado):
        cot = _cotizacion(estado)
        item = cot.items.first()

        crear = api_admin.post(ITEMS, _payload(cot), format="json")
        editar = api_admin.patch(f"{ITEMS}{item.uuid}/", {"cantidad": "99"}, format="json")
        borrar = api_admin.delete(f"{ITEMS}{item.uuid}/")

        assert [r.status_code for r in (crear, editar, borrar)] == [400, 400, 400]
        assert cot.items.count() == 1
        item.refresh_from_db()
        assert item.cantidad == Decimal("2")

    def test_cotizacion_borrador_permite_el_ciclo_y_recalcula(self, api_admin):
        cot = _cotizacion()

        crear = api_admin.post(ITEMS, _payload(cot), format="json")
        assert crear.status_code == 201, crear.content
        cot.refresh_from_db()
        total_con_item = cot.total_con_impuestos
        assert total_con_item > 0

        uuid = crear.json()["uuid"]
        assert (
            api_admin.patch(f"{ITEMS}{uuid}/", {"cantidad": "3"}, format="json").status_code == 200
        )
        assert api_admin.delete(f"{ITEMS}{uuid}/").status_code == 204
        assert cot.items.count() == 1

    def test_aprobacion_pendiente_bloquea_los_items(self, api_admin, monkeypatch):
        from apps.cotizaciones.services.business_service import CotizacionService

        cot = _cotizacion(numero="COT-ITEMS-2")
        item = cot.items.first()
        monkeypatch.setattr(
            CotizacionService, "tiene_aprobacion_pendiente", classmethod(lambda c, i: True)
        )

        editar = api_admin.patch(f"{ITEMS}{item.uuid}/", {"cantidad": "5"}, format="json")
        borrar = api_admin.delete(f"{ITEMS}{item.uuid}/")

        assert (editar.status_code, borrar.status_code) == (400, 400)

    def test_visor_no_escribe_items(self, api_visor):
        cot = _cotizacion(numero="COT-ITEMS-3")
        item = cot.items.first()

        assert api_visor.post(ITEMS, _payload(cot), format="json").status_code == 403
        assert (
            api_visor.patch(f"{ITEMS}{item.uuid}/", {"cantidad": "5"}, format="json").status_code
            == 403
        )
        assert api_visor.delete(f"{ITEMS}{item.uuid}/").status_code == 403

