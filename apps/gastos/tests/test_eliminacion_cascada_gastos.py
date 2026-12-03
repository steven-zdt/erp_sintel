"""Eliminacion en cascada de gastos y resoluciones (lote B3, decisiones del usuario 2026-11-30)."""

from decimal import Decimal

import pytest

from apps.core.eliminacion import eliminar_en_cascada
from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.proveedores.models import Proveedor

pytestmark = pytest.mark.django_db


def _resolucion(vigente=True):
    return ResolucionDIAN.objects.create(
        numero_resolucion="RES-CAS-1",
        prefijo="DS",
        rango_desde=1,
        rango_hasta=100,
        fecha_resolucion="2026-01-01",
        fecha_inicio="2026-01-01",
        fecha_fin="2027-01-01",
        vigente=vigente,
    )


def _gasto(resolucion, consecutivo=7):
    proveedor, _ = Proveedor.objects.get_or_create(
        numero_documento="900666001",
        defaults={"razon_social": "Proveedor gasto cascada", "tipo_documento": "NIT"},
    )
    return DocumentoSoporte.objects.create(
        resolucion_dian=resolucion,
        consecutivo=consecutivo,
        proveedor=proveedor,
        fecha="2026-05-07",
        numero_documento_proveedor=f"F-{consecutivo}",
        subtotal=Decimal("1000"),
        total=Decimal("1000"),
    )


def test_borrar_la_resolucion_conserva_los_gastos_con_su_numero():
    resolucion = _resolucion()
    gasto = _gasto(resolucion)
    numero_antes = gasto.numero_documento

    resumen = eliminar_en_cascada(resolucion)

    assert not ResolucionDIAN.objects.exists()
    gasto.refresh_from_db()
    assert gasto.resolucion_dian_id is None
    assert gasto.prefijo_conservado == "DS"
    assert gasto.consecutivo == 7
    assert gasto.numero_documento == numero_antes
    assert any("Se conservan 1 gasto" in aviso for aviso in resumen["avisos"]), resumen
    assert any("resolución vigente" in aviso for aviso in resumen["avisos"]), resumen


def test_borrar_un_gasto_no_toca_la_resolucion():
    resolucion = _resolucion(vigente=False)
    gasto = _gasto(resolucion)

    eliminar_en_cascada(gasto)

    assert not DocumentoSoporte.objects.exists()
    assert ResolucionDIAN.objects.filter(pk=resolucion.pk).exists()
