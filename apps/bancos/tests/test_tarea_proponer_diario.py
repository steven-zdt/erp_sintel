"""Actualizacion diaria de la bandeja de propuestas de correlacion (tarea Celery + beat)."""

from unittest import mock

from django.conf import settings

from apps.bancos.models import CorrelacionLote
from apps.bancos.services.correlacion_propuestas_service import LoteEnCurso
from apps.bancos.tasks import proponer_correlaciones_diario
from tests.base import SintelTestCase


class TareaProponerDiarioTests(SintelTestCase):
    def test_programada_a_las_6_am(self):
        entrada = settings.CELERY_BEAT_SCHEDULE["bancos-proponer-correlaciones-diario"]
        assert entrada["task"] == "apps.bancos.tasks.proponer_correlaciones_diario"
        assert (entrada["schedule"].hour, entrada["schedule"].minute) == ({6}, {0})

    def test_crea_un_lote_de_origen_tarea_y_no_aplica_nada(self):
        r = proponer_correlaciones_diario.apply().get()
        lote = CorrelacionLote.objects.get(uuid=r["lote"])
        assert (lote.origen, lote.estado) == ("TAREA", CorrelacionLote.Estado.TERMINADO)
        assert "abonos_evaluados" in r

    def test_si_hay_un_lote_en_curso_se_omite(self):
        with mock.patch(
            "apps.bancos.services.correlacion_propuestas_service.CorrelacionPropuestasService.proponer",
            side_effect=LoteEnCurso(),
        ):
            assert proponer_correlaciones_diario.apply().get() == {"omitido": "lote_en_curso"}
