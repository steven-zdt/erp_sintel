"""Prima de servicios (CST art. 306): 15 dias de salario por semestre = base / 360 x dias, con la plantilla
configurable y cambios manuales para una prima extralegal."""

from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.empleados.services.liquidacion_formal import LiquidacionFormalService
from apps.empleados.services.plantilla_parametros import ParametrosNormativos
from apps.empleados.services.prima_nomina_service import PrimaNominaService

D = Decimal
INICIO = date(2024, 1, 1)


def _prima(corte=date(2026, 12, 31), parametros=None, **kw):
    return LiquidacionFormalService.calcular(
        fecha_inicio=INICIO,
        fecha_terminacion=corte,
        sueldo_basico=D("2000000"),
        auxilio_transporte=D("200000"),
        tipo_liquidacion="PRIMA_SERVICIOS",
        parametros=ParametrosNormativos(parametros),
        **kw,
    )


def test_semestre_completo_es_medio_mes_de_la_base():
    f = _prima()
    assert f["dias_prima"] == 180
    assert f["valor_prima"] == D("1100000.00")  # (2.000.000 + 200.000) / 360 x 180
    assert f["valor_prima_extralegal"] == D("0.00")


def test_primer_semestre_cuenta_desde_el_1_de_enero():
    f = _prima(corte=date(2026, 6, 30))
    assert (f["dias_prima"], f["fecha_corte_prima"]) == (180, date(2026, 1, 1))


def test_los_dias_sin_remunerar_se_descuentan():
    f = _prima(dias_no_remunerados=30)
    assert f["dias_prima"] == 150 and f["dias_prima_no_remunerados"] == 30
    assert f["valor_prima"] == D("916666.67")


def test_la_plantilla_puede_apagar_el_descuento():
    f = _prima(parametros={"prima": {"descontar_no_remunerados": False}}, dias_no_remunerados=30)
    assert f["dias_prima"] == 180 and f["dias_prima_no_remunerados"] == 0


def test_la_prima_extralegal_viene_de_la_plantilla():
    f = _prima(parametros={"prima": {"extralegal_pct": 10, "extralegal_valor": 50000}})
    assert f["valor_prima_legal"] == D("1100000.00")
    assert f["valor_prima_extralegal"] == D("160000.00")  # 10 % de 1.100.000 + 50.000
    assert f["valor_prima"] == D("1260000.00")


def test_los_cambios_manuales_mandan_sobre_la_plantilla():
    f = _prima(
        parametros={"prima": {"extralegal_pct": 10}},
        ajustes_prima={"base": "3000000", "extralegal_pct": "0", "extralegal_dias": "15"},
    )
    assert f["valor_prima_legal"] == D("1500000.00")  # 3.000.000 / 360 x 180
    assert f["valor_prima_extralegal"] == D("1500000.00")  # 3.000.000 / 30 x 15 dias
    assert f["valor_prima"] == D("3000000.00")


def test_los_dias_manuales_reemplazan_los_calculados():
    assert _prima(ajustes_prima={"dias": "90"})["valor_prima"] == D("550000.00")


def test_no_admite_extralegal_negativa():
    with pytest.raises(ValueError):
        _prima(ajustes_prima={"extralegal_valor": "-1"})


def test_opciones_desde_lee_los_campos_de_la_prima():
    o = LiquidacionFormalService.opciones_desde(
        {"dias_no_remunerados": "5", "prima_base": "2500000", "prima_extralegal_pct": "10"}
    )
    assert o["dias_no_remunerados"] == D("5")
    assert o["ajustes_prima"] == {"base": D("2500000"), "extralegal_pct": D("10")}
    with pytest.raises(ValidationError):
        LiquidacionFormalService.opciones_desde({"prima_base": "abc"})


# ---------------------------------------------------------------------------------------------
# Flujo completo: nomina del empleado -> calcular prima -> sumarla al sueldo -> contabilidad
# ---------------------------------------------------------------------------------------------
from apps.contabilidad.integracion.extractores.nomina import ExtractorNomina  # noqa: E402
from apps.contabilidad.models import AsientoContable, MovimientoContable  # noqa: E402
from apps.contabilidad.tests.test_fase3_integracion_semilla import _sembrar_catalogos  # noqa: E402
from apps.empleados.models import Contrato, Devengo, Empleado, LiquidacionPrestacion  # noqa: E402

LIQ = "/api/v1/empleados/liquidaciones-prestaciones/"
PRIMA = LIQ + "prima-servicios/"


