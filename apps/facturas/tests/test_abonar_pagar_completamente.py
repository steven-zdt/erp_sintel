"""PLAN_SSOT_PAGOS_FACTURACION.md, Fase 3: POST /api/v1/facturas/{uuid}/abonar/ y
.../pagar-completamente/, mas el PATCH directo a estado_pago="PAGADA" que ahora pasa por el
mismo camino real (valor_pagado queda consistente, antes se quedaba en 0)."""

from decimal import Decimal

from apps.clientes.models import Cartera, Cliente
from apps.facturas.models import Factura
from apps.facturas.services.crud_service import FacturaCRUDService
from apps.proveedores.models import CuentasPagar, Proveedor
from tests.base import APITestCase

FACTURAS = "/api/v1/facturas/"


def _datos(numero, naturaleza="VENTA", total="119000.00", **extra):
    return {
        "numero": numero,
        "consecutivo": 0,
        "fecha_emision": "2026-06-01T00:00:00Z",
        "emisor_nit": "901123299",
        "emisor_razon_social": "SINTEL",
        "receptor_nit": "900000000",
        "receptor_razon_social": "Cliente",
        "naturaleza": naturaleza,
        "estado": Factura.Estado.ACEPTADA,
        "subtotal": Decimal(total) / Decimal("1.19"),
        "impuestos": Decimal(total) - Decimal(total) / Decimal("1.19"),
        "total": Decimal(total),
        **extra,
    }


def _factura(numero, naturaleza="VENTA", **extra):
    return FacturaCRUDService.crear(_datos(numero, naturaleza, **extra))


def _url(factura, accion):
    return f"{FACTURAS}{factura.uuid}/{accion}/"


