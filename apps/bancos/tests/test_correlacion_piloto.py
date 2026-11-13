"""Fase 7: piloto (back-test a ciegas) del motor de correlacion contra lo aplicado por una persona."""

from datetime import date
from decimal import Decimal
from io import BytesIO

from django.core.management import call_command
from openpyxl import load_workbook

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    TransaccionBancaria,
)
from apps.bancos.services.correlacion_pagos_service import ReglasCorrelacion
from apps.bancos.services.correlacion_piloto_export import exportar_xlsx
from apps.bancos.services.correlacion_piloto_service import (
    ACIERTO,
    ERROR,
    OMISION,
    POR_ETIQUETAR,
    SIN_PROPUESTA,
)
from apps.bancos.services.correlacion_piloto_service import (
    CorrelacionPilotoService as Piloto,
)
from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.facturas.models import Factura
from tests.base import SintelTestCase

D = Decimal


class PilotoCorrelacionTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="BANCOLOMBIA", tipo="AHORROS", numero="0000007777"
        )
        self.ext = ExtractoBancario.objects.create(cuenta=cuenta, mes=5, anio=2026)
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="901234567",
            razon_social="Acme Seguridad SAS",
            regimen_tributario="ORDINARIO",
            activo=True,
        )

    def factura(self, numero, total, emision=date(2026, 4, 1)):
        f = Factura.objects.create(
            numero=numero,
            consecutivo=int(numero[3:]),
            naturaleza="VENTA",
            tipo="FE",
            emisor_nit=self.empresa.nit,
            receptor_nit=self.cliente.numero_documento,
            receptor_razon_social=self.cliente.razon_social,
            cliente_uuid=self.cliente.uuid,
            fecha_emision=f"{emision.isoformat()}T00:00:00Z",
            subtotal=D(total),
            total=D(total),
        )
        c = Cartera.objects.create(
            cliente=self.cliente,
            numero_factura=numero,
            factura_uuid=f.uuid,
            fecha_emision=emision,
            fecha_vencimiento=date(2026, 6, 1),
            valor_total=D(total),
        )
        return f, c

    def abono(self, dia, valor):
        return TransaccionBancaria.objects.create(
            extracto=self.ext,
            fecha=date(2026, 5, dia),
            descripcion="PAGO INTERBANC ACME SEGURIDAD",
            dcto="901234567",
            valor=D(valor),
            saldo=0,
        )

    def aplicar(self, tx, cartera, monto, fecha_pago=None):
        """Lo que hizo la persona: aplicacion en Bancos + pago en Cartera (con la fecha que quedo)."""
        MovimientoBancarioAplicacion.objects.create(
            transaccion=tx,
            tipo_referencia="FACTURA_VENTA",
            referencia_uuid=cartera.factura_uuid,
            tercero_tipo="CLIENTE",
            tercero_uuid=self.cliente.uuid,
            monto_aplicado=D(monto),
            fecha_aplicacion=tx.fecha,
        )
        PagoCliente.objects.create(
            cartera=cartera, fecha=fecha_pago or tx.fecha, monto=D(monto), origen="HISTORICO"
        )
        cartera.valor_pagado = (cartera.valor_pagado or 0) + D(monto)
        cartera.save()
        tx.conciliado = True
        tx.save(update_fields=["conciliado"])

    def resultado(self, r, tx):
        return next(f["resultado"] for f in r["filas"] if f["movimiento"]["uuid"] == str(tx.uuid))

    def test_acierto_y_la_bd_queda_intacta(self):
        _, c = self.factura("FEX101", "750000")
        tx = self.abono(10, "750000")
        # Cobro registrado con la fecha de emision (aproximada): el back-test debe usar la del banco.
        self.aplicar(tx, c, "750000", fecha_pago=date(2026, 4, 1))
        r = Piloto.ejecutar_mes(2026, 5)
        assert self.resultado(r, tx) == ACIERTO, r["filas"]
        c.refresh_from_db()
        tx.refresh_from_db()
        assert (c.saldo, c.estado_pago, tx.conciliado) == (D("0.00"), "PAGADA", True)
        assert MovimientoBancarioAplicacion.objects.filter(transaccion=tx).count() == 1
        assert PagoCliente.objects.filter(cartera=c).count() == 1

    def test_error_cuando_la_persona_aplico_otra_factura(self):
        _, c1 = self.factura("FEX102", "300000")
        _, c2 = self.factura("FEX103", "450000")
        tx = self.abono(12, "300000")
        self.aplicar(tx, c2, "300000")  # la persona lo llevo como abono parcial a FEX103
        r = Piloto.ejecutar_mes(2026, 5)
        assert self.resultado(r, tx) == ERROR
        fila = next(f for f in r["filas"] if f["movimiento"]["uuid"] == str(tx.uuid))
        assert fila["propuesta"].startswith("FEX102") and fila["aplicado"].startswith("FEX103")

    def test_omision_por_etiquetar_y_sin_propuesta(self):
        _, c = self.factura("FEX104", "1000000")
        parcial = self.abono(5, "400000")  # cuota: el motor no adivina abonos parciales
        self.aplicar(parcial, c, "400000")
        _, c2 = self.factura("FEX105", "220000")
        libre = self.abono(6, "220000")  # nadie lo aplico y el motor lo propone
        TransaccionBancaria.objects.create(
            extracto=self.ext,
            fecha=date(2026, 5, 7),
            descripcion="CONSIGNACION",
            valor=D("1"),
            saldo=0,
        )
        r = Piloto.ejecutar_mes(2026, 5)
        assert self.resultado(r, parcial) == OMISION
        assert self.resultado(r, libre) == POR_ETIQUETAR
        m = Piloto.metricas(r["filas"])
        assert (m[OMISION], m[POR_ETIQUETAR], m[SIN_PROPUESTA], m["cobertura"]) == (1, 1, 1, 0.0)
        assert m["precision"] is None

    def test_combinacion_unica_sin_soporte_v2(self):
        _, a = self.factura("FEX106", "100000")
        _, b = self.factura("FEX107", "250000")
        tx = self.abono(15, "350000")
        self.aplicar(tx, a, "100000")
        MovimientoBancarioAplicacion.objects.create(
            transaccion=tx,
            tipo_referencia="FACTURA_VENTA",
            referencia_uuid=b.factura_uuid,
            monto_aplicado=D("250000"),
            fecha_aplicacion=tx.fecha,
        )
        PagoCliente.objects.create(cartera=b, fecha=tx.fecha, monto=D("250000"), origen="HISTORICO")
        b.valor_pagado = D("250000")
        b.save()
        assert ReglasCorrelacion().version == "2026-11-v2"
        assert self.resultado(Piloto.ejecutar_mes(2026, 5), tx) == ACIERTO
        antes = ReglasCorrelacion(proponer_combinacion_unica_sin_soporte=False)
        assert self.resultado(Piloto.ejecutar_mes(2026, 5, antes), tx) == OMISION
        # Si hay MAS de una combinacion que suma el abono, no se adivina: sigue a revision.
        self.factura("FEX110", "150000")
        self.factura("FEX111", "200000")
        assert self.resultado(Piloto.ejecutar_mes(2026, 5), tx) == OMISION

    def test_factura_emitida_despues_del_mes_no_cuenta(self):
        self.factura("FEX108", "640000", emision=date(2026, 6, 3))
        tx = self.abono(20, "640000")
        assert self.resultado(Piloto.ejecutar_mes(2026, 5), tx) == SIN_PROPUESTA

    def test_excel_y_comando(self):
        _, c = self.factura("FEX109", "510000")
        tx = self.abono(9, "510000")
        self.aplicar(tx, c, "510000")
        r = Piloto.ejecutar([(2026, 5)])
        assert r["total"][ACIERTO] == 1 and r["total"]["precision"] == 1.0
        libro = load_workbook(BytesIO(exportar_xlsx(r)))
        assert libro.sheetnames == ["Resumen", "Movimientos"]
        assert libro["Movimientos"]["E2"].value == "Acierto"
        salida = BytesIO()

        class _Out:
            def write(self, s):
                salida.write(s.encode())

            def flush(self):
                pass

        call_command("piloto_correlacion", "--desde", "2026-05", "--detalle", stdout=_Out())
        assert "aciertos=1" in salida.getvalue().decode()
