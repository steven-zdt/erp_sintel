"""Sincronia Liquidaciones <-> Pago de nomina por periodos: cualquier liquidacion (prima, cesantias, vacaciones,
definitiva) se asocia a la nomina del colaborador al crearla o editarla, viaja con ella a aprobacion, pago y
contabilidad, y su estado la sigue."""

from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.contabilidad.integracion.extractores.nomina import ExtractorNomina
from apps.contabilidad.integracion.extractores.pagos_nomina import ExtractorLiquidaciones
from apps.contabilidad.models import AsientoContable, MovimientoContable
from apps.contabilidad.tests.test_fase3_integracion_semilla import _sembrar_catalogos
from apps.empleados.models import Contrato, Devengo, Empleado, PeriodoNomina
from apps.empleados.services.crud_service import DevengoCRUDService, PeriodoNominaCRUDService
from apps.empleados.services.liquidacion_service import LiquidacionService
from apps.empleados.services.prima_nomina_service import LiquidacionNominaService

D = Decimal
LIQ = "/api/v1/empleados/liquidaciones-prestaciones/"
DEV = "/api/v1/empleados/devengos/"


@pytest.fixture
def nomina(db):
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento="1040506070",
        primer_nombre="Ana",
        primer_apellido="Lopez",
        email="ana@example.com",
        eps="EPS001",
        afp="AFP001",
        arl="ARL001",
        fecha_ingreso="2025-01-01",
        estado="ACTIVO",
    )
    contrato = Contrato.objects.create(
        empleado=empleado,
        tipo="INDEF",
        fecha_inicio=date(2025, 1, 1),
        salario_mensual=D("2000000"),
        auxilio_transporte=D("200000"),
        cargo="Tecnica",
    )
    devengo = Devengo.objects.create(
        empleado=empleado,
        contrato=contrato,
        periodo_mes="2026-12",
        fecha_pago="2026-12-20",
        salario_base=D("2000000"),
        auxilio_transporte=D("200000"),
        salud_empleado=D("70000"),
        pension_empleado=D("70000"),
        neto_pagar=D("2060000"),
        estado_pago="PENDIENTE",
    )
    return empleado, contrato, devengo


def _liq(contrato, tipo, corte=date(2026, 12, 31), **kw):
    return LiquidacionService.crear(contrato, tipo, corte, **kw)


def test_las_cesantias_se_suman_al_neto_de_la_nomina_y_se_pueden_quitar(nomina):
    _e, contrato, devengo = nomina
    liq = _liq(contrato, "CESANTIAS")
    assert liq.valor_total > 0
    LiquidacionNominaService.agregar(liq, devengo)
    devengo.refresh_from_db()
    assert devengo.prima_servicios == 0 and devengo.liquidaciones_neto == liq.valor_total
    assert devengo.neto_pagar == D("2060000.00") + liq.valor_total
    LiquidacionNominaService.quitar(liq)
    devengo.refresh_from_db()
    assert (devengo.liquidaciones_neto, devengo.neto_pagar) == (D("0.00"), D("2060000.00"))


def test_la_definitiva_separa_su_prima_del_resto(nomina):
    _e, contrato, devengo = nomina
    liq = _liq(contrato, "LIQUIDACION_DEFINITIVA", date(2026, 12, 18), dias_salario_pendiente=10)
    LiquidacionNominaService.agregar(liq, devengo)
    devengo.refresh_from_db()
    assert devengo.prima_servicios == liq.valor_prima > 0
    assert devengo.liquidaciones_neto == liq.valor_total - liq.valor_prima
    assert devengo.neto_pagar == D("2060000.00") + liq.valor_total


def test_una_liquidacion_va_en_una_sola_nomina_y_del_mismo_contrato(nomina):
    empleado, contrato, devengo = nomina
    liq = _liq(contrato, "VACACIONES")
    LiquidacionNominaService.agregar(liq, devengo)
    otra = Devengo.objects.create(
        empleado=empleado,
        contrato=contrato,
        periodo_mes="2026-11",
        fecha_pago="2026-11-30",
        salario_base=D("2000000"),
        salud_empleado=D("0"),
        pension_empleado=D("0"),
        neto_pagar=D("1900000"),
    )
    liq.refresh_from_db()
    with pytest.raises(ValidationError):
        LiquidacionNominaService.agregar(liq, otra)  # ya va en una nomina


