"""Retenciones que el cliente practica sobre una factura de venta: Cartera neta y ajuste contable (Pull)."""

from datetime import date, timedelta
from decimal import Decimal

from django.core.management import call_command
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.clientes.models import Cartera, Cliente
from apps.clientes.services.business_service import CarteraBusinessService as CarteraSvc
from apps.clientes.services.retenciones_practicadas_service import (
    RetencionesPracticadasService as Practicadas,
)
from apps.contabilidad.integracion.extractores import extractores_disponibles
from apps.contabilidad.integracion.extractores.cobros_cliente import ExtractorCobrosCliente
from apps.contabilidad.integracion.extractores.facturas import ExtractorFacturas
from apps.contabilidad.integracion.extractores.retenciones_cliente import (
    ExtractorRetencionesCliente,
)
from apps.contabilidad.models import AsientoContable, Retencion
from apps.facturas.models import Factura
from tests.base import SintelTestCase

D = Decimal


class RetencionesPracticadasTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        for cmd in ("seed_cuentas_puc_pymes", "seed_tipos_comprobante", "seed_reglas_contables"):
            call_command(cmd, verbosity=0)
        call_command("seed_periodos_contables", year=str(date.today().year), verbosity=0)
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900860947",
            razon_social="Focus Pruebas SAS",
            regimen_tributario="ORDINARIO",
        )
        # 1.000.000 + IVA 190.000; ReteIVA 15 % = 28.500; el cliente paga 1.161.500
        self.factura = Factura.objects.create(
            numero="FST900",
            consecutivo=900,
            naturaleza="VENTA",
            tipo="FE",
            estado="ACEPTADA",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=self.cliente.numero_documento,
            receptor_razon_social=self.cliente.razon_social,
            cliente_uuid=self.cliente.uuid,
            fecha_emision=timezone.now(),
            payment_due_date=date.today() + timedelta(days=30),
            subtotal=D("1000000.00"),
            impuestos=D("190000.00"),
            total=D("1190000.00"),
        )
        self.cartera = Cartera.objects.create(
            cliente=self.cliente,
            numero_factura="FST900",
            factura_uuid=self.factura.uuid,
            fecha_emision=date.today(),
            fecha_vencimiento=date.today() + timedelta(days=30),
            valor_total=D("1190000.00"),
        )

    def _reteiva(self):
        return Practicadas.registrar(
            self.factura.uuid,
            [{"tipo": "RETEIVA", "monto": "28500", "base": "190000", "porcentaje": "15"}],
        )

    def test_cartera_descuenta_la_retencion_y_el_pago_neto_la_cancela(self):
        res = self._reteiva()
        c = res["cartera"]
        assert (c.valor_retenciones, c.saldo, c.estado_pago) == (
            D("28500.00"),
            D("1161500.00"),
            "SIN_PAGO",
        )
        CarteraSvc.registrar_abono(str(c.uuid), "1161500", fecha=date.today())
        c.refresh_from_db()
        assert (c.saldo, c.estado_pago) == (D("0.00"), "PAGADA")

    def test_retencion_sobre_una_factura_ya_pagada_en_neto_la_deja_pagada(self):
        CarteraSvc.registrar_abono(str(self.cartera.uuid), "1161500", fecha=date.today())
        self.cartera.refresh_from_db()
        assert self.cartera.estado_pago == "PARCIAL"  # residuo = la retencion no registrada
        c = self._reteiva()["cartera"]
        assert (c.saldo, c.estado_pago) == (D("0.00"), "PAGADA")

    def test_validaciones(self):
        self._reteiva()
        with self.assertRaises(ValidationError):  # mismo tipo dos veces
            self._reteiva()
        with self.assertRaises(ValidationError):  # mas que el saldo
            Practicadas.registrar(self.factura.uuid, [{"tipo": "RETEFUENTE", "monto": "2000000"}])
        with self.assertRaises(ValidationError):  # tipo invalido
            Practicadas.registrar(self.factura.uuid, [{"tipo": "IVA", "monto": "1"}])
        nc = Factura.objects.create(
            numero="NC900",
            consecutivo=901,
            naturaleza="VENTA",
            tipo="NC",
            emisor_nit=self.empresa.nit,
            receptor_nit=self.cliente.numero_documento,
            cliente_uuid=self.cliente.uuid,
            fecha_emision=timezone.now(),
            subtotal=D("1"),
            total=D("1"),
        )
        with self.assertRaises(ValidationError):  # una NC no es deuda
            Practicadas.registrar(nc.uuid, [{"tipo": "RETEIVA", "monto": "1"}])

    def test_factura_ya_causada_recibe_el_ajuste_una_sola_vez(self):
        assert "retenciones_cliente" in extractores_disponibles()
        r = ExtractorFacturas().contabilizar_pendientes()
        assert r["contabilizados"] == 1, r
        self._reteiva()
        r = ExtractorRetencionesCliente().contabilizar_pendientes()
        assert r["contabilizados"] == 1 and not r["errores"], r
        ret = Retencion.objects.get(tipo="RETEIVA")
        asiento = AsientoContable.objects.get(
            documento_origen_app="contabilidad", documento_origen_modelo="Retencion"
        )
        por_cuenta = {m.cuenta_codigo: (m.debe, m.haber) for m in asiento.movimientos.all()}
        assert por_cuenta == {"135517": (D("28500.00"), D("0")), "130505": (D("0"), D("28500.00"))}
        ret.refresh_from_db()
        assert ret.asiento_contable_id == asiento.id
        assert ExtractorRetencionesCliente().contabilizar_pendientes()["total"] == 0

    def test_factura_sin_causar_lleva_la_retencion_en_su_propio_asiento(self):
        self._reteiva()
        assert ExtractorRetencionesCliente().extraer_pendientes() == []
        ExtractorFacturas().contabilizar_pendientes()
        venta = AsientoContable.objects.get(documento_origen_modelo="Factura")
        cxc = sum(m.debe for m in venta.movimientos.all() if m.cuenta_codigo == "130505")
        assert cxc == D("1161500.00")
        assert ExtractorRetencionesCliente().contabilizar_pendientes()["total"] == 0

    def test_el_cobro_neto_se_lleva_completo_al_banco(self):
        self._reteiva()
        CarteraSvc.registrar_abono(str(self.cartera.uuid), "1161500", fecha=date.today())
        ExtractorCobrosCliente().contabilizar_pendientes()
        asiento = AsientoContable.objects.get(documento_origen_modelo="PagoCliente")
        assert asiento.total_debe == asiento.total_haber == D("1161500.00")
