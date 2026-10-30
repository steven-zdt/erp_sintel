"""
Auditoria de cobros por cliente (Bancos > Soportes de pago): facturas, pagos del extracto con su
soporte, asociacion pago-factura, diferencias explicadas por retenciones estandar o sin explicar, el
filtro de la lista por cliente, la exportacion a Excel y la confirmacion de una asociacion.
"""

import json
from datetime import date
from decimal import Decimal
from io import BytesIO

from openpyxl import load_workbook

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.auditoria_cobros_service import (
    AuditoriaCobrosService,
    explicar_diferencia,
)
from apps.clientes.models import Cliente
from apps.facturas.models import Factura
from tests.base import SintelTestCase

BASE = "/api/v1/bancos/soportes-pago/"


def test_explicar_diferencia_con_retenciones_estandar():
    exp = explicar_diferencia(Decimal("8828000"), Decimal("1677320"), Decimal("474946"))
    assert exp["descripcion"] == "retefuente 4 % + reteICA 13.8 por mil"
    exp = explicar_diferencia(Decimal("6788795"), Decimal("1289871.05"), Decimal("193480.66"))
    assert exp["descripcion"] == "reteIVA 15 % del IVA"
    assert explicar_diferencia(Decimal("1000000"), Decimal("190000"), Decimal("123457")) is None
    assert explicar_diferencia(Decimal("1000000"), Decimal("190000"), Decimal("0")) is None


class AuditoriaCobrosTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="BANCOLOMBIA", tipo="AHORROS", numero="10800014844"
        )
        self.extracto = ExtractoBancario.objects.create(
            cuenta=cuenta, mes=5, anio=2026, saldo_inicial=0, saldo_final=0
        )
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900860947",
            razon_social="Focus electronic security sistem S.A.S",
            regimen_tributario="ORDINARIO",
        )
        Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="800111222",
            razon_social="Otro Cliente Distinto SAS",
            regimen_tributario="ORDINARIO",
        )
        # FST1: pagada completa (aplicacion ya registrada, sin tercero, como las heredadas)
        self.f1 = self._factura("FST1", "1000000", "190000", dia=1)
        # FST2: el pago llega con reteIVA 15 % descontada (sin asignar todavia: se propone)
        self.f2 = self._factura("FST2", "6788795", "1289871.05", dia=2)
        # FST3: abono parcial
        self.f3 = self._factura("FST3", "12103200", "2299608", dia=3)
        # FST4: sin pago
        self.f4 = self._factura("FST4", "100000", "19000", dia=4)
        # Anulada y nota credito: fuera del calculo
        self._factura("FST5", "200000", "38000", dia=5, estado="ANULADA")
        self._factura("NC9", "200000", "38000", dia=6, tipo="NC")

        tx1 = self._tx("1190000.00", dia=10)
        MovimientoBancarioAplicacion.objects.create(
            transaccion=tx1,
            tipo_referencia="FACTURA_VENTA",
            referencia_uuid=self.f1.uuid,
            monto_aplicado=Decimal("1190000.00"),
            fecha_aplicacion=date(2026, 5, 10),
        )
        self.tx2 = self._tx("7885185.39", dia=12)  # 8.078.666,05 - reteIVA 193.480,66
        tx3 = self._tx("5000000.00", dia=14)
        MovimientoBancarioAplicacion.objects.create(
            transaccion=tx3,
            tipo_referencia="FACTURA_VENTA",
            referencia_uuid=self.f3.uuid,
            monto_aplicado=Decimal("5000000.00"),
            fecha_aplicacion=date(2026, 5, 14),
            tercero_tipo="CLIENTE",
            tercero_uuid=self.cliente.uuid,
        )
        self._tx("777.00", dia=15, descripcion="PAGO INTERBANC OTRO CLIENTE DIST")
        self.soporte = SoportePagoCorreo.objects.create(
            sha256="s-aud-1",
            clase="COMPROBANTE_PAGO",
            monto=Decimal("7885185.39"),
            fecha_pago=date(2026, 5, 12),
            pagador="SEGURIDAD SUPERIOR LTDA",
            documento_tercero="860066946",
            nombre_adjunto="PAGO 12 MAYO SINTEL.pdf",
            remitente="tesoreria@pagadora.com",
        )

    def _factura(self, numero, subtotal, iva, dia, estado="ACEPTADA", tipo="FE"):
        total = Decimal(subtotal) + Decimal(iva)
        return Factura.objects.create(
            numero=numero,
            consecutivo=Factura.objects.count() + 1,
            tipo=tipo,
            estado=estado,
            naturaleza=Factura.Naturaleza.VENTA,
            fecha_emision=f"2026-05-{dia:02d}T12:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=self.cliente.numero_documento,
            receptor_razon_social=self.cliente.razon_social,
            cliente_uuid=self.cliente.uuid,
            subtotal=Decimal(subtotal),
            impuestos=Decimal(iva),
            total=total,
        )

    def _tx(self, valor, dia, descripcion="PAGO INTERBANC FOCUS ELECTRONI"):
        return TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=date(2026, 5, dia),
            descripcion=descripcion,
            valor=Decimal(valor),
            saldo=Decimal(valor),
        )

    # ------------------------------------------------------------------ servicio
    def test_auditoria_asocia_pagos_y_clasifica_cada_factura(self):
        informe = AuditoriaCobrosService.auditar(self.cliente)
        pagos = {p["valor"]: p for p in informe["pagos"]}

        self.assertEqual(len(informe["pagos"]), 3)  # el abono del otro cliente no entra
        self.assertEqual(pagos[Decimal("1190000.00")]["estado"], "CONFIRMADA")
        propuesto = pagos[Decimal("7885185.39")]
        self.assertEqual(propuesto["estado"], "PROPUESTA")
        self.assertEqual([f["numero"] for f in propuesto["facturas"]], ["FST2"])
        self.assertEqual(propuesto["soporte"]["pagador"], "SEGURIDAD SUPERIOR LTDA")

        facturas = {f["numero"]: f for f in informe["facturas"]}
        self.assertEqual(facturas["FST1"]["situacion"], "Pagada completa")
        self.assertEqual(facturas["FST2"]["situacion"], "Pagada con retencion sin certificar")
        self.assertEqual(facturas["FST2"]["explicacion"], "reteIVA 15 % del IVA")
        self.assertEqual(facturas["FST2"]["diferencia"], Decimal("193480.66"))
        self.assertEqual(facturas["FST3"]["situacion"], "Pago parcial")
        self.assertEqual(facturas["FST4"]["situacion"], "Sin pago")
        self.assertEqual(facturas["FST5"]["situacion"], "Anulada")
        self.assertEqual(facturas["NC9"]["situacion"], "Nota credito")

        r = informe["resumen"]
        self.assertEqual(r["facturas_emitidas"], 4)
        self.assertEqual(r["descontado_retenciones_probables"], Decimal("193480.66"))
        self.assertEqual(r["facturas_pago_parcial"], 1)
        self.assertEqual(r["saldo_pago_parcial"], Decimal("9402808.00"))
        self.assertEqual(r["facturas_sin_pago"], 1)
        self.assertEqual(r["cobrado"], Decimal("14075185.39"))

    def test_auditoria_no_escribe_nada(self):
        antes = MovimientoBancarioAplicacion.objects.count()
        AuditoriaCobrosService.auditar(self.cliente)
        self.assertEqual(MovimientoBancarioAplicacion.objects.count(), antes)

    # ------------------------------------------------------------------ API
    def test_api_auditoria_json_y_excel(self):
        resp = self.client.get(f"{BASE}auditoria-cliente/", {"cliente": str(self.cliente.uuid)})
        self.assertEqual(resp.status_code, 200, resp.content)
        datos = resp.json()
        self.assertEqual(datos["resumen"]["facturas_emitidas"], 4)
        self.assertEqual(datos["resumen"]["descontado_retenciones_probables"], "193480.66")

        resp = self.client.get(
            f"{BASE}auditoria-cliente/exportar/", {"cliente": str(self.cliente.uuid)}
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("spreadsheetml", resp["Content-Type"])
        libro = load_workbook(BytesIO(resp.content))
        self.assertEqual(libro.sheetnames, ["Resumen", "Pagos", "Facturas", "Metodologia"])
        self.assertEqual(libro["Facturas"].max_row, 7)  # encabezado + 6 documentos
        self.assertEqual(libro["Pagos"].max_row, 4)

    def test_api_cliente_inexistente_404(self):
        resp = self.client.get(
            f"{BASE}auditoria-cliente/", {"cliente": "00000000-0000-0000-0000-000000000000"}
        )
        self.assertEqual(resp.status_code, 404)

    def test_lista_filtrada_por_cliente_trae_la_asociacion(self):
        resp = self.client.get(BASE, {"cliente": str(self.cliente.uuid)})
        self.assertEqual(resp.status_code, 200, resp.content)
        filas = resp.json()["results"]
        self.assertEqual([f["uuid"] for f in filas], [str(self.soporte.uuid)])
        asociacion = filas[0]["asociacion_cliente"]
        self.assertEqual(asociacion["estado"], "PROPUESTA")
        self.assertEqual(asociacion["facturas"][0]["numero"], "FST2")
        # Sin filtro, la lista sigue igual que antes
        sin_filtro = self.client.get(BASE).json()["results"]
        self.assertIsNone(sin_filtro[0]["asociacion_cliente"])

    def test_confirmar_registra_la_asociacion_y_vincula_el_soporte(self):
        resp = self.client.post(
            f"{BASE}auditoria-cliente/confirmar/",
            json.dumps(
                {
                    "cliente": str(self.cliente.uuid),
                    "transaccion_uuid": str(self.tx2.uuid),
                    "soporte_uuid": str(self.soporte.uuid),
                    "asignaciones": [{"factura_uuid": str(self.f2.uuid), "monto": "7885185.39"}],
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        ap = MovimientoBancarioAplicacion.objects.get(transaccion=self.tx2)
        self.assertEqual((ap.referencia_uuid, ap.tercero_uuid), (self.f2.uuid, self.cliente.uuid))
        self.soporte.refresh_from_db()
        self.assertEqual(self.soporte.estado, "VINCULADO")
        informe = AuditoriaCobrosService.auditar(self.cliente)
        estados = {p["valor"]: p["estado"] for p in informe["pagos"]}
        self.assertEqual(estados[Decimal("7885185.39")], "CONFIRMADA")

    def test_confirmar_rechaza_mas_del_valor_del_movimiento(self):
        resp = self.client.post(
            f"{BASE}auditoria-cliente/confirmar/",
            json.dumps(
                {
                    "cliente": str(self.cliente.uuid),
                    "transaccion_uuid": str(self.tx2.uuid),
                    "asignaciones": [{"factura_uuid": str(self.f2.uuid), "monto": "9000000.00"}],
                }
            ),
            content_type="application/json",
        )
        self.assertIn(resp.status_code, (400, 422))
        self.assertIn("excede", resp.content.decode())
        self.assertFalse(MovimientoBancarioAplicacion.objects.filter(transaccion=self.tx2).exists())

    def test_visor_no_confirma(self):
        from rest_framework.test import APIClient

        from apps.usuarios.models import User

        visor = User.objects.create_user(email="visor-aud@x.co", password="x", rol="VISOR")
        cliente = APIClient()
        cliente.force_authenticate(visor)
        resp = cliente.post(
            f"{BASE}auditoria-cliente/confirmar/",
            {
                "cliente": str(self.cliente.uuid),
                "transaccion_uuid": str(self.tx2.uuid),
                "asignaciones": [{"factura_uuid": str(self.f2.uuid), "monto": "1.00"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(
            cliente.get(
                f"{BASE}auditoria-cliente/", {"cliente": str(self.cliente.uuid)}
            ).status_code,
            200,
        )
