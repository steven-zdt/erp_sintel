"""Los valores que Proyectos toma de una cotizacion vinculada son EXACTAMENTE los de la cotizacion:
mismos que da su formula unica (apps/core/aiu.py), con o sin AIU, y una cotizacion cuyos valores guardados
no cuadran no se vincula ni se sincroniza."""

import datetime as dt
from decimal import Decimal

import pytest

from apps.cotizaciones.models import Cotizacion, CotizacionItem
from apps.cotizaciones.services import CotizacionService
from apps.cotizaciones.services.item_service import CotizacionItemBusinessService as Items
from apps.proyectos.models import Proyecto
from apps.proyectos.services.cotizacion_planeacion_service import (
    ProyectoCotizacionPlaneacionService as Planeacion,
)

pytestmark = pytest.mark.django_db


def _cotizacion(numero, **extra):
    cot = Cotizacion.objects.create(
        numero_cotizacion=numero,
        codigo_unico=numero,
        fecha_vencimiento=dt.date.today(),
        estado=Cotizacion.Estado.APROBADA,
        iva_porcentaje=Decimal("19"),
        **extra,
    )
    for orden, (tipo, cantidad, costo, utilidad) in enumerate(
        [("PRODUCTO", "2", "500000", "20"), ("SERVICIO", "1", "300000", "10")]
    ):
        precio, subtotal = Items.calcular_precios(
            Decimal(cantidad), Decimal(costo), Decimal(utilidad)
        )
        CotizacionItem.objects.create(
            cotizacion=cot,
            tipo_item=tipo,
            descripcion=f"{tipo} {orden}",
            cantidad=Decimal(cantidad),
            costo_unitario=Decimal(costo),
            porcentaje_utilidad=Decimal(utilidad),
            precio_unitario_venta=precio,
            subtotal_linea=subtotal,
            orden=orden,
        )
    CotizacionService.calcular_totales(cot.id)
    cot.refresh_from_db()
    return cot


def _proyecto(nombre="Proyecto valores"):
    return Proyecto.objects.create(nombre=nombre, fase_actual="PLANEACION")


def _valor_antes_iva(proyecto):
    return Decimal(Planeacion.obtener_resumen_cotizacion(proyecto)["cotizacion"]["valor_antes_iva"])


def test_cotizacion_normal_con_porcentajes_aiu_cargados_no_se_infla():
    """Antes se sumaban A/I/U aunque la cotizacion no aplicara AIU (el modelo los ignora)."""
    cot = _cotizacion(
        "VAL-001",
        aplica_aiu=False,
        porcentaje_aiu_admin=Decimal("10"),
        porcentaje_aiu_imprevistos=Decimal("5"),
        porcentaje_aiu_utilidad=Decimal("5"),
    )
    proyecto = _proyecto()
    ok, _res, status = Planeacion.vincular_cotizacion(proyecto=proyecto, cotizacion_uuid=cot.uuid)
    assert ok and status == 200
    assert _valor_antes_iva(proyecto) == Decimal("1530000.00")  # solo los items
    datos = Planeacion.obtener_resumen_cotizacion(proyecto)["cotizacion"]
    assert datos["valores_exactos"] and datos["diferencias"] == []
    assert Decimal(datos["total_con_iva"]) == cot.total_con_impuestos


def test_cotizacion_con_aiu_coincide_con_la_formula_de_la_cotizacion():
    cot = _cotizacion(
        "VAL-002",
        aplica_aiu=True,
        porcentaje_aiu_admin=Decimal("10"),
        porcentaje_aiu_imprevistos=Decimal("5"),
        porcentaje_aiu_utilidad=Decimal("5"),
    )
    proyecto = _proyecto("Proyecto AIU")
    Planeacion.vincular_cotizacion(proyecto=proyecto, cotizacion_uuid=cot.uuid)
    resumen = CotizacionService.resumen(cot)
    datos = Planeacion.obtener_resumen_cotizacion(proyecto)["cotizacion"]
    assert (
        Decimal(datos["valor_antes_iva"])
        == resumen["total"] - resumen["iva"]
        == Decimal("1836000.00")
    )
    assert Decimal(datos["administracion"]) == resumen["admin"]
    assert Decimal(datos["imprevistos"]) == resumen["imprevistos"]
    assert Decimal(datos["utilidad"]) == resumen["utilidad"]
    assert Decimal(datos["iva"]) == resumen["iva"]
    assert Decimal(datos["total_con_iva"]) == cot.total_con_impuestos


def test_total_guardado_distinto_a_la_formula_no_se_vincula():
    cot = _cotizacion("VAL-003")
    Cotizacion.objects.filter(pk=cot.pk).update(total_con_impuestos=Decimal("244148.76"))
    proyecto = _proyecto("Proyecto bloqueado")
    ok, res, status = Planeacion.vincular_cotizacion(proyecto=proyecto, cotizacion_uuid=cot.uuid)
    assert not ok and status == 422
    assert res["error"] == "cotizacion_valores_inconsistentes"
    assert res["diferencias"]
    proyecto.refresh_from_db()
    assert proyecto.cotizacion_id is None


def test_item_alterado_no_se_sincroniza():
    cot = _cotizacion("VAL-004")
    proyecto = _proyecto("Proyecto sync")
    ok, _res, _st = Planeacion.vincular_cotizacion(proyecto=proyecto, cotizacion_uuid=cot.uuid)
    assert ok
    item = cot.items.first()
    CotizacionItem.objects.filter(pk=item.pk).update(subtotal_linea=item.subtotal_linea + 1000)
    ok, res, status = Planeacion.sincronizar_costos(proyecto=proyecto)
    assert not ok and status == 422
    assert res["error"] == "cotizacion_valores_inconsistentes"


def test_sincronizar_copia_el_costo_exacto_de_cada_item():
    from apps.proyectos.models import ItemPresupuestoProyecto

    cot = _cotizacion("VAL-005")
    proyecto = _proyecto("Proyecto costos")
    Planeacion.vincular_cotizacion(proyecto=proyecto, cotizacion_uuid=cot.uuid)
    ok, _res, status = Planeacion.sincronizar_costos(proyecto=proyecto)
    assert ok and status == 200
    for item in cot.items.all():
        p = ItemPresupuestoProyecto.objects.get(proyecto=proyecto, cotizacion_item_uuid=item.uuid)
        assert p.cantidad == item.cantidad
        assert p.valor_unitario == item.costo_unitario
        assert p.subtotal == item.cantidad * item.costo_unitario
