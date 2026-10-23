"""Tarjetas de la lista de Cotizaciones: cuentan por etapa y marcan las vencidas."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.cotizaciones.models import Cotizacion

pytestmark = pytest.mark.django_db


def _cot(numero, estado, total, dias=30):
    return Cotizacion.objects.create(
        numero_cotizacion=numero,
        estado=estado,
        total_con_impuestos=Decimal(total),
        fecha_vencimiento=timezone.localdate() + timedelta(days=dias),
    )


def test_las_tarjetas_cuentan_por_etapa_y_suman_lo_abierto(client, usuario_admin):
    _cot("C1", "BORRADOR", "100")
    _cot("C2", "ENVIADA", "200", dias=-3)  # abierta y vencida
    _cot("C3", "APROBADA", "400")
    _cot("C4", "RECHAZADA", "50")
    client.force_login(usuario_admin)

    ctx = client.get(reverse("cotizaciones:ui_kpis_cotizacion")).context

    assert ctx["borrador"] == {"n": 1, "monto": Decimal("100")}
    assert ctx["enviada"]["n"] == 1
    assert ctx["aprobada"]["monto"] == Decimal("400")
    assert ctx["rechazada"]["n"] == 1
    assert ctx["abiertas"] == {"n": 2, "monto": Decimal("300")}
    assert ctx["vencidas"] == 1
    assert ctx["total"] == 4


def test_cada_tarjeta_filtra_por_su_estado(client, usuario_admin):
    client.force_login(usuario_admin)

    html = client.get(reverse("cotizaciones:ui_kpis_cotizacion")).content.decode()

    for estado in ("BORRADOR", "ENVIADA", "APROBADA", "RECHAZADA"):
        assert f'data-estado="{estado}"' in html
