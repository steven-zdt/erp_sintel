"""La fila de Cartera nace con el mismo vencimiento que muestra la lista: el de la factura o emision + plazo."""

from datetime import date, datetime, timedelta
from decimal import Decimal

from django.utils import timezone

from apps.clientes.models import Cliente
from apps.clientes.services.business_service import CarteraBusinessService
from apps.facturas.models import Factura
from tests.base import SintelTestCase


class VencimientoCarteraPlazoTests(SintelTestCase):
    def _factura(self, cliente, numero, vence=None):
        return Factura.objects.create(
            numero=numero,
            consecutivo=int(numero[3:]),
            naturaleza="VENTA",
            tipo="FE",
            emisor_nit=self.empresa.nit,
            receptor_nit=cliente.numero_documento,
            receptor_razon_social=cliente.razon_social,
            cliente_uuid=cliente.uuid,
            fecha_emision=timezone.make_aware(datetime(2026, 10, 15, 10, 0)),
            payment_due_date=vence,
            subtotal=Decimal("100"),
            total=Decimal("100"),
        )

    def setUp(self):
        super().setUp()
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900860947",
            razon_social="Focus Plazo SAS",
            regimen_tributario="ORDINARIO",
            dias_credito=30,
        )

    def test_sin_fecha_en_la_factura_vence_con_el_plazo_del_cliente(self):
        f = self._factura(self.cliente, "FST393")
        c = CarteraBusinessService.resolver_cartera(str(f.uuid))
        assert c.fecha_vencimiento == date(2026, 10, 15) + timedelta(days=30)

    def test_la_fecha_de_la_factura_manda(self):
        f = self._factura(self.cliente, "FST394", vence=date(2026, 10, 20))
        c = CarteraBusinessService.resolver_cartera(str(f.uuid))
        assert c.fecha_vencimiento == date(2026, 10, 20)

    def test_el_abono_desde_bancos_tambien_usa_el_plazo(self):
        f = self._factura(self.cliente, "FST395")
        c = CarteraBusinessService.registrar_abono_desde_conciliacion_bancaria(
            f.uuid, "10", fecha=date(2026, 11, 1)
        )
        assert c.fecha_vencimiento == date(2026, 11, 14)
