"""
Sincronizacion Compras -> Proveedores: al aprobar una Orden de Compra se
genera automaticamente su Cuenta por Pagar (bug real reportado en vivo:
tenant `home` tenia una OrdenCompra sin ninguna CuentasPagar asociada,
porque ningun flujo del sistema llamaba a
CuentasPagarBusinessService.registrar_cuenta_pagar() salvo el endpoint
manual). Decision explicita del usuario: el trigger es la transicion a
estado APROBADA.

CORRECCION 2026-10-06: alcanzar APROBADA ahora requiere pasar por
aplicar_aprobacion_desde_centro() (Centro de Aprobaciones del Dashboard) en
vez de cambiar_estado_orden_compra() directo -- ver docstring de ese
metodo en business_service.py.
"""

from datetime import date, timedelta
from decimal import Decimal

from apps.compras.models import OrdenCompra, PlantillaOrdenCompra
from apps.compras.services.business_service import OrdenCompraBusinessService
from apps.empresa.models import Sede
from apps.proveedores.models import CuentasPagar, Proveedor
from tests.base import SintelTestCase


class SincronizacionCuentasPagarTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.sede = Sede.objects.create(nombre="Sede Sync CxP")
        # plazo_pago_dias distinto del default (30) para que el test no
        # pase "por casualidad" si la fecha_vencimiento se calculara mal.
        self.proveedor = Proveedor.objects.create(
            razon_social="Proveedor Sync CxP",
            numero_documento="SYNC-CXP-1",
            tipo_documento="NIT",
            plazo_pago_dias=45,
        )
        self.plantilla = PlantillaOrdenCompra.objects.create(
            nombre="Plantilla Sync CxP",
            prefijo="SYNCCXP",
            rango_desde=1,
            rango_hasta=1000,
            consecutivo_actual=1,
            vigente=True,
        )
        self.orden = OrdenCompra.objects.create(
            sede=self.sede,
            proveedor=self.proveedor,
            plantilla=self.plantilla,
            fecha=date(2026, 6, 1),
            consecutivo=1,
            numero_documento="SYNCCXP-1",
            estado="BORRADOR",
            subtotal=Decimal("10000.00"),
            impuestos=Decimal("1900.00"),
            total=Decimal("11900.00"),
        )
        self.solicitante = self.perfil

    def test_aprobar_orden_genera_cuenta_por_pagar(self):
        self.assertEqual(CuentasPagar.objects.all().count(), 0)

        ok, orden, code = OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(
            str(self.orden.uuid),
        )
        self.assertTrue(ok, orden)
        self.assertEqual(code, 200)

        cxp = CuentasPagar.objects.get(numero_factura="SYNCCXP-1")
        self.assertEqual(cxp.proveedor_id, self.proveedor.id)
        self.assertEqual(cxp.valor_total, Decimal("11900.00"))
        self.assertEqual(cxp.saldo, Decimal("11900.00"))
        self.assertEqual(cxp.estado_pago, "SIN_PAGO")
        self.assertEqual(cxp.fecha_emision, date(2026, 6, 1))
        self.assertEqual(cxp.fecha_vencimiento, date(2026, 6, 1) + timedelta(days=45))
        self.assertEqual(cxp.orden_compra_uuid, self.orden.uuid)

    def test_reaprobar_es_idempotente_no_duplica(self):
        OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(str(self.orden.uuid))
        OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(str(self.orden.uuid))

        self.assertEqual(
            CuentasPagar.objects.filter(numero_factura="SYNCCXP-1").count(),
            1,
        )

    def test_transicion_a_pendiente_no_genera_cuenta_por_pagar(self):
        ok, orden, code = OrdenCompraBusinessService.cambiar_estado_orden_compra(
            str(self.orden.uuid),
            "PENDIENTE",
            usuario=self.solicitante,
        )
        self.assertTrue(ok, orden)
        self.assertEqual(CuentasPagar.objects.all().count(), 0)

    def test_anular_orden_cierra_cuenta_por_pagar_con_saldo(self):
        """
        CXP-008 (corregido): anular una orden APROBADA con su CxP activa
        (saldo > 0) la marca `anulada=True` -- antes de esta correccion, la
        obligacion quedaba activa pese a anularse el origen.
        """
        OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(str(self.orden.uuid))
        cxp = CuentasPagar.objects.get(numero_factura="SYNCCXP-1")
        self.assertFalse(cxp.anulada)

        ok, orden, code = OrdenCompraBusinessService.cambiar_estado_orden_compra(
            str(self.orden.uuid), "ANULADA"
        )
        self.assertTrue(ok, orden)
        self.assertEqual(code, 200)

        cxp.refresh_from_db()
        self.assertTrue(cxp.anulada)
        # estado_pago/saldo no se tocan a proposito -- la obligacion no se
        # "pago", se cerro por anulacion del origen.
        self.assertEqual(cxp.estado_pago, "SIN_PAGO")
        self.assertEqual(cxp.saldo, Decimal("11900.00"))

    def test_anular_orden_no_marca_cuenta_por_pagar_ya_pagada(self):
        """Una CxP ya PAGADA (saldo 0) no se marca anulada -- no hay nada que reversar."""
        from apps.proveedores.services.business_service import CuentasPagarBusinessService

        OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(str(self.orden.uuid))
        cxp = CuentasPagar.objects.get(numero_factura="SYNCCXP-1")
        CuentasPagarBusinessService.registrar_abono(str(cxp.uuid), Decimal("11900.00"), "")
        cxp.refresh_from_db()
        self.assertEqual(cxp.estado_pago, "PAGADA")

        ok, orden, code = OrdenCompraBusinessService.cambiar_estado_orden_compra(
            str(self.orden.uuid), "ANULADA"
        )
        self.assertTrue(ok, orden)

        cxp.refresh_from_db()
        self.assertFalse(cxp.anulada)
        self.assertEqual(cxp.estado_pago, "PAGADA")

    def test_cxp_anulada_no_admite_nuevos_abonos(self):
        from rest_framework.exceptions import ValidationError

        from apps.proveedores.services.business_service import CuentasPagarBusinessService

        OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(str(self.orden.uuid))
        cxp = CuentasPagar.objects.get(numero_factura="SYNCCXP-1")
        OrdenCompraBusinessService.cambiar_estado_orden_compra(str(self.orden.uuid), "ANULADA")
        cxp.refresh_from_db()
        self.assertTrue(cxp.anulada)

        with self.assertRaises(ValidationError):
            CuentasPagarBusinessService.registrar_abono(str(cxp.uuid), Decimal("100.00"), "")

    def test_cuentas_pagar_anulada_excluida_del_resumen_kpi(self):
        """CuentasPagarSelector.resumen_por_empresa() no cuenta una CxP anulada como deuda."""
        from apps.proveedores.services.selectors import CuentasPagarSelector

        OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(str(self.orden.uuid))
        resumen_antes = CuentasPagarSelector.resumen_por_empresa()
        self.assertEqual(resumen_antes["facturas_pendientes_count"], 1)
        self.assertEqual(resumen_antes["deuda_total_pendiente"], Decimal("11900.00"))

        OrdenCompraBusinessService.cambiar_estado_orden_compra(str(self.orden.uuid), "ANULADA")

        resumen_despues = CuentasPagarSelector.resumen_por_empresa()
        self.assertEqual(resumen_despues["facturas_pendientes_count"], 0)
        self.assertEqual(resumen_despues["deuda_total_pendiente"], Decimal("0"))
