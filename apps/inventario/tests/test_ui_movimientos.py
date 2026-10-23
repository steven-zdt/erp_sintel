"""UI de Movimientos: el historial unificado se puede filtrar por tipo de elemento."""

from decimal import Decimal

import pytest

from apps.inventario.models import (
    ActivoFijo,
    HistorialServicio,
    MovimientoInventario,
    Producto,
    Servicio,
)

pytestmark = pytest.mark.django_db

TIMELINE = "/api/v1/inventario/movimientos/timeline/"


@pytest.fixture
def historial():
    producto = Producto.objects.create(
        codigo="MOV-P", nombre="Producto mov", unidad="UND", precio_venta=Decimal("10")
    )
    activo = ActivoFijo.objects.create(
        codigo="MOV-A", nombre="Activo mov", costo_adquisicion=Decimal("1000")
    )
    servicio = Servicio.objects.create(
        codigo="MOV-S", nombre="Servicio mov", precio_venta=Decimal("5")
    )
    MovimientoInventario.objects.create(
        producto=producto, tipo="ENTRADA_AJUSTE", cantidad=Decimal("2"), costo_unitario=Decimal("1")
    )
    MovimientoInventario.objects.create(
        activo_fijo=activo, tipo="SALIDA_BAJA_ACTIVO", cantidad=Decimal("1")
    )
    HistorialServicio.objects.create(
        servicio=servicio, cantidad=Decimal("1"), valor_cobrado=Decimal("5")
    )


def _modulos(api, **params):
    resp = api.get(TIMELINE, params)
    assert resp.status_code == 200, resp.content
    return sorted(fila["modulo_origen"] for fila in resp.json()["results"])


def test_sin_filtro_trae_los_tres_tipos(api_admin, historial):
    assert _modulos(api_admin) == ["ACTIVO_FIJO", "PRODUCTO", "SERVICIO"]


@pytest.mark.parametrize("modulo", ["PRODUCTO", "ACTIVO_FIJO", "SERVICIO"])
def test_el_filtro_deja_solo_ese_tipo(api_admin, historial, modulo):
    assert _modulos(api_admin, modulo=modulo) == [modulo]


def test_un_tipo_desconocido_no_filtra(api_admin, historial):
    assert len(_modulos(api_admin, modulo="OTRO")) == 3
