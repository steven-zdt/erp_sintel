"""Sincronizacion contable al guardar, depuracion y pago de nomina/liquidaciones (2026-11-23)."""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest

from apps.contabilidad import sincronizacion
from apps.contabilidad.integracion.extractores import extractores_disponibles
from apps.contabilidad.models import AsientoContable
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.empleados.models import LiquidacionPrestacion, PeriodoNomina
from apps.empleados.tests.test_lote5_anular_pagada import _devengo

TAREA = "apps.contabilidad.tasks.ejecutar_integracion_contable_task.apply_async"


def _asiento(modelo, pk, app="empleados"):
    return AsientoContable.objects.create(
        numero=f"ASI-{modelo}-{pk}",
        fecha=date(2026, 1, 20),
        descripcion="x",
        estado="APROBADO",
        documento_origen_app=app,
        documento_origen_modelo=modelo,
        documento_origen_id=pk,
    )


@pytest.mark.django_db
def test_guardar_encola_una_sola_vez(settings, django_capture_on_commit_callbacks):
    settings.CONTABILIDAD_CONTABILIZACION_AUTOMATICA = True
    sincronizacion.cache.delete(sincronizacion.CLAVE)
    with patch(TAREA) as encolar:
        with django_capture_on_commit_callbacks(execute=True):
            devengo = _devengo("APROBADO")
            devengo.save()
    assert encolar.call_count == 1


@pytest.mark.django_db
def test_apagada_no_encola(settings, django_capture_on_commit_callbacks):
    settings.CONTABILIDAD_CONTABILIZACION_AUTOMATICA = False
    sincronizacion.cache.delete(sincronizacion.CLAVE)
    with patch(TAREA) as encolar:
        with django_capture_on_commit_callbacks(execute=True):
            _devengo("APROBADO")
    encolar.assert_not_called()


@pytest.mark.django_db
def test_sin_broker_se_puede_guardar(settings, django_capture_on_commit_callbacks):
    settings.CONTABILIDAD_CONTABILIZACION_AUTOMATICA = True
    sincronizacion.cache.delete(sincronizacion.CLAVE)
    with patch(TAREA, side_effect=OSError("sin broker")):
        with django_capture_on_commit_callbacks(execute=True):
            assert _devengo("APROBADO").pk


@pytest.mark.django_db
def test_depura_anulados_y_huerfanos_y_respeta_lo_vigente():
    vigente = _devengo("APROBADO")
    _asiento("Devengo", vigente.pk)
    _asiento("Devengo", 999999)
    assert ContabilidadBusinessService.depurar_asientos_sin_documento() == 1
    assert AsientoContable.objects.get().documento_origen_id == vigente.pk
    vigente.anulado = True
    vigente.save()
    assert ContabilidadBusinessService.depurar_asientos_sin_documento() == 1
    assert not AsientoContable.objects.exists()


@pytest.mark.django_db
def test_pago_de_nomina_solo_de_periodos_pagados():
    devengo = _devengo("PAGADO")
    periodo = PeriodoNomina.objects.create(
        periodo_mes="2026-01",
        fecha_inicio="2026-01-01",
        fecha_fin="2026-01-31",
        fecha_pago="2026-01-31",
        estado="APROBADO",
    )
    devengo.periodo = periodo
    devengo.save()
    extractor = extractores_disponibles()["pagos_nomina"]
    assert extractor().extraer_pendientes() == []
    periodo.estado = "PAGADO"
    periodo.save()
    dto = extractor().extraer_pendientes()[0]
    assert [(li.concepto, li.monto, li.lado) for li in dto.lineas] == [
        ("PASIVO_NOMINA_POR_PAGAR", Decimal("1980000.00"), "DEBE"),
        ("BANCOS_PAGO_NOMINA", Decimal("1980000.00"), "HABER"),
    ]
    _asiento("PeriodoNomina", periodo.pk)
    assert extractor().extraer_pendientes() == []


@pytest.mark.django_db
def test_liquidacion_pagada_cuadra_y_la_proyectada_no_entra():
    devengo = _devengo("PAGADO")
    liq = LiquidacionPrestacion.objects.create(
        empleado=devengo.empleado,
        contrato=devengo.contrato,
        tipo_liquidacion="LIQUIDACION_DEFINITIVA",
        fecha_corte="2026-06-30",
        dias_base_calculo=180,
        base_salarial=1,
        valor_total=Decimal("300"),
        valor_cesantias=Decimal("200"),
        valor_prima=Decimal("100"),
        estado="PROYECTADO",
    )
    extractor = extractores_disponibles()["liquidaciones"]
    assert extractor().extraer_pendientes() == []
    liq.estado = "PAGADO"
    liq.save()
    dto = extractor().extraer_pendientes()[0]
    debe = sum(li.monto for li in dto.lineas if li.lado == "DEBE")
    assert debe == Decimal("300") == dto.lineas[-1].monto
    liq.valor_total = Decimal("500")  # otros conceptos: no se adivina
    liq.save()
    assert extractor().extraer_pendientes() == []
