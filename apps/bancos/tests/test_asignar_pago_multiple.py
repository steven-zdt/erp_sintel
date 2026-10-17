"""PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
(LOOP 5, BAN-P0-07, 2026-10-07): POST /asignar-pago/ -- confirma en una sola
operacion atomica la asignacion de un movimiento a varias facturas. Tambien
cubre BAN-P0-03 (naturaleza entrada/salida vs tipo de factura)."""

from datetime import date
from decimal import Decimal

from rest_framework import status

from apps.bancos.models import CuentaBancaria, ExtractoBancario, TransaccionBancaria
from apps.clientes.models import Cartera, Cliente
from apps.facturas.models import Factura
from tests.base import SintelTestCase


class AsignarPagoMultipleTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.cuenta = CuentaBancaria.objects.create(
            nombre="Cuenta L5", banco="Banco Test", tipo="AHORROS", numero="L5-1"
        )
        self.extracto = ExtractoBancario.objects.create(
            cuenta=self.cuenta,
            mes=6,
            anio=2026,
            saldo_inicial=Decimal("0"),
            saldo_final=Decimal("0"),
        )
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900555111",
            razon_social="Cliente LOOP5",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        self.fac1 = self._crear_factura("FE-L5-1", 1, Decimal("1000000.00"))
        self.fac2 = self._crear_factura("FE-L5-2", 2, Decimal("500000.00"))

    def _crear_factura(self, numero, consecutivo, total):
        return Factura.objects.create(
            numero=numero,
            consecutivo=consecutivo,
            naturaleza=Factura.Naturaleza.VENTA,
            fecha_emision="2026-06-01T00:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=self.cliente.numero_documento,
            receptor_razon_social=self.cliente.razon_social,
            cliente_uuid=self.cliente.uuid,
            subtotal=total,
            total=total,
        )

    def _crear_transaccion(self, valor):
        return TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=date(2026, 6, 20),
            descripcion="Pago multiple LOOP5",
            valor=valor,
            saldo=valor,
        )

    def test_asigna_un_pago_a_dos_facturas_atomico(self):
        tx = self._crear_transaccion(Decimal("1300000.00"))
        resp = self.api_client.post(
            f"/api/v1/bancos/transacciones/{tx.uuid}/asignar-pago/",
            {
                "tercero": {"tipo": "CLIENTE", "uuid": str(self.cliente.uuid)},
                "asignaciones": [
                    {"factura_uuid": str(self.fac1.uuid), "monto": "1000000.00"},
                    {"factura_uuid": str(self.fac2.uuid), "monto": "300000.00"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)
        self.assertEqual(len(resp.data["results"]), 2)

        cart1 = Cartera.objects.get(factura_uuid=self.fac1.uuid)
        cart2 = Cartera.objects.get(factura_uuid=self.fac2.uuid)
        self.assertEqual(cart1.estado_pago, "PAGADA")
        self.assertEqual(cart2.estado_pago, "PARCIAL")
        self.assertEqual(cart2.saldo, Decimal("200000.00"))

        tx.refresh_from_db()
        self.assertTrue(tx.conciliado)

    def test_asignaciones_que_exceden_el_movimiento_se_rechazan_sin_crear_nada(self):
        tx = self._crear_transaccion(Decimal("500000.00"))
        resp = self.api_client.post(
            f"/api/v1/bancos/transacciones/{tx.uuid}/asignar-pago/",
            {
                "asignaciones": [
                    {"factura_uuid": str(self.fac1.uuid), "monto": "1000000.00"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, resp.content)
        self.assertFalse(Cartera.objects.filter(factura_uuid=self.fac1.uuid).exists())

    def test_una_asignacion_invalida_revierte_el_lote_completo(self):
        """Atomicidad real: si la 2da asignacion falla (excede saldo), la 1ra
        (que por si sola era valida) tampoco debe quedar aplicada."""
        tx = self._crear_transaccion(Decimal("1000000.00") + Decimal("99999999.00"))
        resp = self.api_client.post(
            f"/api/v1/bancos/transacciones/{tx.uuid}/asignar-pago/",
            {
                "asignaciones": [
                    {"factura_uuid": str(self.fac1.uuid), "monto": "1000000.00"},
                    {"factura_uuid": str(self.fac2.uuid), "monto": "99999999.00"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, resp.content)
        self.assertFalse(Cartera.objects.filter(factura_uuid=self.fac1.uuid).exists())
        self.assertFalse(Cartera.objects.filter(factura_uuid=self.fac2.uuid).exists())

    def test_entrada_no_puede_asignarse_a_factura_de_compra(self):
        """BAN-P0-03: naturaleza del movimiento vs tipo de factura."""
        proveedor_factura = Factura.objects.create(
            numero="FC-L5-1",
            consecutivo=3,
            naturaleza=Factura.Naturaleza.COMPRA,
            fecha_emision="2026-06-01T00:00:00Z",
            emisor_nit="900777666",
            emisor_razon_social="Proveedor Externo",
            receptor_nit=self.empresa.nit,
            receptor_razon_social=self.empresa.razon_social,
            subtotal=Decimal("100000.00"),
            total=Decimal("100000.00"),
        )
        tx = self._crear_transaccion(Decimal("100000.00"))  # ENTRADA (valor >= 0)
        resp = self.api_client.post(
            f"/api/v1/bancos/transacciones/{tx.uuid}/asignar-pago/",
            {"asignaciones": [{"factura_uuid": str(proveedor_factura.uuid), "monto": "100000.00"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, resp.content)

    def test_sin_asignaciones_se_rechaza(self):
        tx = self._crear_transaccion(Decimal("100000.00"))
        resp = self.api_client.post(
            f"/api/v1/bancos/transacciones/{tx.uuid}/asignar-pago/",
            {"asignaciones": []},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, resp.content)