@pytest.fixture
def nomina(db):
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento="1020304050",
        primer_nombre="Laura",
        primer_apellido="Gomez",
        email="laura@example.com",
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


def _cuerpo(empleado, devengo=None, **extra):
    cuerpo = {"empleado_uuid": str(empleado.uuid), "fecha_corte": "2026-12-31", **extra}
    if devengo:
        cuerpo["devengo_uuid"] = str(devengo.uuid)
    return cuerpo


def test_el_contexto_trae_plantilla_semestres_y_nominas_por_liquidar(api_admin, nomina):
    empleado, _contrato, devengo = nomina
    r = api_admin.get(f"{PRIMA}contexto/?empleado_uuid={empleado.uuid}")
    assert r.status_code == 200, r.content
    c = r.json()
    assert c["causa_prima"] is True and c["parametros"]["dias_anio"] == 360
    assert len(c["semestres"]) == 2 and all("fecha_limite_pago" in s for s in c["semestres"])
    assert [n["uuid"] for n in c["nominas"]] == [str(devengo.uuid)]


def test_calcular_no_guarda_y_muestra_los_pasos(api_admin, nomina):
    empleado, _c, _d = nomina
    r = api_admin.post(PRIMA + "calcular/", _cuerpo(empleado), format="json")
    assert r.status_code == 200, r.content
    cuerpo = r.json()
    assert D(cuerpo["valor_prima"]) == D("1100000.00") and cuerpo["dias"] == 180
    assert cuerpo["pasos"] and cuerpo["detalle"]["prima_extralegal"] == "0.00"
    assert LiquidacionPrestacion.objects.count() == 0


def test_los_cambios_manuales_de_prima_extralegal_llegan_al_calculo(api_admin, nomina):
    empleado, _c, _d = nomina
    r = api_admin.post(
        PRIMA + "calcular/",
        _cuerpo(empleado, prima_extralegal_pct="10", dias_no_remunerados="30"),
        format="json",
    )
    assert r.status_code == 200, r.content
    # 2.200.000 / 360 x 150 = 916.666,67 ; + 10 % = 1.008.333,33
    assert D(r.json()["valor_prima"]) == D("1008333.33")


def test_generar_suma_la_prima_al_sueldo_de_la_nomina(api_admin, nomina):
    empleado, _c, devengo = nomina
    r = api_admin.post(PRIMA + "generar/", _cuerpo(empleado, devengo), format="json")
    assert r.status_code == 201, r.content
    assert (
        r.json()["devengo_uuid"] == str(devengo.uuid) and "Va en la nómina" in r.json()["en_nomina"]
    )
    devengo.refresh_from_db()
    assert devengo.prima_servicios == D("1100000.00")
    assert devengo.neto_pagar == D("3160000.00")  # 2.060.000 + prima
    # Una segunda prima del mismo semestre no se puede pagar dos veces
    r2 = api_admin.post(PRIMA + "generar/", _cuerpo(empleado, devengo), format="json")
    assert r2.status_code in (400, 422), r2.content


def test_editar_la_nomina_conserva_la_prima(api_admin, nomina):
    empleado, _c, devengo = nomina
    api_admin.post(PRIMA + "generar/", _cuerpo(empleado, devengo), format="json")
    r = api_admin.patch(
        f"/api/v1/empleados/devengos/{devengo.uuid}/", {"otros_devengos": "50000"}, format="json"
    )
    assert r.status_code == 200, r.content
    devengo.refresh_from_db()
    assert devengo.prima_servicios == D("1100000.00")
    assert devengo.neto_pagar >= D("1100000.00") + D("50000")


def test_la_prima_en_nomina_no_se_paga_por_separado_y_se_puede_quitar(api_admin, nomina):
    empleado, _c, devengo = nomina
    uuid = api_admin.post(PRIMA + "generar/", _cuerpo(empleado, devengo), format="json").json()[
        "uuid"
    ]
    r = api_admin.post(f"{LIQ}{uuid}/marcar-pagado/")
    assert r.status_code in (400, 422) and "nómina" in str(r.json())
    r = api_admin.post(f"{LIQ}{uuid}/quitar-de-nomina/")
    assert r.status_code == 200 and r.json()["devengo_uuid"] is None
    devengo.refresh_from_db()
    assert (devengo.prima_servicios, devengo.neto_pagar) == (D("0.00"), D("2060000.00"))


