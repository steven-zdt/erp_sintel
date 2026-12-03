"""
Regresiones del Lote 2 de plan_accion_logicanegocio.md:

- F-01: los items de una factura son datos del XML UBL: solo se edita la vinculacion con inventario
  (item_inventario_*) y solo se borran en una factura en BORRADOR (recalculando sus totales).
- Eliminar una nota credito (decision 2026-11-30): tambien contabilizada o de un mes cerrado, solo ADMIN.
"""

import datetime as dt
from decimal import Decimal

import pytest

from apps.contabilidad.models import AsientoContable, PeriodoContable
from apps.facturas.models import Factura, ItemFactura, NotaCredito

ITEMS = "/api/v1/facturas/items-factura/"
NOTAS = "/api/v1/facturas/notas-credito/"


def _factura(estado, numero="SONDA-1", cufe=None):
    return Factura.objects.create(
        numero=numero,
        prefijo="FE",
        consecutivo=1,
        tipo="FE",
        naturaleza=Factura.Naturaleza.VENTA,
        estado=estado,
        fecha_emision="2026-06-25",
        emisor_nit="900123456",
        emisor_razon_social="E",
        receptor_nit="800654321",
        receptor_razon_social="R",
        subtotal=Decimal("200000"),
        impuestos=Decimal("38000"),
        total=Decimal("238000"),
        cufe=cufe,
    )


def _items(factura):
    return [
        ItemFactura.objects.create(
            factura=factura,
            descripcion=f"item {i}",
            cantidad=Decimal("1"),
            valor_unitario=Decimal("100000"),
            porcentaje_iva=Decimal("19"),
            orden=i,
        )
        for i in (1, 2)
    ]


@pytest.mark.django_db
class TestItemsFactura:
    def test_patch_de_montos_se_rechaza_en_factura_aceptada(self, api_admin):
        factura = _factura(Factura.Estado.ACEPTADA, cufe="cufe-1")
        item = _items(factura)[0]

        resp = api_admin.patch(
            f"{ITEMS}{item.uuid}/", {"cantidad": "10", "valor_unitario": "1"}, format="json"
        )

        assert resp.status_code == 400, resp.content
        item.refresh_from_db()
        assert (item.cantidad, item.valor_unitario) == (Decimal("1"), Decimal("100000"))

    @pytest.mark.parametrize("estado", [Factura.Estado.BORRADOR, Factura.Estado.ACEPTADA])
    def test_la_vinculacion_con_inventario_sigue_permitida(self, api_admin, estado):
        factura = _factura(estado, cufe="cufe-2" if estado == Factura.Estado.ACEPTADA else None)
        item = _items(factura)[0]

        resp = api_admin.patch(
            f"{ITEMS}{item.uuid}/", {"item_inventario_codigo": "PROD-1"}, format="json"
        )

        assert resp.status_code == 200, resp.content
        item.refresh_from_db()
        assert item.item_inventario_codigo == "PROD-1"

    def test_delete_de_item_en_factura_aceptada_se_rechaza(self, api_admin):
        factura = _factura(Factura.Estado.ACEPTADA, cufe="cufe-3")
        item = _items(factura)[0]

        resp = api_admin.delete(f"{ITEMS}{item.uuid}/")

        assert 400 <= resp.status_code < 500, resp.content
        assert ItemFactura.objects.filter(pk=item.pk).exists()

    def test_delete_de_item_en_borrador_recalcula_los_totales(self, api_admin):
        factura = _factura(Factura.Estado.BORRADOR)
        item = _items(factura)[0]

        resp = api_admin.delete(f"{ITEMS}{item.uuid}/")

        assert resp.status_code == 204, resp.content
        factura.refresh_from_db()
        assert factura.subtotal == Decimal("100000.00")
        assert factura.impuestos == Decimal("19000.00")
        assert factura.total == Decimal("119000.00")

    def test_visor_no_edita_ni_borra_items(self, api_visor):
        factura = _factura(Factura.Estado.BORRADOR)
        item = _items(factura)[0]

        assert (
            api_visor.patch(
                f"{ITEMS}{item.uuid}/", {"item_inventario_codigo": "X"}, format="json"
            ).status_code
            == 403
        )
        assert api_visor.delete(f"{ITEMS}{item.uuid}/").status_code == 403


@pytest.mark.django_db
class TestEliminarNotaCredito:
    def _nota(self, numero="NC-1", fecha=None):
        factura = _factura(Factura.Estado.ACEPTADA, numero=f"F-{numero}", cufe=f"cufe-{numero}")
        return NotaCredito.objects.create(
            factura=factura,
            numero=numero,
            cude=f"cude-{numero}",
            subtotal=Decimal("100000"),
            impuestos=Decimal("19000"),
            total=Decimal("119000"),
            **({"fecha_emision": fecha} if fecha else {}),
        )

    def test_nota_sin_contabilizar_se_elimina(self, api_admin):
        nota = self._nota()

        resp = api_admin.delete(f"{NOTAS}{nota.uuid}/")

        assert resp.status_code == 200, resp.content
        assert not NotaCredito.objects.filter(pk=nota.pk).exists()

    def test_nota_contabilizada_se_elimina_con_su_asiento(self, api_admin):
        nota = self._nota()
        asiento = AsientoContable.objects.create(
            numero="ASI-NC-1",
            fecha=dt.date(2026, 6, 25),
            descripcion="nc",
            estado="APROBADO",
            documento_origen_app="facturas",
            documento_origen_modelo="NotaCredito",
            documento_origen_id=nota.id,
        )

        resp = api_admin.delete(f"{NOTAS}{nota.uuid}/")

        assert resp.status_code == 200, resp.content
        assert not NotaCredito.objects.filter(pk=nota.pk).exists()
        assert not AsientoContable.objects.filter(pk=asiento.pk).exists()

    def test_nota_de_un_mes_cerrado_tambien_se_elimina(self, api_admin):
        PeriodoContable.objects.create(
            periodo="2026-06",
            fecha_inicio=dt.date(2026, 6, 1),
            fecha_fin=dt.date(2026, 6, 30),
            estado="CERRADO",
        )
        nota = self._nota(numero="NC-2", fecha=dt.datetime(2026, 6, 25, 10, 0, tzinfo=dt.UTC))

        resp = api_admin.delete(f"{NOTAS}{nota.uuid}/")

        assert resp.status_code == 200, resp.content
        assert not NotaCredito.objects.filter(pk=nota.pk).exists()

    def test_visor_no_elimina_notas(self, api_visor):
        nota = self._nota(numero="NC-3")

        assert api_visor.delete(f"{NOTAS}{nota.uuid}/").status_code == 403