def test_pagar_la_nomina_paga_sus_liquidaciones_y_dejan_de_contabilizarse_solas(nomina):
    _e, contrato, devengo = nomina
    liq = _liq(contrato, "CESANTIAS")
    LiquidacionNominaService.agregar(liq, devengo)
    DevengoCRUDService.actualizar_estado_pago(devengo, "APROBADO")
    DevengoCRUDService.actualizar_estado_pago(devengo, "PAGADO")
    liq.refresh_from_db()
    assert liq.estado == "PAGADO"
    # No se paga ni se contabiliza por separado: el asiento es el de la nomina.
    assert ExtractorLiquidaciones().extraer_pendientes() == []
    with pytest.raises(ValidationError):
        LiquidacionService.marcar_pagado(liq)  # ya esta pagada


def test_pagar_el_periodo_paga_las_liquidaciones_de_sus_nominas(nomina):
    _e, contrato, devengo = nomina
    periodo = PeriodoNomina.objects.create(
        periodo_mes="2026-12",
        fecha_inicio=date(2026, 12, 1),
        fecha_fin=date(2026, 12, 31),
        fecha_pago=date(2026, 12, 20),
    )
    Devengo.objects.filter(pk=devengo.pk).update(periodo=periodo)
    devengo.refresh_from_db()
    liq = _liq(contrato, "VACACIONES")
    LiquidacionNominaService.agregar(liq, devengo)
    PeriodoNominaCRUDService.actualizar_estado(periodo, "PAGADO")
    liq.refresh_from_db()
    assert liq.estado == "PAGADO"


def test_anular_la_nomina_libera_la_liquidacion_aunque_estuviera_pagada(nomina):
    _e, contrato, devengo = nomina
    liq = _liq(contrato, "CESANTIAS")
    LiquidacionNominaService.agregar(liq, devengo)
    Devengo.objects.filter(pk=devengo.pk).update(estado_pago="PAGADO")
    LiquidacionNominaService.pagar_enlazadas([devengo])
    DevengoCRUDService.anular_devengo(devengo)
    liq.refresh_from_db()
    assert (liq.devengo_id, liq.estado) == (None, "PROYECTADO")


def test_la_contabilidad_de_la_nomina_lleva_cada_concepto_a_su_cuenta(nomina, empresa):
    _sembrar_catalogos()
    _e, contrato, devengo = nomina
    ces = _liq(contrato, "CESANTIAS")
    vac = _liq(contrato, "VACACIONES")
    for liq in (ces, vac):
        LiquidacionNominaService.agregar(liq, devengo)
    hoy = timezone.localdate()
    Devengo.objects.filter(pk=devengo.pk).update(
        estado_pago="APROBADO", fecha_pago=hoy, periodo_mes=hoy.strftime("%Y-%m")
    )
    resumen = ExtractorNomina().contabilizar_pendientes()
    assert resumen["errores"] == [], resumen
    asiento = AsientoContable.objects.get(
        documento_origen_modelo="Devengo", documento_origen_id=devengo.id
    )
    movs = list(MovimientoContable.objects.filter(asiento=asiento))
    assert sum(m.debe for m in movs) == sum(m.haber for m in movs)
    por_cuenta = {}
    for m in movs:
        por_cuenta[m.cuenta_codigo] = por_cuenta.get(m.cuenta_codigo, D("0")) + m.debe
    assert por_cuenta["510530"] == ces.valor_cesantias
    assert por_cuenta["510533"] == ces.valor_intereses_cesantias
    assert por_cuenta["510539"] == vac.valor_vacaciones


def test_la_indemnizacion_no_tiene_cuenta_y_deja_la_nomina_en_revision_manual(nomina, empresa):
    _sembrar_catalogos()
    _e, contrato, devengo = nomina
    liq = _liq(contrato, "LIQUIDACION_DEFINITIVA", date(2026, 12, 18), indemnizacion=D("500000"))
    LiquidacionNominaService.agregar(liq, devengo)
    hoy = timezone.localdate()
    Devengo.objects.filter(pk=devengo.pk).update(
        estado_pago="APROBADO", fecha_pago=hoy, periodo_mes=hoy.strftime("%Y-%m")
    )
    assert ExtractorNomina().extraer_pendientes() == []  # no se inventa una cuenta
    casos = ExtractorNomina().revision_manual()
    assert len(casos) == 1 and "indemnización" in casos[0].motivo


# ----- API: crear / editar nomina con sus liquidaciones -----
def test_disponibles_trae_las_libres_y_las_de_la_nomina(api_admin, nomina):
    _e, contrato, devengo = nomina
    libre = _liq(contrato, "VACACIONES")
    enlazada = _liq(contrato, "CESANTIAS")
    LiquidacionNominaService.agregar(enlazada, devengo)
    r = api_admin.get(f"{LIQ}disponibles/?contrato_uuid={contrato.uuid}")
    assert [f["uuid"] for f in r.json()] == [str(libre.uuid)]
    r = api_admin.get(
        f"{LIQ}disponibles/?contrato_uuid={contrato.uuid}&devengo_uuid={devengo.uuid}"
    )
    filas = {f["uuid"]: f["enlazada"] for f in r.json()}
    assert filas == {str(enlazada.uuid): True, str(libre.uuid): False}