def test_eliminar_la_liquidacion_saca_la_prima_de_la_nomina(api_admin, nomina):
    empleado, _c, devengo = nomina
    uuid = api_admin.post(PRIMA + "generar/", _cuerpo(empleado, devengo), format="json").json()[
        "uuid"
    ]
    r = api_admin.delete(f"{LIQ}{uuid}/")
    assert r.status_code in (200, 204), r.content
    devengo.refresh_from_db()
    assert (devengo.prima_servicios, devengo.neto_pagar) == (D("0.00"), D("2060000.00"))


def test_anular_la_nomina_libera_la_prima(nomina):
    from apps.empleados.services.crud_service import DevengoCRUDService

    empleado, contrato, devengo = nomina
    campos = LiquidacionService_preparar(contrato)
    liq = LiquidacionPrestacion.objects.create(empleado=empleado, contrato=contrato, **campos)
    PrimaNominaService.agregar(liq, devengo)
    DevengoCRUDService.anular_devengo(devengo)
    liq.refresh_from_db()
    assert liq.devengo_id is None and liq.estado == "PROYECTADO"


def LiquidacionService_preparar(contrato):
    from apps.empleados.services.liquidacion_service import LiquidacionService

    campos = LiquidacionService.preparar(contrato, "PRIMA_SERVICIOS", date(2026, 12, 31))
    campos.pop("plantilla_uuid", None)
    return campos


def test_una_nomina_ya_enviada_no_admite_la_prima(api_admin, nomina):
    empleado, _c, devengo = nomina
    Devengo.objects.filter(pk=devengo.pk).update(estado_pago="APROBADO")
    r = api_admin.post(PRIMA + "generar/", _cuerpo(empleado, devengo), format="json")
    assert r.status_code in (400, 422), r.content
    assert LiquidacionPrestacion.objects.count() == 0  # nada queda a medias


def test_la_contabilidad_de_la_nomina_con_prima_cuadra_en_510536(api_admin, nomina, empresa):
    _sembrar_catalogos()
    empleado, _c, devengo = nomina
    api_admin.post(PRIMA + "generar/", _cuerpo(empleado, devengo), format="json")
    hoy = timezone.localdate()
    Devengo.objects.filter(pk=devengo.pk).update(
        estado_pago="APROBADO", fecha_pago=hoy, periodo_mes=hoy.strftime("%Y-%m")
    )
    resumen = ExtractorNomina().contabilizar_pendientes()
    assert resumen["errores"] == [], resumen
    asiento = AsientoContable.objects.get(
        documento_origen_modelo="Devengo", documento_origen_id=devengo.id
    )
    movs = MovimientoContable.objects.filter(asiento=asiento)
    assert sum(m.debe for m in movs) == sum(m.haber for m in movs)
    prima = [m for m in movs if m.cuenta_codigo == "510536"]
    assert len(prima) == 1 and prima[0].debe == D("1100000.00")


def test_la_pantalla_de_la_prima_se_arma_con_la_plantilla_y_las_nominas(api_admin, nomina):
    empleado, _c, devengo = nomina
    r = api_admin.get(f"{PRIMA}render-offcanvas/?empleado_uuid={empleado.uuid}")
    assert r.status_code == 200, r.content
    html = r.content.decode()
    assert 'id="offcanvas-prima-servicios"' in html and "Prima extralegal" in html
    assert str(devengo.uuid) in html and "Ajustar manualmente" in html


def test_el_historial_de_nominas_trae_el_boton_de_la_prima(api_admin, nomina):
    empleado, _c, _d = nomina
    r = api_admin.get(
        f"/api/v1/empleados/{empleado.uuid}/historial-nominas/", HTTP_ACCEPT="text/html"
    )
    assert r.status_code == 200, r.content
    assert f'data-prima-servicios="{empleado.uuid}"' in r.content.decode()


def test_un_contrato_sin_prima_no_deja_calcularla(api_admin, nomina):
    empleado, contrato, _d = nomina
    Contrato.objects.filter(pk=contrato.pk).update(tipo="PRESTACION")
    r = api_admin.post(PRIMA + "calcular/", _cuerpo(empleado), format="json")
    assert r.status_code in (400, 422) and "prima" in str(r.json()).lower()


def test_un_visor_no_calcula_ni_genera_la_prima(api_visor, nomina):
    empleado, _c, devengo = nomina
    assert (
        api_visor.post(PRIMA + "generar/", _cuerpo(empleado, devengo), format="json").status_code
        == 403
    )
