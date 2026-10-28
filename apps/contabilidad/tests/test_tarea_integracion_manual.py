"""La tarea Celery del Pull contable no genera asientos sola salvo que se reactive por setting."""

from unittest import mock

import pytest

from apps.contabilidad.tasks import ejecutar_integracion_contable_task


@pytest.mark.django_db
def test_tarea_no_contabiliza_con_el_proceso_manual(settings):
    settings.CONTABILIDAD_CONTABILIZACION_AUTOMATICA = False
    with mock.patch("apps.contabilidad.tasks.ContabilidadBusinessService") as servicio:
        resultado = ejecutar_integracion_contable_task.apply().get()
    assert resultado["status"] == "skipped"
    servicio.assert_not_called()
