"""
Tests directos de KardexService (motor de stock, SSoT del modulo Inventario).

Gap real confirmado en FASE 49/50 de la mision de modernizacion (2026-08-27,
docs/inventario/INVENTARIO_BASELINE.md): existian 24 tests en el modulo pero
ninguno ejercitaba KardexService.registrar_movimiento()/actualizar_movimiento()/
eliminar_movimiento()/registrar_movimiento_activo() directamente -- el motor
de stock del modulo no tenia cobertura propia, solo se ejercitaba
indirectamente via F21 (traslados) y algunos tests de otras apps (ventas,
compras, facturas) que lo consumen.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.inventario.models import ActivoFijo, MovimientoInventario, Producto
from apps.inventario.services.business_service import KardexService
from tests.base import SintelTestCase


class KardexServiceStockCalculationTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.producto = Producto.objects.create(
            codigo="KDX-001",
            nombre="Producto Kardex",
        )

    def test_registrar_entrada_incrementa_stock(self):
        KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_COMPRA,
            cantidad=Decimal("10"),
        )
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock_actual, Decimal("10.000"))

    def test_registrar_salida_decrementa_stock(self):
        KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_COMPRA,
            cantidad=Decimal("10"),
        )
        KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.SALIDA_VENTA,
            cantidad=Decimal("4"),
        )
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock_actual, Decimal("6.000"))

    def test_salida_sin_costo_se_valora_al_costo_promedio(self):
        # Fase 3: una baja manual sin costo quedaba en 0 y el Modelo Pull
        # generaba un asiento vacio que fallaba en cada corrida.
        self.producto.costo_promedio = Decimal("1500.00")
        self.producto.save()
        KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_COMPRA,
            cantidad=Decimal("10"),
            costo_unitario=Decimal("1500.00"),
        )
        baja = KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.SALIDA_BAJA,
            cantidad=Decimal("2"),
        )
        self.assertEqual(baja.costo_unitario, Decimal("1500.00"))

    def test_salida_con_costo_explicito_lo_conserva(self):
        self.producto.costo_promedio = Decimal("1500.00")
        self.producto.save()
        KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_COMPRA,
            cantidad=Decimal("10"),
        )
        consumo = KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.SALIDA_CONSUMO,
            cantidad=Decimal("1"),
            costo_unitario=Decimal("1200.00"),
        )
        self.assertEqual(consumo.costo_unitario, Decimal("1200.00"))

    def test_entrada_sin_costo_no_toma_el_promedio(self):
        self.producto.costo_promedio = Decimal("1500.00")
        self.producto.save()
        entrada = KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
            cantidad=Decimal("1"),
        )
        self.assertEqual(entrada.costo_unitario, Decimal("0"))

    def _registrar(self, tipo, cantidad, costo="0"):
        return KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=tipo,
            cantidad=Decimal(cantidad),
            costo_unitario=Decimal(costo),
        )

    def test_entradas_con_costo_recalculan_el_promedio_ponderado(self):
        TM = MovimientoInventario.TipoMovimiento
        self._registrar(TM.ENTRADA_COMPRA, "10", "1000")
        self._registrar(TM.ENTRADA_COMPRA, "5", "1600")
        self.producto.refresh_from_db()
        # (10 * 1000 + 5 * 1600) / 15
        self.assertEqual(self.producto.costo_promedio, Decimal("1200.00"))

        salida = self._registrar(TM.SALIDA_VENTA, "3")
        self.assertEqual(salida.costo_unitario, Decimal("1200.00"))
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.costo_promedio, Decimal("1200.00"))

    def test_entrada_sin_costo_no_mueve_el_promedio(self):
        TM = MovimientoInventario.TipoMovimiento
        self._registrar(TM.ENTRADA_COMPRA, "10", "1000")
        self._registrar(TM.ENTRADA_AJUSTE, "10")
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.costo_promedio, Decimal("1000.00"))

    def test_entrada_sin_stock_previo_toma_su_costo(self):
        # El promedio manual anterior no pesa si no hay unidades que lo respalden.
        self.producto.costo_promedio = Decimal("9999.00")
        self.producto.save()
        self._registrar(MovimientoInventario.TipoMovimiento.ENTRADA_COMPRA, "4", "2500")
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.costo_promedio, Decimal("2500.00"))

    def test_salida_con_stock_insuficiente_es_rechazada(self):
        with self.assertRaises(ValidationError):
            KardexService.registrar_movimiento(
                producto_id=self.producto.id,
                tipo=MovimientoInventario.TipoMovimiento.SALIDA_VENTA,
                cantidad=Decimal("1"),
            )
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock_actual, Decimal("0.000"))
        self.assertFalse(MovimientoInventario.objects.filter(producto=self.producto).exists())

    def test_cantidad_cero_o_negativa_es_rechazada(self):
        with self.assertRaises(ValidationError):
            KardexService.registrar_movimiento(
                producto_id=self.producto.id,
                tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
                cantidad=Decimal("0"),
            )
        with self.assertRaises(ValidationError):
            KardexService.registrar_movimiento(
                producto_id=self.producto.id,
                tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
                cantidad=Decimal("-5"),
            )

    def test_tipo_invalido_es_rechazado(self):
        with self.assertRaises(ValidationError):
            KardexService.registrar_movimiento(
                producto_id=self.producto.id,
                tipo="TIPO_QUE_NO_EXISTE",
                cantidad=Decimal("1"),
            )

    def test_producto_inactivo_no_admite_movimientos(self):
        self.producto.activo = False
        self.producto.save(update_fields=["activo"])
        with self.assertRaises(ValidationError):
            KardexService.registrar_movimiento(
                producto_id=self.producto.id,
                tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
                cantidad=Decimal("1"),
            )

    def test_producto_inexistente_es_rechazado(self):
        with self.assertRaises(ValidationError):
            KardexService.registrar_movimiento(
                producto_id=self.producto.id + 999999,
                tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
                cantidad=Decimal("1"),
            )

    def test_calcular_stock_es_entradas_menos_salidas(self):
        for tipo, cantidad in [
            (MovimientoInventario.TipoMovimiento.ENTRADA_COMPRA, "20"),
            (MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE, "5"),
            (MovimientoInventario.TipoMovimiento.SALIDA_VENTA, "8"),
            (MovimientoInventario.TipoMovimiento.SALIDA_CONSUMO, "2"),
        ]:
            KardexService.registrar_movimiento(
                producto_id=self.producto.id,
                tipo=tipo,
                cantidad=Decimal(cantidad),
            )
        # 20 + 5 - 8 - 2 = 15
        self.assertEqual(KardexService.calcular_stock(self.producto.id), Decimal("15"))


class KardexServiceMutationTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.producto = Producto.objects.create(
            codigo="KDX-002",
            nombre="Producto Kardex Mut",
        )
        self.movimiento = KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_COMPRA,
            cantidad=Decimal("10"),
        )

    def test_actualizar_movimiento_recalcula_stock(self):
        KardexService.actualizar_movimiento(
            movimiento=self.movimiento,
            nueva_cantidad=Decimal("25"),
        )
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock_actual, Decimal("25.000"))

    def test_actualizar_movimiento_cantidad_no_positiva_es_rechazada(self):
        with self.assertRaises(ValidationError):
            KardexService.actualizar_movimiento(
                movimiento=self.movimiento,
                nueva_cantidad=Decimal("0"),
            )

    def test_eliminar_movimiento_recalcula_stock(self):
        KardexService.eliminar_movimiento(movimiento=self.movimiento)
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock_actual, Decimal("0.000"))
        self.assertFalse(MovimientoInventario.objects.filter(pk=self.movimiento.pk).exists())


class KardexServiceActivoFijoTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.activo = ActivoFijo.objects.create(
            codigo="ACT-KDX-001",
            nombre="Laptop Kardex Test",
        )

    def test_asignacion_responsable_no_cambia_estado(self):
        KardexService.registrar_movimiento_activo(
            activo_fijo_id=self.activo.id,
            tipo=MovimientoInventario.TipoMovimiento.ASIGNACION_RESPONSABLE,
        )
        self.activo.refresh_from_db()
        self.assertEqual(self.activo.estado, ActivoFijo.Estado.ACTIVO)

    def test_traslado_a_mantenimiento_cambia_estado(self):
        KardexService.registrar_movimiento_activo(
            activo_fijo_id=self.activo.id,
            tipo=MovimientoInventario.TipoMovimiento.TRASLADO_MANTENIMIENTO,
        )
        self.activo.refresh_from_db()
        self.assertEqual(self.activo.estado, ActivoFijo.Estado.MANTENIMIENTO)

    def test_retorno_de_mantenimiento_vuelve_a_activo(self):
        self.activo.estado = ActivoFijo.Estado.MANTENIMIENTO
        self.activo.save(update_fields=["estado"])
        KardexService.registrar_movimiento_activo(
            activo_fijo_id=self.activo.id,
            tipo=MovimientoInventario.TipoMovimiento.RETORNO_MANTENIMIENTO,
        )
        self.activo.refresh_from_db()
        self.assertEqual(self.activo.estado, ActivoFijo.Estado.ACTIVO)

    def test_baja_de_activo_cambia_estado_a_baja(self):
        KardexService.registrar_movimiento_activo(
            activo_fijo_id=self.activo.id,
            tipo=MovimientoInventario.TipoMovimiento.SALIDA_BAJA_ACTIVO,
        )
        self.activo.refresh_from_db()
        self.assertEqual(self.activo.estado, ActivoFijo.Estado.BAJA)

    def test_tipo_de_producto_es_rechazado_para_activo(self):
        with self.assertRaises(ValidationError):
            KardexService.registrar_movimiento_activo(
                activo_fijo_id=self.activo.id,
                tipo=MovimientoInventario.TipoMovimiento.ENTRADA_COMPRA,
            )

    def test_activo_inexistente_es_rechazado(self):
        with self.assertRaises(ValidationError):
            KardexService.registrar_movimiento_activo(
                activo_fijo_id=self.activo.id + 999999,
                tipo=MovimientoInventario.TipoMovimiento.ASIGNACION_RESPONSABLE,
            )
