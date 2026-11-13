"""Actualizacion diaria de la bandeja de propuestas de EGRESOS (tarea Celery + beat)."""

import datetime as dt
from unittest import mock

from django.conf import settings
from django.core.cache import cache

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    PropuestaPagoProveedor,
    TransaccionBancaria,
)
from apps.bancos.tasks import proponer_egresos_diario
from tests.base import SintelTestCase

CANDADO = "bancos:proponer_egresos:candado"


class TareaProponerEgresosDiarioTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        cache.delete(CANDADO)

    def test_programada_despues_de_la_de_cobros(self):
        entrada = settings.CELERY_BEAT_SCHEDULE["bancos-proponer-egresos-diario"]
        assert entrada["task"] == "apps.bancos.tasks.proponer_egresos_diario"
        assert (entrada["schedule"].hour, entrada["schedule"].minute) == ({6}, {15})

    def test_solo_propone_y_no_crea_pagos_ni_aplicaciones(self):
        from apps.bancos.models import MovimientoBancarioAplicacion
        from apps.proveedores.models import PagoProveedor

        cuenta = CuentaBancaria.objects.create(
            nombre="TAREAEGR", banco="B", tipo="AHORROS", numero="TAREAEGR-1"
        )
        extracto = ExtractoBancario.objects.create(
            cuenta=cuenta, mes=11, anio=2026, saldo_inicial=0, saldo_final=0
        )
        TransaccionBancaria.objects.create(
            extracto=extracto,
            fecha=dt.date(2026, 11, 10),
            descripcion="TRANSFERENCIA VIRTUAL",
            valor=-777,
            saldo=0,
        )
        pagos = PagoProveedor.objects.count()
        aplicaciones = MovimientoBancarioAplicacion.objects.count()
        r = proponer_egresos_diario.apply().get()
        assert {"creadas", "actualizadas", "obsoletas", "debitos_sin_resolver"} <= set(r)
        assert PagoProveedor.objects.count() == pagos
        assert MovimientoBancarioAplicacion.objects.count() == aplicaciones
        assert not PropuestaPagoProveedor.objects.filter(
            estado__in=["CONFIRMADA"]
        ).exists()  # nunca confirma sola

    def test_si_hay_una_corrida_en_curso_se_omite(self):
        cache.add(CANDADO, "1", timeout=60)
        with mock.patch(
            "apps.bancos.services.correlacion_egresos_service.CorrelacionEgresosService.proponer"
        ) as proponer:
            assert proponer_egresos_diario.apply().get() == {"omitido": "corrida_en_curso"}
        proponer.assert_not_called()

    def test_libera_el_candado_aunque_falle(self):
        with mock.patch(
            "apps.bancos.services.correlacion_egresos_service.CorrelacionEgresosService.proponer",
            side_effect=RuntimeError("falla"),
        ):
            try:
                proponer_egresos_diario.apply(throw=True).get()
            except RuntimeError:
                pass
        assert cache.get(CANDADO) is None
