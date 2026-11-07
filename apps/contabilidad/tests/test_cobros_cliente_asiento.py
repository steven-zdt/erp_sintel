"""G6-02: cada cobro/reverso de una factura de venta es un PagoCliente que Contabilidad lee y cancela
contra el banco (Recibo de Caja)."""

from datetime import date, timedelta
from decimal import Decimal

from django.core.management import call_command
from django.utils import timezone

from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.clientes.services.business_service import CarteraBusinessService as CarteraSvc
from apps.contabilidad.integracion.extractores import extractores_disponibles
from apps.contabilidad.integracion.extractores.cobros_cliente import ExtractorCobrosCliente
from apps.contabilidad.models import AsientoContable
from apps.facturas.models import Factura
from tests.base import SintelTestCase

D = Decimal


class CobrosClienteAsientoTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        for cmd in ("seed_cuentas_puc_pymes", "seed_tipos_comprobante", "seed_reglas_contables"):
            call_command(cmd, verbosity=0)
        call_command("seed_periodos_contables", year=str(date.today().year), verbosity=0)
        self.cliente = Cliente.objects.create(
            tipo_persona="NATURAL",
            tipo_documento="CC",
            numero_documento="830111222",
            razon_social="Cliente Cobros",
            regimen_tributario="ORDINARIO",
        )
        self.factura = Factura.objects.create(
            numero="FV-COB-1",
            consecutivo=1,
            naturaleza="VENTA",
            tipo="FE",
            estado="ACEPTADA",
            emisor_nit="900000001",
            emisor_razon_social="Emisor",
            receptor_nit=self.cliente.numero_documento,
            receptor_razon_social=self.cliente.razon_social,
            cliente_uuid=self.cliente.uuid,
            fecha_emision=timezone.now(),
            payment_due_date=date.today() + timedelta(days=30),
            subtotal=D("1000.00"),
            total=D("1000.00"),
        )
        self.cartera = Cartera.objects.create(
            cliente=self.cliente,
            numero_factura=self.factura.numero,
            factura_uuid=self.factura.uuid,
            fecha_emision=date.today(),
            fecha_vencimiento=date.today() + timedelta(days=30),
            valor_total=D("1000.00"),
        )

    def _contabilizar(self):
        return ExtractorCobrosCliente().contabilizar_pendientes()

    def test_el_extractor_esta_registrado(self):
        assert "cobros_cliente" in extractores_disponibles()

    def test_abono_deja_el_cobro_con_su_fecha(self):
        CarteraSvc.registrar_abono(str(self.cartera.uuid), "400", fecha=date(2026, 3, 5))
        cobro = PagoCliente.objects.get()
        assert (cobro.monto, cobro.fecha, cobro.origen, cobro.contabilizar) == (
            D("400.00"),
            date(2026, 3, 5),
            "MANUAL",
            True,
        )

    def test_el_cobro_cancela_la_cxc_contra_el_banco_una_sola_vez(self):
        CarteraSvc.registrar_abono(str(self.cartera.uuid), "400", fecha=date.today())
        r = self._contabilizar()
        assert r["contabilizados"] == 1 and not r["errores"], r
        asiento = AsientoContable.objects.get(documento_origen_modelo="PagoCliente")
        assert asiento.total_debe == asiento.total_haber == D("400.00")
        por_cuenta = {m.cuenta_codigo: (m.debe, m.haber) for m in asiento.movimientos.all()}
        assert por_cuenta == {"111005": (D("400.00"), D("0")), "130505": (D("0"), D("400.00"))}
        assert self._contabilizar()["total"] == 0  # idempotente

    def test_cobro_sin_contabilizar_no_genera_asiento(self):
        CarteraSvc.registrar_abono(
            str(self.cartera.uuid), "400", fecha=date.today(), contabilizar=False
        )
        assert self._contabilizar()["total"] == 0

    def test_el_abono_de_bancos_deja_su_origen_y_el_reverso_invierte_los_lados(self):
        CarteraSvc.registrar_abono_desde_conciliacion_bancaria(
            self.factura.uuid, "400", fecha=date.today()
        )
        CarteraSvc.revertir_abono_desde_conciliacion_bancaria(
            self.factura.uuid, "100", "desconciliado"
        )
        assert sorted(PagoCliente.objects.values_list("monto", "origen")) == [
            (D("-100.00"), "BANCOS"),
            (D("400.00"), "BANCOS"),
        ]
        self._contabilizar()
        reverso = AsientoContable.objects.get(descripcion__startswith="Reverso de cobro")
        por_cuenta = {m.cuenta_codigo: (m.debe, m.haber) for m in reverso.movimientos.all()}
        assert por_cuenta == {"111005": (D("0"), D("100.00")), "130505": (D("100.00"), D("0"))}
