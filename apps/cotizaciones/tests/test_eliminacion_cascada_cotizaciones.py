"""Lote B4 de la eliminacion en cascada (2026-12-01): cotizaciones."""

import datetime as dt

import pytest

from apps.core.eliminacion import eliminar_en_cascada
from apps.cotizaciones.tests.test_delete_and_constraints import _crear_cotizacion
from apps.proyectos.models import Proyecto


@pytest.mark.django_db
class TestCotizacion:
    def test_proyecto_se_conserva_sin_la_cotizacion(self, empresa, factory_cliente):
        cotizacion = _crear_cotizacion(empresa, factory_cliente(empresa=empresa))
        proyecto = Proyecto.objects.create(
            nombre="B4",
            tipo_servicio="INSTALACION",
            valor_contrato_proyectado=1000,
            fecha_inicio=dt.date(2026, 12, 1),
            fecha_fin_estimada=dt.date(2026, 12, 31),
            cotizacion=cotizacion,
        )
        eliminar_en_cascada(cotizacion)
        proyecto.refresh_from_db()
        assert proyecto.cotizacion_id is None
