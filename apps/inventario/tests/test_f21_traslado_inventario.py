"""
F21: Traslado de Inventario entre Sedes. SOLICITADO -> APROBADO -> EN_TRANSITO
-> RECIBIDO, generando TRASLADO_SALIDA/TRASLADO_ENTRADA via KardexService
(nunca modificando MovimientoInventario.sede directamente).
"""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from apps.empresa.models import Sede
from apps.inventario.models import MovimientoInventario, Producto, TrasladoInventario
from apps.inventario.services.business_service import (
    KardexService,
    TrasladoInventarioService,
)
from apps.inventario.services.selectors import StockPorSedeSelector
from tests.base import SintelTestCase


class TrasladoInventarioF21TestsBase(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.bogota = Sede.objects.create(nombre="Bogota F21")
        self.barranquilla = Sede.objects.create(nombre="Barranquilla F21")
        self.producto = Producto.objects.create(
            codigo="PROD-TRASLADO",
            nombre="Producto Traslado",
            stock_actual=Decimal("0"),
        )
        # Stock inicial: Bogota=100, Barranquilla=20 (via entradas de ajuste directas).
        KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
            cantidad=Decimal("100"),
            sede_id=self.bogota.id,
        )
        KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
            cantidad=Decimal("20"),
            sede_id=self.barranquilla.id,
        )

        from apps.perfil.models import Perfil
        from apps.usuarios.models import User

        # I-09: quien solicita no aprueba su propio traslado
        usuario_aprobador = User.objects.create_user(
            username="aprobador_f21", email="aprobador_f21@sintel.net.co", password="x", rol="ADMIN"
        )
        self.aprobador, _ = Perfil.objects.get_or_create(user=usuario_aprobador)

    def _stock(self, sede):
        return StockPorSedeSelector.calcular_stock_sede(self.producto.id, sede.id)


class TrasladoHappyPathTests(TrasladoInventarioF21TestsBase):
    def test_flujo_completo_bogota_a_barranquilla_30_unidades(self):
        self.assertEqual(self._stock(self.bogota), Decimal("100"))
        self.assertEqual(self._stock(self.barranquilla), Decimal("20"))
        self.assertEqual(self.producto.stock_actual, Decimal("0"))  # aun no recalculado en memoria

        traslado = TrasladoInventarioService.solicitar(
            producto_id=self.producto.id,
            cantidad=Decimal("30"),
            sede_origen_id=self.bogota.id,
            sede_destino_id=self.barranquilla.id,
            usuario_id=self.perfil.id,
            motivo="Reabastecimiento",
        )
        self.assertEqual(traslado.estado, TrasladoInventario.Estado.SOLICITADO)

        traslado = TrasladoInventarioService.aprobar(
            traslado_uuid=traslado.uuid,
            usuario_id=self.aprobador.id,
        )
        self.assertEqual(traslado.estado, TrasladoInventario.Estado.APROBADO)

        traslado = TrasladoInventarioService.enviar(traslado_uuid=traslado.uuid)
        self.assertEqual(traslado.estado, TrasladoInventario.Estado.EN_TRANSITO)

        # Durante el transito: Bogota=70, en_transito=30, Barranquilla=20 (total=120, sin doble conteo).
        self.assertEqual(self._stock(self.bogota), Decimal("70"))
        self.assertEqual(self._stock(self.barranquilla), Decimal("20"))
        en_transito = StockPorSedeSelector.calcular_en_transito(self.producto.id)
        self.assertEqual(en_transito, Decimal("30"))

        self.producto.refresh_from_db()
        # global (100+20 de las entradas de ajuste del setUp) no cambia por el traslado interno.
        self.assertEqual(self.producto.stock_actual, Decimal("120"))

        traslado = TrasladoInventarioService.recibir(
            traslado_uuid=traslado.uuid,
            usuario_id=self.perfil.id,
        )
        self.assertEqual(traslado.estado, TrasladoInventario.Estado.RECIBIDO)

        # Despues de la recepcion: Bogota=70, Barranquilla=50.
        self.assertEqual(self._stock(self.bogota), Decimal("70"))
        self.assertEqual(self._stock(self.barranquilla), Decimal("50"))
        en_transito = StockPorSedeSelector.calcular_en_transito(self.producto.id)
        self.assertEqual(en_transito, Decimal("0"))

        salidas = MovimientoInventario.objects.filter(
            tipo=MovimientoInventario.TipoMovimiento.TRASLADO_SALIDA,
        )
        entradas = MovimientoInventario.objects.filter(
            tipo=MovimientoInventario.TipoMovimiento.TRASLADO_ENTRADA,
        )
        self.assertEqual(salidas.count(), 1)
        self.assertEqual(entradas.count(), 1)
        self.assertEqual(salidas.first().documento_origen_id, traslado.id)
        self.assertEqual(entradas.first().documento_origen_id, traslado.id)