class AbonarPagarCompletamenteTests(APITestCase):
    def test_abonar_sin_cliente_vinculado_pero_con_receptor_materializa_cartera(self):
        """Fase 4: sin `cliente_uuid` pero con NIT/razon social de receptor (como cualquier
        factura real ingresada por XML/correo), se resuelve o crea el Cliente y se materializa
        Cartera -- el abono deja rastro para Contabilidad en vez de caer directo a Factura."""
        f = _factura("ABN-1", total="1000.00")
        r = self.api_client.post(_url(f, "abonar"), {"monto": "400.00"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        f.refresh_from_db()
        self.assertEqual(f.valor_pagado, Decimal("400.00"))
        self.assertEqual(f.estado_pago, Factura.EstadoPago.PAGO_PARCIAL)
        cartera = Cartera.objects.get(factura_uuid=f.uuid)
        self.assertEqual(cartera.valor_pagado, Decimal("400.00"))
        self.assertEqual(cartera.cliente.numero_documento, "900000000")

    def test_abonar_venta_sin_cliente_resoluble_se_rechaza_y_no_toca_la_factura(self):
        """Plan de Cartera (2026-11-11): Cartera es la unica escritora del pago de ventas. Sin
        cliente (ni NIT/razon social del receptor) no hay Cartera: antes se escribia directo en
        la factura; ahora se rechaza con un mensaje que manda a vincular el cliente."""
        f = _factura("ABN-1B", total="1000.00", receptor_nit="", receptor_razon_social="")
        r = self.api_client.post(_url(f, "abonar"), {"monto": "400.00"}, format="json")
        self.assertEqual(r.status_code, 400, r.content)
        f.refresh_from_db()
        self.assertEqual(f.valor_pagado, Decimal("0.00"))
        self.assertEqual(f.estado_pago, Factura.EstadoPago.NO_PAGADA)
        self.assertFalse(Cartera.objects.filter(factura_uuid=f.uuid).exists())

    def test_abonar_falta_monto_es_400(self):
        f = _factura("ABN-2", total="1000.00")
        r = self.api_client.post(_url(f, "abonar"), {}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_abonar_venta_por_encima_del_saldo_abona_el_saldo(self):
        f = _factura("ABN-3", total="1000.00")
        r = self.api_client.post(_url(f, "abonar"), {"monto": "1000.01"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        f.refresh_from_db()
        self.assertEqual(f.valor_pagado, Decimal("1000.00"))
        self.assertEqual(f.estado_pago, Factura.EstadoPago.PAGADA)

    def test_abonar_compra_por_encima_del_saldo_es_400(self):
        f = _factura("ABN-3B", naturaleza="COMPRA", total="1000.00")
        r = self.api_client.post(_url(f, "abonar"), {"monto": "1000.01"}, format="json")
        self.assertEqual(r.status_code, 400)
        f.refresh_from_db()
        self.assertEqual(f.valor_pagado, Decimal("0.00"))

    def test_pagar_completamente_liquida_el_saldo(self):
        f = _factura("ABN-4", total="1000.00")
        r = self.api_client.post(_url(f, "pagar-completamente"), {}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        f.refresh_from_db()
        self.assertEqual(f.valor_pagado, Decimal("1000.00"))
        self.assertEqual(f.estado_pago, Factura.EstadoPago.PAGADA)

    def test_pagar_completamente_sin_saldo_es_400(self):
        f = _factura("ABN-5", total="1000.00")
        self.api_client.post(_url(f, "pagar-completamente"), {}, format="json")
        r2 = self.api_client.post(_url(f, "pagar-completamente"), {}, format="json")
        self.assertEqual(r2.status_code, 400)
        self.assertEqual(r2.json().get("error"), "sin_saldo")

    def test_abonar_con_proveedor_vinculado_delega_en_cuentas_pagar(self):
        proveedor = Proveedor.objects.create(
            razon_social="Proveedor Fase3", numero_documento="900777013", tipo_documento="NIT"
        )
        f = _factura("ABN-6", naturaleza="COMPRA", total="1000.00", proveedor_uuid=proveedor.uuid)
        r = self.api_client.post(_url(f, "abonar"), {"monto": "600.00"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        f.refresh_from_db()
        self.assertEqual(f.valor_pagado, Decimal("600.00"))
        cxp = CuentasPagar.objects.get(factura_uuid=f.uuid)
        self.assertEqual(cxp.valor_pagado, Decimal("600.00"))

    def test_abonar_sin_proveedor_vinculado_pero_con_emisor_materializa_cxp(self):
        """Simetrico al test de Cartera de arriba: sin `proveedor_uuid` pero con NIT/razon social
        de emisor, se resuelve o crea el Proveedor y se materializa CxP (comportamiento ya
        existente antes de esta sesion -- aqui se cubre explicitamente desde el boton nuevo de
        Factura, que es el punto de entrada que puede saltarselo)."""
        f = _factura("ABN-6B", naturaleza="COMPRA", total="1000.00")
        r = self.api_client.post(_url(f, "abonar"), {"monto": "600.00"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        f.refresh_from_db()
        self.assertEqual(f.valor_pagado, Decimal("600.00"))
        cxp = CuentasPagar.objects.get(factura_uuid=f.uuid)
        self.assertEqual(cxp.valor_pagado, Decimal("600.00"))
        self.assertEqual(cxp.proveedor.numero_documento, "901123299")

    def test_abonar_con_cliente_vinculado_delega_en_cartera(self):
        cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900777014",
            razon_social="Cliente Fase3",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        f = _factura("ABN-7", naturaleza="VENTA", total="1000.00", cliente_uuid=cliente.uuid)
        r = self.api_client.post(_url(f, "abonar"), {"monto": "250.00"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        f.refresh_from_db()
        self.assertEqual(f.valor_pagado, Decimal("250.00"))
        cartera = Cartera.objects.get(factura_uuid=f.uuid)
        self.assertEqual(cartera.valor_pagado, Decimal("250.00"))

    def test_visor_no_puede_abonar(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient

        f = _factura("ABN-8", total="1000.00")
        visor = get_user_model().objects.create_user(
            email="visor_fase3@test.local", password="x-Clave-123", rol="VISOR"
        )
        client = APIClient()
        client.force_authenticate(user=visor)
        r = client.post(_url(f, "abonar"), {"monto": "100.00"}, format="json")
        self.assertEqual(r.status_code, 403)


class PatchEstadoPagoViaAbonoTests(APITestCase):
    """Plan de Cartera (2026-11-11): el pago de una VENTA solo lo escribe Cartera; el PATCH de
    estado_pago/fecha_pago se rechaza. En una COMPRA sigue el camino de siempre."""

    def test_patch_pagada_en_venta_se_rechaza_y_no_toca_la_factura(self):
        f = _factura("PCH-1", total="1000.00")
        r = self.api_client.patch(
            f"{FACTURAS}{f.uuid}/",
            {"estado_pago": "PAGADA", "fecha_pago": "2026-06-10"},
            format="json",
        )
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn("Cartera", str(r.json()))
        f.refresh_from_db()
        self.assertEqual(f.estado_pago, Factura.EstadoPago.NO_PAGADA)
        self.assertEqual(f.valor_pagado, Decimal("0.00"))

    def test_patch_pago_parcial_en_venta_tambien_se_rechaza(self):
        f = _factura("PCH-2", total="1000.00")
        r = self.api_client.patch(
            f"{FACTURAS}{f.uuid}/", {"estado_pago": "PAGO_PARCIAL"}, format="json"
        )
        self.assertEqual(r.status_code, 400, r.content)
        f.refresh_from_db()
        self.assertEqual(f.estado_pago, Factura.EstadoPago.NO_PAGADA)

    def test_reenviar_el_valor_actual_no_es_un_cambio(self):
        f = _factura("PCH-3", total="1000.00")
        r = self.api_client.patch(
            f"{FACTURAS}{f.uuid}/",
            {"estado_pago": "NO_PAGADA", "forma_pago": "Contado"},
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.content)

    def test_patch_pagada_en_compra_sigue_actualizando_valor_pagado(self):
        f = _factura("PCH-4", "COMPRA", total="1000.00")
        r = self.api_client.patch(
            f"{FACTURAS}{f.uuid}/",
            {"estado_pago": "PAGADA", "fecha_pago": "2026-06-10"},
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        f.refresh_from_db()
        self.assertEqual(f.estado_pago, Factura.EstadoPago.PAGADA)
        self.assertEqual(f.valor_pagado, Decimal("1000.00"))
