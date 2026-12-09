"""Utilidad de la cotizacion organizada y resumida, e integridad de sus valores guardados."""

import datetime as dt
from decimal import Decimal

import pytest

from apps.cotizaciones.models import Cotizacion, CotizacionItem
from apps.cotizaciones.services import CotizacionService
from apps.cotizaciones.services.item_service import CotizacionItemBusinessService as Items

pytestmark = pytest.mark.django_db


def _cotizacion(numero, items, aiu=None, **extra):
    campos = {"aplica_aiu": True, **aiu} if aiu else {}
    cot = Cotizacion.objects.create(
        numero_cotizacion=numero,
        codigo_unico=numero,
        fecha_vencimiento=dt.date.today(),
        estado=Cotizacion.Estado.APROBADA,
        iva_porcentaje=Decimal("19"),
        **campos,
        **extra,
    )
    for orden, (tipo, cantidad, costo, utilidad) in enumerate(items):
        cantidad, costo, utilidad = Decimal(cantidad), Decimal(costo), Decimal(utilidad)
        precio, subtotal = Items.calcular_precios(cantidad, costo, utilidad)
        CotizacionItem.objects.create(
            cotizacion=cot,
            tipo_item=tipo,
            descripcion=f"{tipo} {orden}",
            cantidad=cantidad,
            costo_unitario=costo,
            porcentaje_utilidad=utilidad,
            precio_unitario_venta=precio,
            subtotal_linea=subtotal,
            orden=orden,
        )
    CotizacionService.calcular_totales(cot.id)
    cot.refresh_from_db()
    return cot


ITEMS = [
    ("PRODUCTO", "2", "500000", "20"),  # costo 1.000.000, se cobra 1.200.000
    ("SERVICIO", "1", "300000", "10"),  # costo 300.000, se cobra 330.000
]


def test_utilidad_por_rubro_sin_aiu():
    cot = _cotizacion("UT-001", ITEMS)
    u = CotizacionService.resumen_utilidad(cot)
    filas = {f["tipo"]: f for f in u["filas"]}
    assert set(filas) == {"PRODUCTO", "SERVICIO"}  # sin rubros vacios
    assert filas["PRODUCTO"]["costo"] == Decimal("1000000.00")
    assert filas["PRODUCTO"]["venta"] == Decimal("1200000.00")
    assert filas["PRODUCTO"]["utilidad"] == Decimal("200000.00")
    assert filas["PRODUCTO"]["margen_pct"] == Decimal("16.7")
    assert filas["PRODUCTO"]["sobre_costo_pct"] == Decimal("20.0")
    assert u["costo_total"] == Decimal("1300000.00")
    assert u["utilidad_items"] == Decimal("230000.00")
    # Sin AIU: el valor antes de IVA es el de los items y la ganancia es la utilidad de los items
    assert u["valor_antes_iva"] == Decimal("1530000.00")
    assert u["ganancia"] == u["utilidad_items"] == Decimal("230000.00")
    assert u["aiu_total"] == Decimal("0.00")
    assert not u["sin_costos"]


def test_utilidad_con_aiu_suma_a_i_u_y_excluye_el_iva():
    cot = _cotizacion(
        "UT-002",
        ITEMS,
        aiu={
            "porcentaje_aiu_admin": Decimal("10"),
            "porcentaje_aiu_imprevistos": Decimal("5"),
            "porcentaje_aiu_utilidad": Decimal("5"),
        },
    )
    u = CotizacionService.resumen_utilidad(cot)
    # items 1.530.000: A 153.000, I 76.500, U 76.500; IVA solo sobre U
    assert u["admin"] == Decimal("153000.00")
    assert u["imprevistos"] == Decimal("76500.00")
    assert u["utilidad_aiu"] == Decimal("76500.00")
    assert u["valor_antes_iva"] == Decimal("1836000.00")
    assert u["ganancia"] == Decimal("1836000.00") - Decimal("1300000.00")
    resumen = CotizacionService.resumen(cot)
    assert u["valor_antes_iva"] == resumen["total"] - resumen["iva"]  # una sola formula


def test_items_sin_costo_se_avisan():
    cot = _cotizacion("UT-003", [("SERVICIO", "1", "0", "0")])
    CotizacionItem.objects.filter(cotizacion=cot).update(subtotal_linea=Decimal("500000"))
    u = CotizacionService.resumen_utilidad(cot)
    assert u["sin_costos"]


def test_integridad_exacta_y_con_diferencias():
    cot = _cotizacion("UT-004", ITEMS)
    assert CotizacionService.verificar_integridad(cot) == []

    cot.total_con_impuestos = Decimal("1.00")
    cot.save(update_fields=["total_con_impuestos"])
    assert "total guardado" in " ".join(CotizacionService.verificar_integridad(cot))

    CotizacionService.calcular_totales(cot.id)
    cot.refresh_from_db()
    item = cot.items.first()
    item.subtotal_linea = item.subtotal_linea + Decimal("5")
    item.save(update_fields=["subtotal_linea"])
    assert "guarda" in " ".join(CotizacionService.verificar_integridad(cot))


def test_detalle_muestra_la_utilidad(client, django_user_model):
    admin = django_user_model.objects.create_user(
        email="ut-admin@sintel.local", password="x-Segura-123", rol="ADMIN"
    )
    cot = _cotizacion("UT-005", ITEMS)
    client.force_login(admin)
    r = client.get(f"/ui/cotizaciones/partials/ver/{cot.uuid}/")
    assert r.status_code == 200
    html = r.content.decode()
    assert "Utilidad de la cotización" in html
    assert "230.000" in html