class TrasladoValidacionesTests(TrasladoInventarioF21TestsBase):
    def test_sede_origen_igual_destino_es_rechazado(self):
        with self.assertRaises(ValidationError):
            TrasladoInventarioService.solicitar(
                producto_id=self.producto.id,
                cantidad=Decimal("10"),
                sede_origen_id=self.bogota.id,
                sede_destino_id=self.bogota.id,
                usuario_id=self.perfil.id,
            )

    def test_cantidad_mayor_a_stock_disponible_en_origen_es_rechazado_al_solicitar(self):
        with self.assertRaises(ValidationError):
            TrasladoInventarioService.solicitar(
                producto_id=self.producto.id,
                cantidad=Decimal("500"),
                sede_origen_id=self.bogota.id,
                sede_destino_id=self.barranquilla.id,
                usuario_id=self.perfil.id,
            )

    def test_stock_que_baja_despues_de_aprobar_es_rechazado_al_enviar(self):
        traslado = TrasladoInventarioService.solicitar(
            producto_id=self.producto.id,
            cantidad=Decimal("80"),
            sede_origen_id=self.bogota.id,
            sede_destino_id=self.barranquilla.id,
            usuario_id=self.perfil.id,
        )
        traslado = TrasladoInventarioService.aprobar(
            traslado_uuid=traslado.uuid,
            usuario_id=self.aprobador.id,
        )
        # entre la aprobacion y el envio la sede origen consume stock
        KardexService.registrar_movimiento(
            producto_id=self.producto.id,
            tipo=MovimientoInventario.TipoMovimiento.SALIDA_CONSUMO,
            cantidad=Decimal("50"),
            sede_id=self.bogota.id,
        )
        with self.assertRaises(ValidationError):
            TrasladoInventarioService.enviar(traslado_uuid=traslado.uuid)

    def test_el_solicitante_no_aprueba_su_propio_traslado(self):
        traslado = TrasladoInventarioService.solicitar(
            producto_id=self.producto.id,
            cantidad=Decimal("10"),
            sede_origen_id=self.bogota.id,
            sede_destino_id=self.barranquilla.id,
            usuario_id=self.perfil.id,
        )
        with self.assertRaises(ValidationError):
            TrasladoInventarioService.aprobar(
                traslado_uuid=traslado.uuid,
                usuario_id=self.perfil.id,
            )

        # No debe haber generado ningun movimiento de salida.
        self.assertEqual(
            MovimientoInventario.objects.filter(
                tipo=MovimientoInventario.TipoMovimiento.TRASLADO_SALIDA,
            ).count(),
            0,
        )

    # Sede inexistente: ver test_no_se_puede_trasladar_a_sede_inexistente al final.

    def test_enviar_sin_aprobar_es_rechazado(self):
        traslado = TrasladoInventarioService.solicitar(
            producto_id=self.producto.id,
            cantidad=Decimal("10"),
            sede_origen_id=self.bogota.id,
            sede_destino_id=self.barranquilla.id,
            usuario_id=self.perfil.id,
        )
        with self.assertRaises(ValidationError):
            TrasladoInventarioService.enviar(traslado_uuid=traslado.uuid)

    def test_cancelar_en_transito_es_rechazado(self):
        traslado = TrasladoInventarioService.solicitar(
            producto_id=self.producto.id,
            cantidad=Decimal("10"),
            sede_origen_id=self.bogota.id,
            sede_destino_id=self.barranquilla.id,
            usuario_id=self.perfil.id,
        )
        traslado = TrasladoInventarioService.aprobar(
            traslado_uuid=traslado.uuid,
            usuario_id=self.aprobador.id,
        )
        traslado = TrasladoInventarioService.enviar(traslado_uuid=traslado.uuid)
        with self.assertRaises(ValidationError):
            TrasladoInventarioService.cancelar(traslado_uuid=traslado.uuid)

    def test_cancelar_en_solicitado_es_permitido(self):
        traslado = TrasladoInventarioService.solicitar(
            producto_id=self.producto.id,
            cantidad=Decimal("10"),
            sede_origen_id=self.bogota.id,
            sede_destino_id=self.barranquilla.id,
            usuario_id=self.perfil.id,
        )
        traslado = TrasladoInventarioService.cancelar(traslado_uuid=traslado.uuid)
        self.assertEqual(traslado.estado, TrasladoInventario.Estado.CANCELADO)


