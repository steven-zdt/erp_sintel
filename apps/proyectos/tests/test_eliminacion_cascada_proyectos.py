"""Lote B4 de la eliminacion en cascada (2026-12-01): proyectos y cotizaciones."""

import datetime as dt

import pytest

from apps.core.eliminacion import eliminar_en_cascada, vista_previa
from apps.proyectos.models import Proyecto, TareaDiariaProyecto

HOY = dt.date(2026, 12, 1)


def _proyecto(**extra):
    datos = {
        "nombre": "B4 Proyecto",
        "tipo_servicio": "INSTALACION",
        "valor_contrato_proyectado": 1000,
        "fecha_inicio": HOY,
        "fecha_fin_estimada": HOY + dt.timedelta(days=30),
    }
    datos.update(extra)
    return Proyecto.objects.create(**datos)


@pytest.mark.django_db
class TestProyecto:
    def test_borra_un_proyecto_iniciado_con_sus_tareas(self):
        proyecto = _proyecto(fase_actual="EJECUCION")
        TareaDiariaProyecto.objects.create(
            proyecto=proyecto, titulo="t", fecha_inicio=HOY, fecha_fin=HOY, estado="PENDIENTE"
        )
        previa = vista_previa(proyecto)
        assert any("fase EJECUCION" in a for a in previa["avisos"])
        assert Proyecto.objects.filter(pk=proyecto.pk).exists()
        eliminar_en_cascada(proyecto)
        assert not Proyecto.objects.filter(pk=proyecto.pk).exists()
        assert not TareaDiariaProyecto.objects.filter(titulo="t").exists()
