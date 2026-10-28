"""Pago a proveedores: cada pago/reverso es un PagoProveedor que Contabilidad lee y cancela contra el banco."""

from datetime import date, timedelta
from decimal import Decimal

from django.core.management import call_command

from apps.contabilidad.integracion.extractores.pagos_proveedor import ExtractorPagosProveedor
from apps.contabilidad.models import AsientoContable
from apps.proveedores.models import CuentasPagar, PagoProveedor, Proveedor
from apps.proveedores.services.business_service import CuentasPagarBusinessService as CxP
from tests.base import SintelTestCase

D = Decimal


class PagosProveedorAsientoTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        for cmd in ("seed_cuentas_puc_pymes", "seed_tipos_comprobante", "seed_reglas_contables"):
            call_command(cmd, verbosity=0)
        call_command("seed_periodos_contables", year=str(date.today().year), verbosity=0)
        prov = Proveedor.objects.create(
            razon_social="Proveedor Pagos", numero_documento="800555444", tipo_documento="NIT"
        )
        self.cuenta = CuentasPagar.objects.create(
            proveedor=prov,
            numero_factura="PAG-1",
            valor_total=D("1000.00"),
            fecha_emision=date.today(),
            fecha_vencimiento=date.today() + timedelta(days=30),
        )

    def _contabilizar(self):
        return ExtractorPagosProveedor().contabilizar_pendientes()

    def test_abono_deja_el_pago_con_su_fecha(self):
        CxP.registrar_abono(str(self.cuenta.uuid), "400", "primer pago", fecha=date(2026, 3, 5))
        pago = PagoProveedor.objects.get()
        assert (pago.monto, pago.fecha, pago.origen, pago.contabilizar) == (
            D("400.00"),
            date(2026, 3, 5),
            "MANUAL",
            True,
        )

    def test_el_pago_cancela_la_cxp_contra_el_banco_una_sola_vez(self):
        CxP.registrar_abono(str(self.cuenta.uuid), "400", "", fecha=date.today())
        r = self._contabilizar()
        assert r["contabilizados"] == 1 and not r["errores"], r
        asiento = AsientoContable.objects.get(documento_origen_modelo="PagoProveedor")
        assert asiento.total_debe == asiento.total_haber == D("400.00")
        por_cuenta = {m.cuenta_codigo: (m.debe, m.haber) for m in asiento.movimientos.all()}
        assert por_cuenta == {"233595": (D("400.00"), D("0")), "111005": (D("0"), D("400.00"))}
        assert self._contabilizar()["total"] == 0  # idempotente

    def test_pago_sin_contabilizar_no_genera_asiento(self):
        CxP.pagar_lote(aplicar=True, contabilizar=False, observaciones="pagadas antes del ERP")
        assert PagoProveedor.objects.filter(origen="LOTE", contabilizar=False).count() == 1
        assert self._contabilizar()["total"] == 0

    def test_el_reverso_invierte_los_lados(self):
        CxP.registrar_abono(str(self.cuenta.uuid), "400", "", fecha=date.today())
        # el reverso del banco solo aplica a una CxP ligada a su factura
        self.cuenta.factura_uuid = "00000000-0000-0000-0000-0000000000aa"
        self.cuenta.save(update_fields=["factura_uuid"])
        CxP.revertir_abono_desde_conciliacion_bancaria(
            self.cuenta.factura_uuid, "100", "desconciliado"
        )
        self.cuenta.refresh_from_db()
        assert self.cuenta.valor_pagado == D("300.00")
        assert sorted(PagoProveedor.objects.values_list("monto", flat=True)) == [
            D("-100.00"),
            D("400.00"),
        ]
        self._contabilizar()
        reverso = AsientoContable.objects.get(descripcion__startswith="Reverso de pago")
        por_cuenta = {m.cuenta_codigo: (m.debe, m.haber) for m in reverso.movimientos.all()}
        assert por_cuenta == {"233595": (D("0"), D("100.00")), "111005": (D("100.00"), D("0"))}
