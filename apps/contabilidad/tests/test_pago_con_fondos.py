"""Un pago hecho con fondos entregados a una persona acredita esa cuenta, no la de bancos."""

from datetime import date, timedelta
from decimal import Decimal

from django.core.management import call_command

from apps.contabilidad.integracion.extractores.pagos_proveedor import ExtractorPagosProveedor
from apps.contabilidad.models import AsientoContable, PagoConFondos
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.proveedores.models import CuentasPagar, PagoProveedor, Proveedor
from apps.proveedores.services.business_service import CuentasPagarBusinessService as CxP
from tests.base import SintelTestCase

D = Decimal


class PagoConFondosTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        for cmd in ("seed_cuentas_puc_pymes", "seed_tipos_comprobante", "seed_reglas_contables"):
            call_command(cmd, verbosity=0)
        call_command("seed_periodos_contables", year=str(date.today().year), verbosity=0)
        prov = Proveedor.objects.create(
            razon_social="Proveedor Fondos", numero_documento="800555445", tipo_documento="NIT"
        )
        cuenta = CuentasPagar.objects.create(
            proveedor=prov,
            numero_factura="FON-1",
            valor_total=D("1000.00"),
            fecha_emision=date.today(),
            fecha_vencimiento=date.today() + timedelta(days=30),
        )
        CxP.registrar_abono(str(cuenta.uuid), "400", "", fecha=date.today())
        self.pago = PagoProveedor.objects.get()

    def _fondos(self, monto):
        return PagoConFondos.objects.create(
            documento_app="proveedores",
            documento_modelo="PagoProveedor",
            documento_id=self.pago.id,
            monto=D(monto),
            tercero_nit="123456",
            tercero_razon_social="Quien tiene los fondos",
            motivo="Pagado desde la billetera",
        )

    def _lineas(self):
        asiento = AsientoContable.objects.get(documento_origen_modelo="PagoProveedor")
        return {
            m.cuenta_codigo: (m.debe, m.haber, m.tercero_nit) for m in asiento.movimientos.all()
        }

    def test_todo_con_fondos_no_toca_bancos_y_lleva_el_tercero_que_los_tiene(self):
        self._fondos("400")
        r = ExtractorPagosProveedor().contabilizar_pendientes()
        assert r["contabilizados"] == 1 and not r["errores"], r
        lineas = self._lineas()
        assert "111005" not in lineas
        assert lineas["133095"] == (D("0"), D("400.00"), "123456")
        assert lineas["233595"][:2] == (D("400.00"), D("0"))

    def test_una_parte_con_fondos_y_el_resto_del_banco(self):
        self._fondos("150")
        ExtractorPagosProveedor().contabilizar_pendientes()
        lineas = self._lineas()
        assert lineas["133095"][:2] == (D("0"), D("150.00"))
        assert lineas["111005"][:2] == (D("0"), D("250.00"))

    def test_generar_de_nuevo_conserva_el_origen_de_los_fondos(self):
        self._fondos("400")
        ExtractorPagosProveedor().contabilizar_pendientes()
        anterior = AsientoContable.objects.get(documento_origen_modelo="PagoProveedor")
        ContabilidadBusinessService().recrear_asiento(anterior.id)
        assert set(self._lineas()) == {"233595", "133095"}

    def test_mas_fondos_que_la_salida_no_genera_asiento(self):
        self._fondos("401")
        r = ExtractorPagosProveedor().contabilizar_pendientes()
        assert r["contabilizados"] == 0 and r["errores"], r
        assert not AsientoContable.objects.exists()
