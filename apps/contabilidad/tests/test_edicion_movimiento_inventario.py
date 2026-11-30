"""
H13-8: editar un movimiento manual de inventario ya contabilizado genera de nuevo su asiento (sin
reversos); si no se puede generar, la edicion se deshace.
"""

from decimal import Decimal

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.contabilidad.integracion.extractores.inventario import ExtractorInventario
from apps.contabilidad.models import AsientoContable, ReglaContable
from apps.inventario.models import MovimientoInventario, Producto
from apps.inventario.services.business_service import KardexService

pytestmark = pytest.mark.django_db
API = "/api/v1/inventario/movimientos/"


@pytest.fixture
def contabilizado(empresa):  # sin Empresa, el sembrado de periodos no crea nada
    for comando in ("seed_cuentas_puc_pymes", "seed_tipos_comprobante", "seed_reglas_contables"):
        call_command(comando, verbosity=0)
    call_command("seed_periodos_contables", year=str(timezone.localdate().year), verbosity=0)
    producto = Producto.objects.create(codigo="H138", nombre="Producto H13-8")
    KardexService.registrar_movimiento(
        producto_id=producto.id,
        tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
        cantidad=Decimal("5"),
        costo_unitario=Decimal("20"),
        observaciones="Ajuste de prueba",
    )
    resultado = ExtractorInventario().contabilizar_pendientes()
    assert not resultado["errores"], resultado
    movimiento = MovimientoInventario.objects.get(producto=producto)
    return movimiento, _asiento(movimiento)


def _asiento(movimiento):
    return AsientoContable.objects.get(
        documento_origen_app="inventario",
        documento_origen_modelo="MovimientoInventario",
        documento_origen_id=movimiento.pk,
    )


def _debe(asiento):
    return sum(m.debe for m in asiento.movimientos.all())


@pytest.mark.parametrize(
    "cambio, total", [({"cantidad": "50"}, 1000), ({"costo_unitario": 30}, 150)]
)
def test_el_asiento_sigue_al_movimiento(api_admin, contabilizado, cambio, total):
    movimiento, anterior = contabilizado
    assert _debe(anterior) == Decimal("100")
    r = api_admin.patch(f"{API}{movimiento.uuid}/", cambio, format="json")
    assert r.status_code == 200, r.content
    nuevo = _asiento(movimiento)
    assert nuevo.pk != anterior.pk and _debe(nuevo) == Decimal(total)
    assert nuevo.estado == anterior.estado


def test_cambiar_solo_las_observaciones_no_toca_el_asiento(api_admin, contabilizado):
    movimiento, anterior = contabilizado
    r = api_admin.patch(f"{API}{movimiento.uuid}/", {"observaciones": "nota"}, format="json")
    assert r.status_code == 200, r.content
    assert _asiento(movimiento).pk == anterior.pk


def test_si_no_se_puede_generar_la_edicion_se_deshace(api_admin, contabilizado):
    movimiento, anterior = contabilizado
    ReglaContable.objects.filter(tipo_transaccion="AJUSTE_INVENTARIO").delete()
    r = api_admin.patch(f"{API}{movimiento.uuid}/", {"cantidad": "50"}, format="json")
    assert r.status_code in (400, 422) and "No se eliminó nada" in str(r.json()), r.content
    movimiento.refresh_from_db()
    assert movimiento.cantidad == Decimal("5")
    assert _asiento(movimiento).pk == anterior.pk
    assert Producto.objects.get(pk=movimiento.producto_id).stock_actual == Decimal("5")


def test_un_movimiento_sin_contabilizar_se_edita_sin_crear_asiento(api_admin, contabilizado):
    movimiento, _ = contabilizado
    otro = KardexService.registrar_movimiento(
        producto_id=movimiento.producto_id,
        tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
        cantidad=Decimal("1"),
        costo_unitario=Decimal("20"),
        observaciones="Ajuste de prueba",
    )
    r = api_admin.patch(f"{API}{otro.uuid}/", {"cantidad": "2"}, format="json")
    assert r.status_code == 200, r.content
    assert not AsientoContable.objects.filter(
        documento_origen_modelo="MovimientoInventario", documento_origen_id=otro.pk
    ).exists()
