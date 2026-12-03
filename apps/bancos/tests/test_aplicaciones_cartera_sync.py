"""
BANCOS_PDF_APLICACIONES_01 (Fases 07, 09, 12): sincronizacion de
aplicaciones FACTURA_VENTA con Cartera (SSoT real de saldo de cliente) y
validacion de saldo antes de aplicar. Tambien cubre anticipo sin factura
(Escenario E) y combinaciones factura + anticipo (Escenario D).
"""

import uuid as uuid_module
from datetime import date
from decimal import Decimal

from rest_framework import status

from apps.bancos.models import CuentaBancaria, ExtractoBancario, TransaccionBancaria
from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.facturas.models import Factura
from tests.base import SintelTestCase


class AplicacionesCarteraSyncTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.cuenta = CuentaBancaria.objects.create(
            nombre="Cuenta Sync",
            banco="Banco Test",
            tipo="AHORROS",
            numero="SYNC-1",
        )
        self.extracto = ExtractoBancario.objects.create(
            cuenta=self.cuenta,
            mes=1,
            anio=2026,
            saldo_inicial=Decimal("0"),
            saldo_final=Decimal("0"),
        )
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900111333",
            razon_social="Cliente Cartera SAS",
            regimen_tributario="ORDINARIO",
            activo=True,
        )

    def _tx(self, valor):
        return TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=date(2026, 1, 10),
            descripcion="Pago cliente",
            valor=Decimal(valor),
            saldo=Decimal(valor),
        )

    def _cartera(self, valor_total, valor_pagado="0"):
        # ERP SINTEL (paso 9): PaymentApplicationService resuelve la
        # naturaleza desde la Factura real (LOOP 2) -- una Cartera con un
        # factura_uuid huerfano nunca se sincroniza. El test de CRM era
        # anterior a esa regla y fallaba igual alla.
        n = Cartera.objects.count() + 1
        factura = Factura.objects.create(
            numero=f"FST-{n}",
            consecutivo=n,
            naturaleza=Factura.Naturaleza.VENTA,
            fecha_emision="2026-01-01T00:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=self.cliente.numero_documento,
            receptor_razon_social=self.cliente.razon_social,
            cliente_uuid=self.cliente.uuid,
            subtotal=Decimal(valor_total),
            total=Decimal(valor_total),
        )
        return Cartera.objects.create(
            cliente=self.cliente,
            numero_factura=f"FST-{n}",
            factura_uuid=factura.uuid,
            fecha_emision=date(2026, 1, 1),
            fecha_vencimiento=date(2026, 2, 1),
            valor_total=Decimal(valor_total),
            valor_pagado=Decimal(valor_pagado),
        )

    def _aplicar(
        self, tx, tipo_referencia, monto, referencia_uuid=None, tercero_tipo=None, tercero_uuid=None
    ):
        payload = {
            "tipo_referencia": tipo_referencia,
            "monto_aplicado": str(monto),
            "fecha_aplicacion": "2026-01-10",
        }
        if referencia_uuid is not None:
            payload["referencia_uuid"] = str(referencia_uuid)
        if tercero_tipo is not None:
            payload["tercero_tipo"] = tercero_tipo
        if tercero_uuid is not None:
            payload["tercero_uuid"] = str(tercero_uuid)
        return self.api_client.post(
            f"/api/v1/bancos/transacciones/{tx.uuid}/aplicaciones/",
            payload,
            format="json",
        )

    def test_aplicar_factura_venta_sincroniza_abono_en_cartera(self):
        cartera = self._cartera(valor_total="1000000.00")
        tx = self._tx("500000.00")

        resp = self._aplicar(tx, "FACTURA_VENTA", "500000.00", referencia_uuid=cartera.factura_uuid)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)

        cartera.refresh_from_db()
        self.assertEqual(cartera.valor_pagado, Decimal("500000.00"))
        self.assertEqual(cartera.saldo, Decimal("500000.00"))
        self.assertEqual(cartera.estado_pago, "PARCIAL")

    def test_rechaza_aplicacion_que_excede_saldo_cartera(self):
        cartera = self._cartera(valor_total="300000.00")
        tx = self._tx("500000.00")

        resp = self._aplicar(tx, "FACTURA_VENTA", "400000.00", referencia_uuid=cartera.factura_uuid)
        self.assertEqual(resp.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, resp.content)

        cartera.refresh_from_db()
        self.assertEqual(cartera.valor_pagado, Decimal("0.00"))

    def test_aplicacion_sin_cartera_existente_no_bloquea(self):
        tx = self._tx("250000.00")
        resp = self._aplicar(tx, "FACTURA_VENTA", "250000.00", referencia_uuid=uuid_module.uuid4())
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)

    def test_anticipo_sin_factura_no_crea_factura_ficticia(self):
        tx = self._tx("500000.00")
        resp = self._aplicar(
            tx,
            "ANTICIPO",
            "500000.00",
            tercero_tipo="CLIENTE",
            tercero_uuid=self.cliente.uuid,
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)
        self.assertIsNone(resp.data["referencia_uuid"])
        self.assertEqual(Factura.objects.all().count(), 0)

        tx.refresh_from_db()
        self.assertTrue(tx.conciliado)

    def test_movimiento_dividido_factura_mas_anticipo(self):
        """Escenario D: Pago $1.500.000 = Factura A $1.000.000 + Anticipo $500.000."""
        cartera = self._cartera(valor_total="1000000.00")
        tx = self._tx("1500000.00")

        resp1 = self._aplicar(
            tx, "FACTURA_VENTA", "1000000.00", referencia_uuid=cartera.factura_uuid
        )
        self.assertEqual(resp1.status_code, status.HTTP_201_CREATED, resp1.content)
        resp2 = self._aplicar(
            tx, "ANTICIPO", "500000.00", tercero_tipo="CLIENTE", tercero_uuid=self.cliente.uuid
        )
        self.assertEqual(resp2.status_code, status.HTTP_201_CREATED, resp2.content)

        tx.refresh_from_db()
        self.assertTrue(tx.conciliado)
        cartera.refresh_from_db()
        self.assertEqual(cartera.estado_pago, "PAGADA")
        self.assertEqual(cartera.saldo, Decimal("0.00"))

    def test_movimiento_dividido_multiples_facturas(self):
        """Escenario B: Pago $2.000.000 repartido entre 3 facturas + anticipo."""
        cartera_a = self._cartera(valor_total="500000.00")
        cartera_b = self._cartera(valor_total="700000.00")
        cartera_c = self._cartera(valor_total="400000.00")
        tx = self._tx("2000000.00")

        for cartera, monto in (
            (cartera_a, "500000.00"),
            (cartera_b, "700000.00"),
            (cartera_c, "400000.00"),
        ):
            resp = self._aplicar(tx, "FACTURA_VENTA", monto, referencia_uuid=cartera.factura_uuid)
            self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)

        resp_anticipo = self._aplicar(
            tx, "ANTICIPO", "400000.00", tercero_tipo="CLIENTE", tercero_uuid=self.cliente.uuid
        )
        self.assertEqual(resp_anticipo.status_code, status.HTTP_201_CREATED, resp_anticipo.content)

        tx.refresh_from_db()
        self.assertTrue(tx.conciliado)
        for cartera in (cartera_a, cartera_b, cartera_c):
            cartera.refresh_from_db()
            self.assertEqual(cartera.estado_pago, "PAGADA")

    def test_editar_aplicacion_incrementa_abono_misma_factura(self):
        cartera = self._cartera(valor_total="1000000.00")
        tx = self._tx("500000.00")
        resp = self._aplicar(tx, "FACTURA_VENTA", "300000.00", referencia_uuid=cartera.factura_uuid)
        aplicacion_uuid = resp.data["uuid"]
        cartera.refresh_from_db()
        self.assertEqual(cartera.valor_pagado, Decimal("300000.00"))

        resp_patch = self.api_client.patch(
            f"/api/v1/bancos/aplicaciones/{aplicacion_uuid}/",
            {"monto_aplicado": "500000.00"},
            format="json",
        )
        self.assertEqual(resp_patch.status_code, status.HTTP_200_OK, resp_patch.content)

        cartera.refresh_from_db()
        self.assertEqual(cartera.valor_pagado, Decimal("500000.00"))

    def test_editar_aplicacion_no_permite_exceder_saldo_cartera(self):
        cartera = self._cartera(valor_total="400000.00")
        tx = self._tx("500000.00")
        resp = self._aplicar(tx, "FACTURA_VENTA", "300000.00", referencia_uuid=cartera.factura_uuid)
        aplicacion_uuid = resp.data["uuid"]

        resp_patch = self.api_client.patch(
            f"/api/v1/bancos/aplicaciones/{aplicacion_uuid}/",
            {"monto_aplicado": "500000.00"},
            format="json",
        )
        self.assertEqual(
            resp_patch.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, resp_patch.content
        )

    def test_editar_aplicacion_decremento_revierte_cartera(self):
        """B-07 (mejora posterior al Lote 5): bajar el monto de la aplicacion revierte la
        diferencia en Cartera."""
        cartera = self._cartera(valor_total="1000000.00")
        tx = self._tx("500000.00")
        resp = self._aplicar(tx, "FACTURA_VENTA", "500000.00", referencia_uuid=cartera.factura_uuid)
        aplicacion_uuid = resp.data["uuid"]
        cartera.refresh_from_db()
        self.assertEqual(cartera.valor_pagado, Decimal("500000.00"))

        resp_patch = self.api_client.patch(
            f"/api/v1/bancos/aplicaciones/{aplicacion_uuid}/",
            {"monto_aplicado": "200000.00"},
            format="json",
        )
        self.assertEqual(resp_patch.status_code, status.HTTP_200_OK, resp_patch.content)

        cartera.refresh_from_db()
        self.assertEqual(cartera.valor_pagado, Decimal("200000.00"))

    # ---- B-07: reverso de abonos ----

    def test_eliminar_aplicacion_revierte_el_abono_y_el_conciliado(self):
        cartera = self._cartera(valor_total="1000000.00")
        tx = self._tx("500000.00")
        resp = self._aplicar(tx, "FACTURA_VENTA", "500000.00", referencia_uuid=cartera.factura_uuid)
        tx.refresh_from_db()
        self.assertTrue(tx.conciliado)

        resp_del = self.api_client.delete(f"/api/v1/bancos/aplicaciones/{resp.data['uuid']}/")
        self.assertEqual(resp_del.status_code, status.HTTP_200_OK)

        cartera.refresh_from_db()
        tx.refresh_from_db()
        self.assertEqual(cartera.valor_pagado, Decimal("0"))
        self.assertEqual(cartera.estado_pago, "SIN_PAGO")
        self.assertFalse(tx.conciliado)
        self.assertFalse(PagoCliente.objects.exists())  # el cobro se borra, sin reverso

    def test_reasignar_a_otra_factura_mueve_el_abono(self):
        c1 = self._cartera(valor_total="1000000.00")
        c2 = self._cartera(valor_total="1000000.00")
        tx = self._tx("400000.00")
        resp = self._aplicar(tx, "FACTURA_VENTA", "400000.00", referencia_uuid=c1.factura_uuid)
        resp_patch = self.api_client.patch(
            f"/api/v1/bancos/aplicaciones/{resp.data['uuid']}/",
            {"referencia_uuid": str(c2.factura_uuid)},
            format="json",
        )
        self.assertEqual(resp_patch.status_code, status.HTTP_200_OK, resp_patch.content)
        c1.refresh_from_db()
        c2.refresh_from_db()
        self.assertEqual(c1.valor_pagado, Decimal("0"))
        self.assertEqual(c2.valor_pagado, Decimal("400000.00"))

    def test_reasignar_a_factura_sin_saldo_suficiente_se_rechaza(self):
        c1 = self._cartera(valor_total="1000000.00")
        c2 = self._cartera(valor_total="100000.00")
        tx = self._tx("400000.00")
        resp = self._aplicar(tx, "FACTURA_VENTA", "400000.00", referencia_uuid=c1.factura_uuid)
        resp_patch = self.api_client.patch(
            f"/api/v1/bancos/aplicaciones/{resp.data['uuid']}/",
            {"referencia_uuid": str(c2.factura_uuid)},
            format="json",
        )
        self.assertIn(resp_patch.status_code, (400, 422), resp_patch.content)
        c1.refresh_from_db()
        self.assertEqual(c1.valor_pagado, Decimal("400000.00"))

    def test_desconciliar_el_vinculo_legado_revierte_el_abono(self):
        cartera = self._cartera(valor_total="1000000.00")
        tx = self._tx("300000.00")
        url = f"/api/v1/bancos/transacciones/{tx.uuid}/conciliar/"
        resp = self.api_client.patch(
            url, {"factura_uuid": str(cartera.factura_uuid)}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        cartera.refresh_from_db()
        self.assertEqual(cartera.valor_pagado, Decimal("300000.00"))

        resp = self.api_client.patch(url, {"conciliado": False}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        cartera.refresh_from_db()
        self.assertEqual(cartera.valor_pagado, Decimal("0"))


class ReversoCxPTests(SintelTestCase):
    """B-07 del lado de Cuentas por Pagar (egresos aplicados a facturas de compra)."""

    def test_eliminar_aplicacion_de_compra_revierte_la_cxp(self):
        from apps.proveedores.models import CuentasPagar, Proveedor

        proveedor = Proveedor.objects.create(
            razon_social="Prov Reverso", numero_documento="900999001", tipo_documento="NIT"
        )
        factura = Factura.objects.create(
            numero="CP-1",
            consecutivo=1,
            naturaleza=Factura.Naturaleza.COMPRA,
            fecha_emision="2026-01-01T00:00:00Z",
            emisor_nit=proveedor.numero_documento,
            emisor_razon_social=proveedor.razon_social,
            receptor_nit=self.empresa.nit,
            receptor_razon_social=self.empresa.razon_social,
            proveedor_uuid=proveedor.uuid,
            subtotal=Decimal("1000000.00"),
            total=Decimal("1000000.00"),
        )
        cxp = CuentasPagar.objects.create(
            proveedor=proveedor,
            numero_factura="CP-1",
            factura_uuid=factura.uuid,
            fecha_emision=date(2026, 1, 1),
            fecha_vencimiento=date(2026, 2, 1),
            valor_total=Decimal("1000000.00"),
        )
        cuenta = CuentaBancaria.objects.create(
            nombre="Cta CxP", banco="B", tipo="AHORROS", numero="CXP-1"
        )
        extracto = ExtractoBancario.objects.create(cuenta=cuenta, mes=1, anio=2026)
        tx = TransaccionBancaria.objects.create(
            extracto=extracto,
            fecha=date(2026, 1, 10),
            descripcion="Pago proveedor",
            valor=Decimal("-600000.00"),
            saldo=Decimal("0"),
        )
        resp = self.api_client.post(
            f"/api/v1/bancos/transacciones/{tx.uuid}/aplicaciones/",
            {
                "tipo_referencia": "FACTURA_COMPRA",
                "referencia_uuid": str(factura.uuid),
                "monto_aplicado": "600000.00",
                "fecha_aplicacion": "2026-01-10",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)
        cxp.refresh_from_db()
        self.assertEqual(cxp.valor_pagado, Decimal("600000.00"))

        resp = self.api_client.delete(f"/api/v1/bancos/aplicaciones/{resp.data['uuid']}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        cxp.refresh_from_db()
        self.assertEqual(cxp.valor_pagado, Decimal("0"))
        self.assertEqual(cxp.estado_pago, "SIN_PAGO")
