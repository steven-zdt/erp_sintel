"""
INV-013 (CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md / memoria.md 2026-11-06): un
ajuste manual de stock (ENTRADA_AJUSTE/SALIDA_BAJA) se podia registrar sin
observaciones y sin que `MovimientoInventario` guardara quien lo hizo.

Corregido con 2 piezas: (1) `MovimientoInventario.creado_por` (FK a Perfil,
puesto por KardexService cuando `gobernar=True`); (2) migracion de datos
0004 que activa `requisitos.observaciones=True` en las plantillas vigentes
de ENTRADA_AJUSTE/SALIDA_BAJA/SALIDA_BAJA_ACTIVO -- el mecanismo de "campo
requerido por plantilla" ya existia (GobernanzaMovimiento.validar()), solo
no estaba activado por defecto para estos 3 tipos.
"""

from decimal import Decimal

from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.inventario.models import ActivoFijo, MovimientoInventario, Producto
from apps.inventario.services.business_service import KardexService
from tests.base import SintelTestCase


class Inv013AutorYMotivoAjustesTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.producto = Producto.objects.create(codigo="INV013-001", nombre="Producto INV-013")

    def test_ajuste_manual_sin_observaciones_es_rechazado(self):
        with self.assertRaises(ValidationError):
            KardexService.registrar_movimiento(
                producto_id=self.producto.id,
                tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
                cantidad=Decimal("5"),
                gobernar=True,
                creado_por=self.perfil,
            )

    def test_baja_manual_sin_observaciones_es_rechazada(self):
        KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_COMPRA,
            cantidad=Decimal("10"),
        )
        with self.assertRaises(ValidationError):
            KardexService.registrar_movimiento(
                producto_id=self.producto.id,
                tipo=MovimientoInventario.TipoMovimiento.SALIDA_BAJA,
                cantidad=Decimal("2"),
                gobernar=True,
                creado_por=self.perfil,
            )

    def test_ajuste_automatico_sin_gobernar_no_exige_observaciones(self):
        """Un bridge automatico (gobernar=False) no pasa por la validacion de plantilla."""
        movimiento = KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
            cantidad=Decimal("5"),
        )
        self.assertIsNone(movimiento.creado_por)

    def test_ajuste_manual_con_observaciones_guarda_autor(self):
        movimiento = KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
            cantidad=Decimal("5"),
            observaciones="Conteo fisico de fin de mes.",
            gobernar=True,
            creado_por=self.perfil,
        )
        self.assertEqual(movimiento.creado_por_id, self.perfil.id)

    def test_baja_activo_sin_observaciones_es_rechazada(self):
        activo = ActivoFijo.objects.create(codigo="AF-INV013-1", nombre="Activo INV-013")
        with self.assertRaises(ValidationError):
            KardexService.registrar_movimiento_activo(
                activo_fijo_id=activo.id,
                tipo=MovimientoInventario.TipoMovimiento.SALIDA_BAJA_ACTIVO,
                gobernar=True,
                creado_por=self.perfil,
            )

    def test_baja_activo_con_observaciones_guarda_autor(self):
        activo = ActivoFijo.objects.create(codigo="AF-INV013-2", nombre="Activo INV-013 (2)")
        movimiento = KardexService.registrar_movimiento_activo(
            activo_fijo_id=activo.id,
            tipo=MovimientoInventario.TipoMovimiento.SALIDA_BAJA_ACTIVO,
            observaciones="Equipo dañado sin reparacion posible.",
            gobernar=True,
            creado_por=self.perfil,
        )
        self.assertEqual(movimiento.creado_por_id, self.perfil.id)

    def test_api_ajuste_sin_observaciones_400(self):
        resp = self.api_client.post(
            "/api/v1/inventario/movimientos/",
            {
                "producto": self.producto.id,
                "tipo": MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
                "cantidad": "3",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)

    def test_api_ajuste_con_observaciones_guarda_autor_del_request(self):
        resp = self.api_client.post(
            "/api/v1/inventario/movimientos/",
            {
                "producto": self.producto.id,
                "tipo": MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
                "cantidad": "3",
                "observaciones": "Ajuste por conteo fisico.",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)
        movimiento = MovimientoInventario.objects.get(uuid=resp.data["id"])
        self.assertEqual(movimiento.creado_por_id, self.perfil.id)
        self.assertTrue(resp.data["creado_por_nombre"])