def test_editar_la_nomina_con_liquidaciones_uuid_asocia_y_desasocia(api_admin, nomina):
    _e, contrato, devengo = nomina
    ces = _liq(contrato, "CESANTIAS")
    vac = _liq(contrato, "VACACIONES")
    url = f"{DEV}{devengo.uuid}/"
    # Al editar, la nomina se recalcula: 2.000.000 + 200.000 - aportes del 4 % sobre el SMMLV 2026.
    base = D("2059927.60")
    r = api_admin.patch(url, {"liquidaciones_uuid": [str(ces.uuid), str(vac.uuid)]}, format="json")
    assert r.status_code == 200, r.content
    cuerpo = r.json()
    assert {x["uuid"] for x in cuerpo["liquidaciones"]} == {str(ces.uuid), str(vac.uuid)}
    assert D(cuerpo["neto_pagar"]) == base + ces.valor_total + vac.valor_total
    # La lista manda: dejar solo las vacaciones saca las cesantias.
    r = api_admin.patch(url, {"liquidaciones_uuid": [str(vac.uuid)]}, format="json")
    assert r.status_code == 200, r.content
    assert D(r.json()["neto_pagar"]) == base + vac.valor_total
    ces.refresh_from_db()
    assert ces.devengo_id is None
    # Un PATCH de otro dato no toca lo enlazado.
    r = api_admin.patch(url, {"observaciones": "ok"}, format="json")
    assert D(r.json()["neto_pagar"]) == base + vac.valor_total


def test_una_nomina_ya_enviada_no_cambia_sus_liquidaciones(api_admin, nomina):
    _e, contrato, devengo = nomina
    liq = _liq(contrato, "CESANTIAS")
    Devengo.objects.filter(pk=devengo.pk).update(estado_pago="APROBADO")
    r = api_admin.patch(
        f"{DEV}{devengo.uuid}/", {"liquidaciones_uuid": [str(liq.uuid)]}, format="json"
    )
    assert r.status_code in (400, 422), r.content
    liq.refresh_from_db()
    assert liq.devengo_id is None


def test_el_visor_no_puede_asociar_liquidaciones(api_visor, nomina):
    _e, contrato, devengo = nomina
    liq = _liq(contrato, "CESANTIAS")
    r = api_visor.patch(
        f"{DEV}{devengo.uuid}/", {"liquidaciones_uuid": [str(liq.uuid)]}, format="json"
    )
    assert r.status_code == 403


def test_el_formulario_de_nomina_trae_la_seccion_y_vaciar_la_lista_desasocia(api_admin, nomina):
    _e, contrato, devengo = nomina
    liq = _liq(contrato, "CESANTIAS")
    LiquidacionNominaService.agregar(liq, devengo)
    r = api_admin.get(f"{LIQ}disponibles/?contrato_id={contrato.id}&devengo_uuid={devengo.uuid}")
    assert [f["enlazada"] for f in r.json()] == [True]
    r = api_admin.patch(f"{DEV}{devengo.uuid}/", {"liquidaciones_gestionadas": True}, format="json")
    assert r.status_code == 200, r.content
    liq.refresh_from_db()
    assert liq.devengo_id is None


def test_el_preview_suma_las_liquidaciones_marcadas_y_las_discrimina(api_admin, nomina):
    _e, contrato, devengo = nomina
    prima = _liq(contrato, "PRIMA_SERVICIOS")
    ces = _liq(contrato, "CESANTIAS")
    base = {
        "contrato": contrato.id,
        "dias_laborados": "30",
        "periodo_mes": "2026-12",
        "fecha_pago": "2026-12-20",
    }
    url = f"{DEV}preview-calculo/"
    sin = api_admin.post(url, base, format="multipart", HTTP_ACCEPT="text/html")
    assert sin.status_code == 200 and "devengo-liquidaciones-detalle" not in sin.content.decode()
    con = api_admin.post(
        url,
        {**base, "liquidaciones_uuid": [str(prima.uuid), str(ces.uuid)]},
        format="multipart",
        HTTP_ACCEPT="text/html",
    )
    html = con.content.decode()
    assert con.status_code == 200, html[:300]
    assert "devengo-liquidaciones-detalle" in html
    assert (
        "Prima de servicios" in html and "Cesantías" in html and "Intereses sobre cesantías" in html
    )
    # el neto del preview = neto sin liquidaciones + prima + cesantias(+intereses)
    from re import search

    def neto(h):
        m = search(r'id="devengo-neto_pagar-display"\s+value="([^"]+)"', h)
        return m.group(1)

    assert neto(html) != neto(sin.content.decode())
