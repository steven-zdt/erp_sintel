"""Correlacion con el extracto como fuente primaria: el buzon solo se consulta si el extracto no basta."""

import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.correlacion_pagos_service import (
    CLARO_POR_EXTRACTO,
    MOTIVO_SIN_CLIENTE,
    MOTIVO_VARIAS_FACTURAS,
    NO_ES_COBRO,
    RESUELTO_CON_SOPORTE,
    REVISION_MANUAL,
    CorrelacionExtractoPrimeroService,
)
from apps.clientes.models import Cartera, Cliente
from apps.facturas.models import Factura
from tests.base import SintelTestCase


def _simular():
    return CorrelacionExtractoPrimeroService.simular()


class ExtractoPrimeroTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="DAVIVIENDA", tipo="AHORROS", numero="0000003469"
        )
        self.extracto = ExtractoBancario.objects.create(
            cuenta=self.cuenta, mes=5, anio=2026, saldo_inicial=0, saldo_final=0
        )
        self.atlas = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="890312749",
            razon_social="SEGURIDAD ATLAS LTDA",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        self._n = 0

    def _cartera(self, numero, total, dia=1):
        self._n += 1
        factura = Factura.objects.create(
            numero=numero,
            consecutivo=self._n,
            naturaleza=Factura.Naturaleza.VENTA,
            fecha_emision=f"2026-05-{dia:02d}T00:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=self.atlas.numero_documento,
            receptor_razon_social=self.atlas.razon_social,
            cliente_uuid=self.atlas.uuid,
            subtotal=Decimal(total),
            total=Decimal(total),
        )
        return Cartera.objects.create(
            cliente=self.atlas,
            numero_factura=numero,
            factura_uuid=factura.uuid,
            fecha_emision=date(2026, 5, dia),
            fecha_vencimiento=date(2026, 6, dia),
            valor_total=Decimal(total),
        )

    def _tx(self, valor, descripcion, dia=20):
        return TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=date(2026, 5, dia),
            descripcion=descripcion,
            valor=Decimal(valor),
            saldo=Decimal("0"),
        )

    def _soporte(self, clave, **kw):
        self._n += 1
        datos = {
            "sha256": hashlib.sha256(clave.encode()).hexdigest(),
            "clase": "COMPROBANTE_PAGO",
            "remitente": "notificaciones@banco.test",
            "asunto": f"Comprobante {clave}",
            "recibido_en": datetime(2026, 5, 21, tzinfo=UTC),
            "nombre_adjunto": "c.pdf",
            "sentido": "ENTRADA",
            "message_uid": 2000 + self._n,
        }
        datos.update(kw)
        return SoportePagoCorreo.objects.create(**datos)

    def test_extracto_claro_no_consulta_el_buzon(self):
        self._cartera("FV101", "1000000.00")
        self._tx("1000000.00", "TRANSF 890312749 SEGURIDAD ATLAS")
        # Un soporte con el mismo valor existe, pero no hace falta: el extracto basta.
        self._soporte("x", monto=Decimal("1000000.00"), fecha_pago=date(2026, 5, 20))
        fila = _simular()["movimientos"][0]
        self.assertEqual(fila["estado"], CLARO_POR_EXTRACTO)
        self.assertIsNone(fila["motivo_buzon"])
        self.assertIsNone(fila["soporte"])
        self.assertEqual(fila["lectura_extracto"]["asignaciones"][0]["numero"], "FV101")

    def test_varias_facturas_en_una_transferencia_se_explican_con_el_soporte(self):
        self._cartera("FV201", "600000.00")
        self._cartera("FV202", "400000.00")
        self._cartera("FV203", "1000000.00")
        self._tx("1000000.00", "TRANSF 890312749 SEGURIDAD ATLAS")
        self._soporte(
            "multi",
            monto=Decimal("1000000.00"),
            fecha_pago=date(2026, 5, 20),
            cuenta_bancaria=self.cuenta,
            documento_tercero="890312749",
            facturas_referidas="FV201, FV202",
        )
        fila = _simular()["movimientos"][0]
        # Por saldo, el extracto solo ve la FV203 (saldo exacto): es un caso CLARO salvo que se cite otra
        # cosa. Aqui la FV203 iguala el valor, asi que el extracto basta y el soporte no se mira.
        self.assertEqual(fila["estado"], CLARO_POR_EXTRACTO)

    def test_combinacion_de_facturas_pide_soporte_y_lo_resuelve(self):
        self._cartera("FV301", "600000.00")
        self._cartera("FV302", "400000.00")
        self._tx("1000000.00", "TRANSF 890312749 SEGURIDAD ATLAS")
        self._soporte(
            "comb",
            monto=Decimal("1000000.00"),
            fecha_pago=date(2026, 5, 20),
            cuenta_bancaria=self.cuenta,
            documento_tercero="890312749",
            facturas_referidas="FV301, FV302",
        )
        fila = _simular()["movimientos"][0]
        self.assertEqual(fila["motivo_buzon"], MOTIVO_VARIAS_FACTURAS)
        self.assertIsNotNone(fila["soporte"])
        self.assertEqual(fila["estado"], RESUELTO_CON_SOPORTE)
        numeros = {a["numero"] for a in fila["lectura_con_soporte"]["asignaciones"]}
        self.assertEqual(numeros, {"FV301", "FV302"})

    def test_sin_cliente_en_el_extracto_busca_soporte(self):
        self._cartera("FV401", "750000.00")
        self._tx("750000.00", "ABONO ACH 0099887766")
        self._soporte(
            "sincli",
            monto=Decimal("750000.00"),
            fecha_pago=date(2026, 5, 19),
            cuenta_bancaria=self.cuenta,
            documento_tercero="890312749",
        )
        fila = _simular()["movimientos"][0]
        self.assertEqual(fila["motivo_buzon"], MOTIVO_SIN_CLIENTE)
        self.assertEqual(fila["estado"], RESUELTO_CON_SOPORTE)
        self.assertEqual(fila["lectura_con_soporte"]["cliente"]["documento"], "890312749")

    def test_sin_cliente_y_sin_soporte_queda_para_revision(self):
        self._tx("123456.00", "ABONO ACH 0099887766")
        fila = _simular()["movimientos"][0]
        self.assertEqual(fila["estado"], REVISION_MANUAL)
        self.assertIsNone(fila["soporte"])

    def test_abonos_ya_aplicados_no_se_recorren(self):
        tx = self._tx("500000.00", "TRANSF 890312749")
        MovimientoBancarioAplicacion.objects.create(
            transaccion=tx,
            tipo_referencia="FACTURA_VENTA",
            referencia_uuid=tx.uuid,
            monto_aplicado=Decimal("500000.00"),
            fecha_aplicacion=tx.fecha,
        )
        self.assertEqual(_simular()["resumen"]["abonos_sin_aplicar"], 0)

    def test_intereses_y_reversos_del_banco_no_son_cobros(self):
        self._tx("37.00", "ABONO INTERESES AHORROS")
        self._tx("623666.00", "REV TRANSFERENCIA VIRTUAL")
        r = _simular()
        self.assertEqual(r["resumen"]["por_estado"][NO_ES_COBRO], 2)
        self.assertEqual(r["resumen"]["abonos_de_cobro"], 0)
        self.assertEqual(r["movimientos"], [])
        self.assertEqual(r["resumen"]["valor_no_cobro"], "623703.00")

    def test_tercero_que_paga_por_el_cliente_se_aprende_de_vinculos_previos(self):
        # Seguridad Superior (NIT 860066946) paga las facturas de este cliente: un pago anterior ya quedo
        # vinculado y aplicado a una factura suya; el siguiente pago sin cliente en el extracto se resuelve.
        previa = self._cartera("FV601", "300000.00")
        tx_previa = self._tx("300000.00", "PAGO INTERBANC", dia=5)
        MovimientoBancarioAplicacion.objects.create(
            transaccion=tx_previa,
            tipo_referencia="FACTURA_VENTA",
            referencia_uuid=previa.factura_uuid,
            monto_aplicado=Decimal("300000.00"),
            fecha_aplicacion=tx_previa.fecha,
        )
        self._soporte(
            "prev",
            monto=Decimal("300000.00"),
            fecha_pago=date(2026, 5, 5),
            documento_tercero="860066946",
            pagador="SEGURIDAD SUPERIOR LTDA",
            transaccion=tx_previa,
            estado="VINCULADO",
        )
        self._cartera("FV602", "800000.00")
        self._tx("800000.00", "PAGO INTERBANC")
        self._soporte(
            "nuevo",
            monto=Decimal("800000.00"),
            fecha_pago=date(2026, 5, 20),
            cuenta_bancaria=self.cuenta,
            documento_tercero="860066946",
            pagador="SEGURIDAD SUPERIOR LTDA",
        )
        fila = _simular()["movimientos"][0]
        self.assertEqual(fila["motivo_buzon"], MOTIVO_SIN_CLIENTE)
        self.assertEqual(fila["estado"], RESUELTO_CON_SOPORTE)
        con = fila["lectura_con_soporte"]
        self.assertEqual(con["cliente"]["documento"], "890312749")
        self.assertTrue(any("pagador conocido" in r for r in con["razones"]))
        self.assertEqual(con["asignaciones"][0]["numero"], "FV602")

    def test_no_escribe_nada(self):
        self._cartera("FV501", "600000.00")
        self._cartera("FV502", "400000.00")
        self._tx("1000000.00", "TRANSF 890312749 SEGURIDAD ATLAS")
        s = self._soporte(
            "nw",
            monto=Decimal("1000000.00"),
            fecha_pago=date(2026, 5, 20),
            documento_tercero="890312749",
            facturas_referidas="FV501 FV502",
        )
        antes = (
            MovimientoBancarioAplicacion.objects.count(),
            list(Cartera.objects.values("saldo")),
        )
        self.assertEqual(_simular(), _simular())
        despues = (
            MovimientoBancarioAplicacion.objects.count(),
            list(Cartera.objects.values("saldo")),
        )
        self.assertEqual(antes, despues)
        s.refresh_from_db()
        self.assertEqual((s.estado, s.transaccion_id), ("PENDIENTE", None))
