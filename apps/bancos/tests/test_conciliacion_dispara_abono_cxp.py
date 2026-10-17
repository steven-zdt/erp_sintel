"""PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
(BAN-P0-02/LOOP 4, 2026-10-07): equivalente exacto de
test_conciliacion_dispara_abono_cartera.py del lado de CxP. Gap real cerrado:
Bancos conciliaba egresos contra Factura(COMPRA)/proveedor_uuid sin que NADA
actualizara Cuentas por Pagar -- a diferencia de Cartera (CxC), que ya
sincronizaba desde 2026-09-11 (DEUDA-C03)."""

from datetime import date
from decimal import Decimal

from rest_framework import status

from apps.bancos.models import CuentaBancaria, ExtractoBancario, TransaccionBancaria
from apps.facturas.models import Factura
from apps.proveedores.models import CuentasPagar, Proveedor
from tests.base import SintelTestCase


class ConciliacionDisparaAbonoCxPTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.cuenta = CuentaBancaria.objects.create(
            nombre="Cuenta LOOP4",
            banco="Banco Test",
            tipo="AHORROS",
            numero="L4-1",
        )
        self.extracto = ExtractoBancario.objects.create(
            cuenta=self.cuenta,
            mes=6,
            anio=2026,
            saldo_inicial=Decimal("0"),
            saldo_final=Decimal("0"),
        )
        self.proveedor = Proveedor.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900888777",
            razon_social="Proveedor LOOP4-CXP",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        self.factura_compra = Factura.objects.create(
            numero="FC-L4-1",
            consecutivo=1,
            naturaleza=Factura.Naturaleza.COMPRA,
            fecha_emision="2026-06-01T00:00:00Z",
            emisor_nit=self.proveedor.numero_documento,
            emisor_razon_social=self.proveedor.razon_social,
            receptor_nit=self.empresa.nit,
            receptor_razon_social=self.empresa.razon_social,
            proveedor_uuid=self.proveedor.uuid,
            subtotal=Decimal("500000.00"),
            total=Decimal("500000.00"),
        )

    def _crear_transaccion(self, valor):
        return TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=date(2026, 6, 20),
            descripcion="Pago a proveedor LOOP4",
            valor=valor,
            saldo=valor,
        )

    def test_conciliar_transaccion_crea_cxp_y_registra_abono(self):
        transaccion = self._crear_transaccion(Decimal("-300000.00"))
        assert not CuentasPagar.objects.filter(factura_uuid=self.factura_compra.uuid).exists()

        resp = self.api_client.patch(
            f"/api/v1/bancos/transacciones/{transaccion.uuid}/conciliar/",
            {"factura_uuid": str(self.factura_compra.uuid), "conciliado": True},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)

        cxp = CuentasPagar.objects.get(factura_uuid=self.factura_compra.uuid)
        self.assertEqual(cxp.valor_total, Decimal("500000.00"))
        self.assertEqual(cxp.valor_pagado, Decimal("300000.00"))
        self.assertEqual(cxp.saldo, Decimal("200000.00"))
        self.assertEqual(cxp.estado_pago, "PARCIAL")

    def test_conciliar_factura_de_venta_no_crea_cxp(self):
        """CuentasPagar es CxP (Compras), nunca CxC (Ventas) -- una Factura
        VENTA conciliada no debe generar ninguna CuentasPagar."""
        from apps.clientes.models import Cliente

        cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900222111",
            razon_social="Cliente LOOP4",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        factura_venta = Factura.objects.create(
            numero="FV-L4-1",
            consecutivo=2,
            naturaleza=Factura.Naturaleza.VENTA,
            fecha_emision="2026-06-01T00:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=cliente.numero_documento,
            receptor_razon_social=cliente.razon_social,
            cliente_uuid=cliente.uuid,
            subtotal=Decimal("100000.00"),
            total=Decimal("100000.00"),
        )
        transaccion = self._crear_transaccion(Decimal("100000.00"))
        resp = self.api_client.patch(
            f"/api/v1/bancos/transacciones/{transaccion.uuid}/conciliar/",
            {"factura_uuid": str(factura_venta.uuid), "conciliado": True},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertFalse(CuentasPagar.objects.filter(factura_uuid=factura_venta.uuid).exists())

    def test_monto_bancario_mayor_al_saldo_cxp_se_acota_sin_error(self):
        """Un monto bancario que excede el saldo pendiente de CxP no debe
        romper la conciliacion -- se acota al saldo disponible (nunca
        sobrepago), mismo criterio que Cartera."""
        transaccion = self._crear_transaccion(Decimal("-999999999.00"))
        resp = self.api_client.patch(
            f"/api/v1/bancos/transacciones/{transaccion.uuid}/conciliar/",
            {"factura_uuid": str(self.factura_compra.uuid), "conciliado": True},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        cxp = CuentasPagar.objects.get(factura_uuid=self.factura_compra.uuid)
        self.assertEqual(cxp.valor_pagado, Decimal("500000.00"))
        self.assertEqual(cxp.estado_pago, "PAGADA")

    def test_aplicacion_multiple_factura_compra_sincroniza_cxp(self):
        """Camino nuevo (MovimientoBancarioAplicacion, no el legado
        /conciliar/): una aplicacion FACTURA_COMPRA tambien debe sincronizar
        CuentasPagar -- gap real cerrado en _sincronizar_cxp()."""
        transaccion = self._crear_transaccion(Decimal("-200000.00"))
        resp = self.api_client.post(
            f"/api/v1/bancos/transacciones/{transaccion.uuid}/aplicaciones/",
            {
                "tipo_referencia": "FACTURA_COMPRA",
                "referencia_uuid": str(self.factura_compra.uuid),
                "monto_aplicado": "200000.00",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)

        cxp = CuentasPagar.objects.get(factura_uuid=self.factura_compra.uuid)
        self.assertEqual(cxp.valor_pagado, Decimal("200000.00"))
        self.assertEqual(cxp.saldo, Decimal("300000.00"))
        self.assertEqual(cxp.estado_pago, "PARCIAL")

    def test_aplicacion_factura_compra_sobreaplicada_es_rechazada(self):
        """BAN-P0-08: no debe haber sobrepago silencioso -- gap real cerrado
        en _validar_saldo_factura() (antes solo validaba FACTURA_VENTA)."""
        transaccion = self._crear_transaccion(Decimal("-600000.00"))
        resp = self.api_client.post(
            f"/api/v1/bancos/transacciones/{transaccion.uuid}/aplicaciones/",
            {
                "tipo_referencia": "FACTURA_COMPRA",
                "referencia_uuid": str(self.factura_compra.uuid),
                "monto_aplicado": "600000.00",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, resp.content)
        self.assertFalse(
            CuentasPagar.objects.filter(factura_uuid=self.factura_compra.uuid).exists()
        )
