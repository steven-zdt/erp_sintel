"""G3-01 (auditoria UI/UX): las tarjetas de Cotizaciones cuentan TODAS las cotizaciones de cada
estado.

Regresion: `CotizacionSelector.get_list()` ya viene ordenado; sin `.order_by()` el orden entraba
al GROUP BY de `values("estado").annotate(...)` y cada estado quedaba repartido en muchos grupos
(en la BD real: 1 borrador y $8,9 M en vez de 114 y $2.481 M).
"""

from decimal import Decimal

import pytest
from django.urls import reverse

from apps.cotizaciones.models import Cotizacion

pytestmark = pytest.mark.django_db


def _crear(numero, estado, total):
    return Cotizacion.objects.create(
        numero_cotizacion=numero,
        fecha_vencimiento="2026-12-31",
        estado=estado,
        total_con_impuestos=Decimal(total),
    )


def test_tarjetas_suman_todas_las_cotizaciones_de_cada_estado(client, usuario_admin):
    for i in range(4):
        _crear(f"COT-KPI-B{i}", "BORRADOR", "1000.00")
    for i in range(3):
        _crear(f"COT-KPI-A{i}", "APROBADA", "500.00")
    client.force_login(usuario_admin)

    ctx = client.get(reverse("cotizaciones:ui_kpis_cotizacion")).context

    assert ctx["borrador"] == {"n": 4, "monto": Decimal("4000.00")}
    assert ctx["aprobada"] == {"n": 3, "monto": Decimal("1500.00")}
    assert ctx["abiertas"] == {"n": 4, "monto": Decimal("4000.00")}
    assert ctx["total"] == 7
