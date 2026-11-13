"""Fase 6: bandejas de movimientos sin soporte, soportes sin movimiento y discrepancias; reporte en Excel."""

import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from openpyxl import load_workbook
from rest_framework.test import APIClient

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.correlacion_discrepancias_service import (
    CorrelacionDiscrepanciasService as Svc,
)
from apps.clientes.models import Cartera, Cliente
from apps.facturas.models import Factura
from tests.base import SintelTestCase

URL = "/api/v1/bancos/correlacion-pagos/discrepancias/"


class DiscrepanciasTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="BANCOLOMBIA", tipo="AHORROS", numero="0000006666"
        )
        self.ext = ExtractoBancario.objects.create(cuenta=self.cuenta, mes=5, anio=2026)

    def tx(self, dia, valor, desc, dcto=""):
        return TransaccionBancaria.objects.create(
            extracto=self.ext,
            fecha=date(2026, 5, dia),
            descripcion=desc,
            valor=Decimal(valor),
            saldo=0,
            dcto=dcto,
        )

    def tipos(self, datos):
        return [d["tipo"] for d in datos["discrepancias"]]

    def test_movimiento_sin_soporte_con_su_conciliacion_y_sin_intereses(self):
        t = self.tx(3, "750000", "CONSIGNACION SUCURSAL")
        self.tx(4, "12.50", "ABONO INTERESES AHORROS")
        d = Svc.bandejas(date(2026, 5, 1), date(2026, 5, 31))
        assert [m["uuid"] for m in d["movimientos_sin_soporte"]] == [str(t.uuid)]
        m = d["movimientos_sin_soporte"][0]
        assert (m["estado_conciliacion"], m["disponible"], m["extracto"]) == (
            "PENDIENTE",
            "750000.00",
            "2026-05",
        )
        assert d["resumen"]["abonos_no_cobro"] == 1
        assert "CLIENTE_NO_IDENTIFICADO" in self.tipos(d)

    def test_soporte_sin_movimiento(self):
        SoportePagoCorreo.objects.create(
            sha256=hashlib.sha256(b"d1").hexdigest(),
            clase="COMPROBANTE_PAGO",
            remitente="pagos@cliente.co",
            asunto="Pago factura",
            recibido_en=datetime(2026, 5, 20, tzinfo=UTC),
            sentido="ENTRADA",
            monto=Decimal("333000"),
            fecha_pago=date(2026, 5, 20),
        )
        d = Svc.bandejas(date(2026, 5, 1), date(2026, 5, 31))
        assert [s["asunto"] for s in d["soportes_sin_movimiento"]] == ["Pago factura"]

    def test_avisos_que_no_son_comprobantes_no_entran(self):
        for i, (clase, sentido, asunto) in enumerate(
            (
                ("SOPORTE_PAGO", "", "Primer cobro persuasivo - Mora ARL"),
                ("SOPORTE_PAGO", "SALIDA", "Pago aprobado proveedor"),
                ("COMPROBANTE_PAGO", "", "RE: PAGO 13 ENERO"),
            )
        ):
            SoportePagoCorreo.objects.create(
                sha256=hashlib.sha256(f"av{i}".encode()).hexdigest(),
                clase=clase,
                sentido=sentido,
                remitente="x@y.co",
                asunto=asunto,
                recibido_en=datetime(2026, 5, 20, tzinfo=UTC),
                monto=Decimal("62000") + i,
                fecha_pago=date(2026, 5, 20),
            )
        d = Svc.bandejas(date(2026, 5, 1), date(2026, 5, 31))
        assert [s["asunto"] for s in d["soportes_sin_movimiento"]] == ["RE: PAGO 13 ENERO"]

    def test_una_devolucion_por_abono(self):
        self.tx(5, "705000", "CONSIGNACION")
        self.tx(5, "-705000", "TRANSFERENCIA VIRTUAL")
        self.tx(6, "-705000", "TRANSFERENCIA VIRTUAL")
        tipos = self.tipos(Svc.bandejas(date(2026, 5, 1), date(2026, 5, 31)))
        assert tipos.count("POSIBLE_DEVOLUCION") == 1

    def test_transferencia_propia_reversada_por_el_banco_no_es_devolucion(self):
        self.tx(30, "-705000", "TRANSFERENCIA VIRTUAL")
        self.tx(30, "705000", "REV TRANSFERENCIA VIRTUAL")
        tipos = self.tipos(Svc.bandejas(date(2026, 5, 1), date(2026, 5, 31)))
        assert "POSIBLE_DEVOLUCION" not in tipos

    def test_posible_devolucion_y_referencia_repetida(self):
        self.tx(5, "500000", "CONSIGNACION")
        self.tx(9, "-500000", "PAGO A TERCEROS")
        self.tx(10, "-80000", "DEVOLUCION TRANSFERENCIA")
        self.tx(12, "90000", "TRANSFERENCIA", dcto="778899")
        self.tx(12, "90000", "TRANSFERENCIA", dcto="778899")
        tipos = self.tipos(Svc.bandejas(date(2026, 5, 1), date(2026, 5, 31)))
        assert tipos.count("POSIBLE_DEVOLUCION") == 2
        assert tipos.count("REFERENCIA_REPETIDA") == 2

    def test_pago_excedente_de_un_cliente_identificado(self):
        cli = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="901234567",
            razon_social="Acme Seguridad SAS",
            regimen_tributario="ORDINARIO",
        )
        f = Factura.objects.create(
            numero="FEX1",
            consecutivo=1,
            naturaleza="VENTA",
            tipo="FE",
            emisor_nit=self.empresa.nit,
            receptor_nit=cli.numero_documento,
            receptor_razon_social=cli.razon_social,
            cliente_uuid=cli.uuid,
            fecha_emision="2026-04-01T00:00:00Z",
            subtotal=Decimal("100000"),
            total=Decimal("100000"),
        )
        Cartera.objects.create(
            cliente=cli,
            numero_factura="FEX1",
            factura_uuid=f.uuid,
            fecha_emision=date(2026, 4, 1),
            fecha_vencimiento=date(2026, 5, 1),
            valor_total=Decimal("100000"),
        )
        self.tx(15, "900000", "PAGO INTERBANC ACME SEGURIDAD", dcto="901234567")
        d = Svc.bandejas(date(2026, 5, 1), date(2026, 5, 31))
        excedentes = [x for x in d["discrepancias"] if x["tipo"] == "PAGO_EXCEDENTE"]
        assert len(excedentes) == 1, d["discrepancias"]
        assert "800000.00" in excedentes[0]["detalle"]
        # filtro por cliente
        solo = Svc.bandejas(date(2026, 5, 1), date(2026, 5, 31), cliente_uuid=cli.uuid)
        assert solo["resumen"]["movimientos_sin_soporte"] == 1

    def test_api_filtros_permisos_y_excel(self):
        self.tx(3, "750000", "CONSIGNACION SUCURSAL")
        visor = APIClient()
        visor.force_authenticate(
            get_user_model().objects.create_user(
                email="v@t.co", username="visor6", password="x", rol="VISOR"
            )
        )
        r = visor.get(f"{URL}?extracto={self.ext.uuid}")
        assert r.status_code == 200, r.content
        assert r.json()["filtros"]["desde"] == "2026-05-01"
        assert r.json()["resumen"]["movimientos_sin_soporte"] == 1
        assert self.api_client.get(f"{URL}?estado=NADA").status_code == 422
        assert self.api_client.get(f"{URL}?desde=2026-06-01&hasta=2026-05-01").status_code == 422
        r = self.api_client.get(f"{URL}exportar/?desde=2026-05-01&hasta=2026-05-31")
        assert r.status_code == 200
        assert r["Content-Type"].startswith("application/vnd.openxmlformats")
        libro = load_workbook(BytesIO(r.content))
        assert libro.sheetnames == [
            "Resumen",
            "Movimientos sin soporte",
            "Soportes sin movimiento",
            "Discrepancias",
        ]
        assert libro["Movimientos sin soporte"]["D2"].value == "CONSIGNACION SUCURSAL"
