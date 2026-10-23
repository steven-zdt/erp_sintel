"""Tarjetas de la lista de Proyectos: cuentan por estado y filtran la tabla."""

from decimal import Decimal

import pytest
from django.urls import reverse

from apps.proyectos.models import Proyecto

pytestmark = pytest.mark.django_db


def _proyecto(nombre, estado, contrato="0"):
    return Proyecto.objects.create(
        nombre=nombre,
        fase_actual="EJECUCION",
        estado_tarea=estado,
        valor_contrato_proyectado=Decimal(contrato),
    )


def test_las_tarjetas_cuentan_por_estado_y_suman_contratos(client, usuario_admin):
    _proyecto("P1", "EN_PROCESO", "1000")
    _proyecto("P2", "PENDIENTE", "500")
    _proyecto("P3", "COMPLETADO", "250")
    client.force_login(usuario_admin)

    resp = client.get(reverse("proyectos:proyecto-tabla"))

    kpis = resp.context["kpis"]
    assert (kpis["ejecucion"], kpis["pendientes"], kpis["completados"]) == (1, 1, 1)
    assert kpis["cartera"] == Decimal("1750")
    html = resp.content.decode()
    for estado in ("EN_PROCESO", "PENDIENTE", "COMPLETADO"):
        assert f'data-estado-proy="{estado}"' in html
