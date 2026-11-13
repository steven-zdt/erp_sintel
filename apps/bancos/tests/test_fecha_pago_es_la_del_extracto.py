"""Bancos es el unico dueno de la fecha efectiva del pago: la del movimiento del extracto (2026-11-12)."""

from datetime import date
from decimal import Decimal

from apps.bancos.models import CuentaBancaria, ExtractoBancario, TransaccionBancaria
from apps.bancos.services.crud_service import MovimientoBancarioAplicacionCRUDService as Apl
from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.facturas.models import Factura
from tests.base import SintelTestCase


class FechaPagoExtractoTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        cuenta = CuentaBancaria.objects.create(
            nombre="P", banco="BANCOLOMBIA", tipo="AHORROS", numero="FP-1"
        )
        ext = ExtractoBancario.objects.create(cuenta=cuenta, mes=10, anio=2026)
        cli = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900111222",
            razon_social="Cliente Fecha",
            regimen_tributario="ORDINARIO",
        )
        self.factura = Factura.objects.create(
            numero="FFP1",
            consecutivo=1,
            naturaleza="VENTA",
            tipo="FE",
            emisor_nit=self.empresa.nit,
            receptor_nit=cli.numero_documento,
            cliente_uuid=cli.uuid,
            fecha_emision="2026-09-01T00:00:00Z",
            subtotal=Decimal("1000"),
            total=Decimal("1000"),
        )
        Cartera.objects.create(
            cliente=cli,
            numero_factura="FFP1",
            factura_uuid=self.factura.uuid,
            fecha_emision=date(2026, 9, 1),
            fecha_vencimiento=date(2026, 10, 1),
            valor_total=Decimal("1000"),
        )
        self.tx = TransaccionBancaria.objects.create(
            extracto=ext,
            fecha=date(2026, 10, 1),
            descripcion="PAGO",
            valor=Decimal("1000"),
            saldo=0,
        )

    def _aplicar(self, monto, **extra):
        return Apl.crear_aplicacion(
            self.tx,
            {
                "tipo_referencia": "FACTURA_VENTA",
                "referencia_uuid": self.factura.uuid,
                "monto_aplicado": Decimal(monto),
                **extra,
            },
        )

    def test_sin_fecha_la_aplicacion_y_el_pago_llevan_la_del_movimiento(self):
        a = self._aplicar("400")
        assert a.fecha_aplicacion == date(2026, 10, 1)
        assert PagoCliente.objects.get().fecha == date(2026, 10, 1)

    def test_aunque_se_aplique_otro_dia_el_pago_es_del_dia_del_extracto(self):
        self._aplicar("400", fecha_aplicacion=date(2026, 11, 12))
        assert PagoCliente.objects.get().fecha == date(2026, 10, 1)