class TrasladoIdempotenciaTests(TrasladoInventarioF21TestsBase):
    def _traslado_en_transito(self):
        traslado = TrasladoInventarioService.solicitar(
            producto_id=self.producto.id,
            cantidad=Decimal("15"),
            sede_origen_id=self.bogota.id,
            sede_destino_id=self.barranquilla.id,
            usuario_id=self.perfil.id,
        )
        traslado = TrasladoInventarioService.aprobar(
            traslado_uuid=traslado.uuid,
            usuario_id=self.aprobador.id,
        )
        return TrasladoInventarioService.enviar(traslado_uuid=traslado.uuid)

    def test_enviar_dos_veces_no_duplica_movimiento_salida(self):
        traslado = self._traslado_en_transito()
        traslado2 = TrasladoInventarioService.enviar(traslado_uuid=traslado.uuid)
        self.assertEqual(traslado2.estado, TrasladoInventario.Estado.EN_TRANSITO)
        self.assertEqual(
            MovimientoInventario.objects.filter(
                tipo=MovimientoInventario.TipoMovimiento.TRASLADO_SALIDA,
            ).count(),
            1,
        )

    def test_recibir_dos_veces_no_duplica_movimiento_entrada(self):
        traslado = self._traslado_en_transito()
        traslado = TrasladoInventarioService.recibir(
            traslado_uuid=traslado.uuid,
            usuario_id=self.perfil.id,
        )
        traslado2 = TrasladoInventarioService.recibir(
            traslado_uuid=traslado.uuid,
            usuario_id=self.perfil.id,
        )
        self.assertEqual(traslado2.estado, TrasladoInventario.Estado.RECIBIDO)
        self.assertEqual(
            MovimientoInventario.objects.filter(
                tipo=MovimientoInventario.TipoMovimiento.TRASLADO_ENTRADA,
            ).count(),
            1,
        )


@pytest.mark.django_db
def test_no_se_puede_trasladar_a_sede_inexistente(empresa):
    """La sede destino debe existir (validacion de existencia del servicio)."""
    sede_origen = Sede.objects.create(nombre="Origen F21")
    producto = Producto.objects.create(codigo="F21-PROD", nombre="Producto F21")

    # usuario_id=None: la validacion de sede falla antes de persistir el traslado.
    with pytest.raises(ValidationError):
        TrasladoInventarioService.solicitar(
            producto_id=producto.id,
            cantidad=Decimal("5"),
            sede_origen_id=sede_origen.id,
            sede_destino_id=sede_origen.id + 999999,
            usuario_id=None,
        )
