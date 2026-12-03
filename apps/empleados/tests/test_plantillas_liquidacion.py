"""
Plantillas normativas de liquidacion (rediseño: reglas laborales editables desde la UI).

Cubre: parametros por defecto = valores historicos del codigo, validacion, API (CRUD, duplicar,
activar, permisos), que el calculo de prestaciones, la nomina individual y la indemnizacion lean la
plantilla, la copia historica en cada liquidacion y el tiempo de calculo.
"""

import time
from datetime import date
from decimal import Decimal

import pytest
from rest_framework.exceptions import ValidationError

from apps.empleados.models import (
    Contrato,
    Devengo,
    Empleado,
    LiquidacionPrestacion,
    PlantillaLiquidacion,
)
from apps.empleados.services.business_service import NominaCalculationService
from apps.empleados.services.liquidacion_formal import LiquidacionFormalService
from apps.empleados.services.plantilla_parametros import (
    ParametrosNormativos,
    parametros_defecto,
    validar_parametros,
)
from apps.empleados.services.plantilla_service import PlantillaLiquidacionService, resolver

PLANTILLAS = "/api/v1/empleados/plantillas-liquidacion/"
LIQ = "/api/v1/empleados/liquidaciones-prestaciones/"
BASE = {"fecha_inicio": date(2025, 1, 1), "sueldo_basico": 1750905, "auxilio_transporte": 249095}


def _contrato(documento="7001", tipo="INDEF", salario="1750905"):
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento=documento,
        primer_nombre="Plantilla",
        primer_apellido=documento,
        email=f"{documento}@example.com",
        eps="EPS001",
        afp="AFP001",
        arl="ARL001",
        fecha_ingreso="2025-01-01",
        estado="ACTIVO",
    )
    contrato = Contrato.objects.create(
        empleado=empleado,
        tipo=tipo,
        fecha_inicio="2025-01-01",
        fecha_fin="2027-12-31" if tipo in ("FIJO", "OBRA") else None,
        salario_mensual=Decimal(salario),
        auxilio_transporte=Decimal("249095"),
        cargo="Tecnico",
    )
    Devengo.objects.create(
        empleado=empleado,
        contrato=contrato,
        periodo_mes="2026-01",
        fecha_pago="2026-01-30",
        salario_base=Decimal(salario),
        salud_empleado=Decimal("70000"),
        pension_empleado=Decimal("70000"),
        neto_pagar=Decimal("1900000"),
        anulado=False,
    )
    return Contrato.objects.get(pk=contrato.pk)


def _plantilla_con(**secciones):
    """Plantilla nueva (inactiva) con los valores por defecto cambiados en las secciones dadas."""
    params = parametros_defecto()
    for seccion, valores in secciones.items():
        params[seccion].update(valores)
    return PlantillaLiquidacionService.crear(nombre="Prueba", parametros=params)


@pytest.fixture
def activa(db):
    """La plantilla general vigente, como la deja la migracion de siembra (los tests transaccionales
    de otras apps vacian la tabla, asi que no se depende de que la fila ya exista)."""
    PlantillaLiquidacion.objects.all().delete()
    return PlantillaLiquidacion.objects.create(
        nombre="Normativa laboral Colombia",
        version=1,
        ambito="GENERAL",
        parametros={"general": {"dias_mes": 30, "horas_mes": 200}},
        activa=True,
    )


# --- Parametros ---------------------------------------------------------------------------------


def test_la_plantilla_sembrada_da_los_mismos_resultados_que_el_codigo_historico(activa):
    # 2.000.000 de base: la prima de un semestre y las cesantias con intereses de 12 %.
    f = LiquidacionFormalService.calcular(
        **BASE,
        fecha_terminacion="2025-12-31",
        tipo_liquidacion="CESANTIAS",
        parametros=ParametrosNormativos(activa.parametros),
    )
    assert f["valor_cesantias"] == Decimal("2000000.00")
    assert f["valor_intereses_cesantias"] == Decimal("240000.00")
    assert resolver()[0] == activa


def test_validar_parametros_rechaza_lo_desconocido_y_fuera_de_rango():
    for malo in (
        {"pila": {"salud_empleado_pct": 140}},
        {"pila": {"no_existe": 1}},
        {"seccion_falsa": {}},
        {"cesantias": {"incluir_auxilio": "si"}},
        {"general": {"dias_mes": 0}},
        {"prima": {"dias_anio": True}},
    ):
        with pytest.raises(ValidationError):
            validar_parametros(malo)
    ok = validar_parametros({"pila": {"salud_empleado_pct": 5}})
    assert ok["pila"]["salud_empleado_pct"] == 5 and ok["pila"]["pension_empleado_pct"] == 4


# --- API ----------------------------------------------------------------------------------------


def test_admin_crea_edita_duplica_y_activa(api_admin, activa):
    r = api_admin.post(
        PLANTILLAS,
        {"nombre": "Reforma 2027", "parametros": {"pila": {"salud_empleado_pct": 3.5}}},
        format="json",
    )
    assert r.status_code == 201, r.content
    uuid = r.json()["uuid"]
    assert r.json()["version"] == 1 and r.json()["activa"] is False
    assert r.json()["parametros"]["pila"]["pension_empleado_pct"] == 4  # completado con el defecto

    r = api_admin.patch(
        f"{PLANTILLAS}{uuid}/", {"parametros": {"prima": {"dias_anio": 400}}}, format="json"
    )
    assert r.status_code == 200, r.content
    assert r.json()["parametros"]["prima"]["dias_anio"] == 400

    r = api_admin.post(f"{PLANTILLAS}{uuid}/duplicar/", {}, format="json")
    assert (
        r.status_code == 201 and r.json()["version"] == 2 and r.json()["nombre"] == "Reforma 2027"
    )

    r = api_admin.post(f"{PLANTILLAS}{uuid}/activar/")
    assert r.status_code == 200 and r.json()["activa"] is True
    activa.refresh_from_db()
    assert activa.activa is False  # la anterior pasa a historica
    assert PlantillaLiquidacion.objects.filter(activa=True, ambito="GENERAL").count() == 1

    # Decision del usuario 2026-11-30: se elimina en cualquier estado, tambien la vigente.
    assert api_admin.delete(f"{PLANTILLAS}{uuid}/").status_code == 200
    assert api_admin.delete(f"{PLANTILLAS}{activa.uuid}/").status_code == 200


def test_parametros_invalidos_se_rechazan_por_api(api_admin):
    r = api_admin.post(
        PLANTILLAS,
        {"nombre": "Mala", "parametros": {"pila": {"salud_empleado_pct": 500}}},
        format="json",
    )
    assert r.status_code in (400, 422)
    assert "salud_empleado_pct" in r.content.decode()


def test_permisos_por_rol(api_operador, api_visor, api_admin, activa):
    assert api_operador.get(PLANTILLAS).status_code == 200
    assert api_operador.post(PLANTILLAS, {"nombre": "X"}, format="json").status_code == 403
    assert api_operador.post(f"{PLANTILLAS}{activa.uuid}/activar/").status_code == 403
    assert api_visor.get(PLANTILLAS).status_code == 403
    esquema = api_admin.get(f"{PLANTILLAS}esquema/").json()
    assert {s["seccion"] for s in esquema["esquema"]} >= {
        "pila",
        "cesantias",
        "prima",
        "vacaciones",
    }
    assert esquema["defecto"]["pila"]["salud_empleado_pct"] == 4


# --- El calculo lee la plantilla ----------------------------------------------------------------


def test_prestaciones_usan_la_plantilla_elegida_y_muestran_los_pasos(api_admin, activa):
    contrato = _contrato()
    # Prima con divisor 400 (mitad) y sin auxilio de transporte en la base.
    p = _plantilla_con(prima={"dias_anio": 180, "incluir_auxilio": False})
    url = f"{LIQ}simular/?contrato_uuid={contrato.uuid}&fecha_corte=2026-06-30&tipo_liquidacion=PRIMA_SERVICIOS"

    por_defecto = api_admin.get(url).json()
    elegida = api_admin.get(f"{url}&plantilla_uuid={p.uuid}").json()

    # 2.000.000/360 x 180 = 1.000.000 por defecto; 1.750.905/400 x 180 = 437.726,25 con la plantilla.
    assert Decimal(por_defecto["valor_total"]) == Decimal("1000000.00")
    assert Decimal(elegida["valor_total"]) == Decimal("1750905.00")
    assert (
        elegida["plantilla"]["uuid"] == str(p.uuid)
        and por_defecto["plantilla"]["nombre"] == activa.nombre
    )
    pasos = elegida["pasos"]
    assert pasos[0]["concepto"] == "Prima de servicios" and "÷ 180" in pasos[0]["formula"]
    assert pasos[-1]["concepto"] == "Total a pagar"


def test_la_activa_aplica_sola_y_el_ambito_por_tipo_de_contrato_gana(api_admin, activa):
    contrato_fijo = _contrato("7002", tipo="FIJO")
    contrato_indef = _contrato("7003", tipo="INDEF")
    general = PlantillaLiquidacionService.activar(_plantilla_con(prima={"dias_anio": 400}))
    fijo = PlantillaLiquidacionService.crear(
        nombre="Fijo", ambito="FIJO", parametros={"prima": {"dias_anio": 180}}
    )
    PlantillaLiquidacionService.activar(fijo)

    def prima(contrato):
        r = api_admin.get(
            f"{LIQ}simular/?contrato_uuid={contrato.uuid}&fecha_corte=2026-06-30&tipo_liquidacion=PRIMA_SERVICIOS"
        )
        return Decimal(r.json()["valor_total"])

    assert prima(contrato_indef) == Decimal("900000.00")  # general: 2.000.000/400 x 180 = 900.000
    assert prima(contrato_fijo) == Decimal("2000000.00")  # ambito FIJO: 2.000.000/180 x 180
    assert resolver(tipo_contrato="OBRA")[0] == general  # sin plantilla del tipo: la general


def test_la_liquidacion_guarda_una_copia_de_la_regla_aunque_la_plantilla_cambie(api_admin, activa):
    contrato = _contrato()
    p = _plantilla_con(prima={"dias_anio": 400})
    r = api_admin.post(
        LIQ,
        {
            "empleado_id": contrato.empleado_id,
            "contrato_id": contrato.id,
            "tipo_liquidacion": "PRIMA_SERVICIOS",
            "fecha_corte": "2026-06-30",
            "plantilla_uuid": str(p.uuid),
        },
        format="json",
    )
    assert r.status_code == 201, r.content
    cuerpo = r.json()
    assert cuerpo["plantilla_uuid"] == str(p.uuid)
    assert cuerpo["plantilla_snapshot"]["parametros"]["prima"]["dias_anio"] == 400
    assert cuerpo["desglose_conceptos"]["pasos"][0]["concepto"] == "Prima de servicios"
    valor = Decimal(cuerpo["valor_total"])

    # Cambia la ley: se edita la plantilla. La liquidacion ya hecha no se altera.
    api_admin.patch(
        f"{PLANTILLAS}{p.uuid}/", {"parametros": {"prima": {"dias_anio": 360}}}, format="json"
    )
    liq = LiquidacionPrestacion.objects.get(uuid=cuerpo["uuid"])
    assert liq.valor_total == valor
    assert liq.plantilla_snapshot["parametros"]["prima"]["dias_anio"] == 400
    # ...y borrar la plantilla tampoco borra la regla con la que se calculo.
    api_admin.delete(f"{PLANTILLAS}{p.uuid}/")
    liq.refresh_from_db()
    assert liq.plantilla is None and liq.plantilla_snapshot["nombre"] == "Prueba"


def test_nomina_individual_lee_los_porcentajes_de_la_plantilla_activa(activa):
    contrato = _contrato("7004")
    antes = NominaCalculationService.calcular_liquidacion(contrato, dias_laborados=30)
    PlantillaLiquidacionService.activar(
        _plantilla_con(pila={"salud_empleado_pct": 5, "pension_empleado_pct": 6})
    )
    despues = NominaCalculationService.calcular_liquidacion(contrato, dias_laborados=30)

    ibc = Decimal(str(parametros_defecto()["general"]["smlmv"]))
    assert Decimal(antes["salud_empleado"]) == (ibc * Decimal("0.04")).quantize(Decimal("0.01"))
    assert Decimal(despues["salud_empleado"]) == (ibc * Decimal("0.05")).quantize(Decimal("0.01"))
    assert Decimal(despues["pension_empleado"]) == (ibc * Decimal("0.06")).quantize(Decimal("0.01"))
    assert Decimal(despues["neto_pagar"]) < Decimal(antes["neto_pagar"])


def test_indemnizacion_lee_la_plantilla(activa):
    contrato = _contrato("7005", tipo="INDEF")
    base = NominaCalculationService.calcular_indemnizacion_despido(
        contrato, date(2026, 6, 30), "SIN_JUSTA_CAUSA"
    )
    PlantillaLiquidacionService.activar(_plantilla_con(indemnizacion={"indef_menor_dias_base": 60}))
    mas = NominaCalculationService.calcular_indemnizacion_despido(
        contrato, date(2026, 6, 30), "SIN_JUSTA_CAUSA"
    )
    assert mas["dias"] > base["dias"]
    assert mas["valor"] > base["valor"]


def test_calculo_de_prestaciones_con_plantilla_responde_en_menos_de_200_ms(activa):
    contrato = _contrato("7006")
    mejor = min(
        _medir(
            lambda: NominaCalculationService.calcular_liquidacion_prestaciones(
                contrato, "PRIMA_SERVICIOS", "2026-06-30"
            )
        )
        for _ in range(3)
    )
    assert mejor < 0.2, f"{mejor * 1000:.0f} ms"


def _medir(fn) -> float:
    t0 = time.perf_counter()
    fn()
    return time.perf_counter() - t0


def test_la_pantalla_muestra_la_regla_usada_y_el_selector(api_admin, activa):
    contrato = _contrato("7007")
    p = _plantilla_con(prima={"dias_anio": 400})
    r = api_admin.post(
        LIQ,
        {
            "empleado_id": contrato.empleado_id,
            "contrato_id": contrato.id,
            "tipo_liquidacion": "PRIMA_SERVICIOS",
            "fecha_corte": "2026-06-30",
            "plantilla_uuid": str(p.uuid),
        },
        format="json",
    )
    detalle = api_admin.get(f"{LIQ}{r.json()['uuid']}/render-offcanvas/detalle/")
    html = detalle.content.decode()
    assert detalle.status_code == 200
    assert "Reglas aplicadas" in html and "Prueba" in html and "÷ 400" in html

    crear = api_admin.get(f"{LIQ}render-offcanvas/crear/")
    assert 'name="plantilla_uuid"' in crear.content.decode()


def test_la_api_devuelve_los_parametros_completos_aunque_la_plantilla_no_los_fije(
    api_admin, activa
):
    # La sembrada no guarda el SMMLV (sigue a la configuracion): la pantalla igual debe verlo.
    assert "smlmv" not in activa.parametros.get("general", {})
    lista = api_admin.get(PLANTILLAS).json()
    assert lista[0]["parametros"]["general"]["smlmv"] > 0


# --- La plantilla gobierna cada tipo de contrato --------------------------------------------------

CONTRATOS = "/api/v1/empleados/contratos/"


def _empleado(documento):
    return Empleado.objects.create(
        tipo_documento="CC",
        numero_documento=documento,
        primer_nombre="Tipo",
        primer_apellido=documento,
        email=f"{documento}@example.com",
        eps="EPS001",
        afp="AFP001",
        arl="ARL001",
        fecha_ingreso="2025-01-01",
        estado="ACTIVO",
    )


def _crear_contrato_api(api, empleado, tipo="INDEF", **extra):
    return api.post(
        CONTRATOS,
        {
            "empleado": empleado.id,
            "tipo": tipo,
            "fecha_inicio": "2025-01-01",
            "salario_mensual": "1750905",
            "auxilio_transporte": "249095",
            "cargo": "Tecnico",
            **({"fecha_fin": "2027-12-31"} if tipo in ("FIJO", "OBRA") else {}),
            **extra,
        },
        format="json",
    )


def _plantilla_tipo(ambito, naturaleza=None, **secciones):
    params = parametros_defecto()
    params["naturaleza"].update(naturaleza or {})
    for seccion, valores in secciones.items():
        params[seccion].update(valores)
    plantilla = PlantillaLiquidacionService.crear(
        nombre=f"Tipo {ambito}", ambito=ambito, parametros=params
    )
    return PlantillaLiquidacionService.activar(plantilla)


def test_el_contrato_toma_la_plantilla_vigente_de_su_tipo_y_guarda_una_copia(api_admin, activa):
    vigente = _plantilla_tipo("INDEF", prima={"dias_anio": 400})
    r = _crear_contrato_api(api_admin, _empleado("7101"), "INDEF")
    assert r.status_code == 201, r.content
    assert r.json()["plantilla_resumen"]["uuid"] == str(vigente.uuid)

    contrato = Contrato.objects.get(uuid=r.json()["uuid"])
    assert contrato.plantilla == vigente
    assert contrato.plantilla_snapshot["parametros"]["prima"]["dias_anio"] == 400
    # Una plantilla creada en la UI fija el SMMLV; la sembrada (sin SMMLV) sigue a la configuracion.
    assert (
        contrato.plantilla_snapshot["parametros"]["general"]["smlmv"]
        == (vigente.parametros["general"]["smlmv"])
    )

    # Reforma: la plantilla del tipo cambia, pero el contrato ya creado conserva su copia.
    api_admin.patch(
        f"{PLANTILLAS}{vigente.uuid}/", {"parametros": {"prima": {"dias_anio": 360}}}, format="json"
    )
    assert resolver(contrato=contrato)[1].dec("prima", "dias_anio") == 400
    # Un contrato nuevo del mismo tipo ya toma la regla reformada.
    r2 = _crear_contrato_api(api_admin, _empleado("7102"), "INDEF")
    assert (
        Contrato.objects.get(uuid=r2.json()["uuid"]).plantilla_snapshot["parametros"]["prima"][
            "dias_anio"
        ]
        == 360
    )


def test_se_puede_elegir_otra_plantilla_y_cambiar_de_tipo_la_vuelve_a_tomar(api_admin, activa):
    _plantilla_tipo("INDEF")
    fijo = _plantilla_tipo("FIJO", prima={"dias_anio": 180})
    contrato = Contrato.objects.get(
        uuid=_crear_contrato_api(api_admin, _empleado("7103"), "INDEF").json()["uuid"]
    )
    assert contrato.plantilla.ambito == "INDEF"

    r = api_admin.patch(
        f"{CONTRATOS}{contrato.uuid}/",
        {"plantilla_uuid": str(fijo.uuid)},
        format="json",
    )
    assert r.status_code == 200, r.content
    contrato.refresh_from_db()
    assert contrato.plantilla == fijo
    assert contrato.plantilla_snapshot["parametros"]["prima"]["dias_anio"] == 180


def test_prestacion_de_servicios_es_honorarios_sin_prestaciones_ni_pila_del_empleador(activa):
    # Sin plantilla propia del tipo, la general NO le impone prestaciones: el tipo manda.
    contrato = _contrato("7104", tipo="PRESTACION")
    reglas = resolver(tipo_contrato="PRESTACION")[1]
    assert not any(
        reglas.flag("naturaleza", c)
        for c in ("prima", "cesantias", "vacaciones", "auxilio_transporte", "pila_empleador")
    )
    nomina = NominaCalculationService.calcular_liquidacion(contrato, dias_laborados=30)
    assert Decimal(nomina["salud_empleado"]) == 0 and Decimal(nomina["pension_empleado"]) == 0
    assert Decimal(nomina["auxilio_transporte"]) == 0
    aportes = NominaCalculationService.calcular_aportes_patronales(
        Decimal("1750000"), "PRESTACION", reglas=reglas
    )
    assert aportes["total_aportes_patronales"] == 0


def test_la_plantilla_del_tipo_puede_activar_lo_que_la_ley_no_da_por_defecto(activa):
    # Una plantilla de prestacion que si cotiza (p. ej. decision de la empresa): se respeta.
    _plantilla_tipo("PRESTACION", naturaleza={"pila_empleador": True, "auxilio_transporte": True})
    contrato = _contrato("7105", tipo="PRESTACION")
    nomina = NominaCalculationService.calcular_liquidacion(contrato, dias_laborados=30)
    assert Decimal(nomina["salud_empleado"]) > 0 and Decimal(nomina["auxilio_transporte"]) > 0


def test_prima_apagada_en_la_plantilla_bloquea_esa_liquidacion(api_admin, activa):
    contrato = _contrato("7106")
    sin_prima = _plantilla_con(naturaleza={"prima": False})
    url = f"{LIQ}simular/?contrato_uuid={contrato.uuid}&fecha_corte=2026-06-30&tipo_liquidacion=PRIMA_SERVICIOS"
    r = api_admin.get(f"{url}&plantilla_uuid={sin_prima.uuid}")
    assert r.status_code in (400, 422) and "no causa" in r.content.decode()
    # Cesantias si se causan con esa misma plantilla, y la definitiva deja la prima en cero.
    ces = api_admin.get(
        f"{LIQ}simular/?contrato_uuid={contrato.uuid}&fecha_corte=2026-06-30"
        f"&tipo_liquidacion=LIQUIDACION_DEFINITIVA&plantilla_uuid={sin_prima.uuid}"
    ).json()
    assert Decimal(ces["hoja"]["valor_prima"]) == 0 and Decimal(ces["hoja"]["valor_cesantias"]) > 0


def test_indemnizacion_apagada_y_extras_apagadas(activa):
    contrato = _contrato("7107")
    _plantilla_tipo("INDEF", naturaleza={"indemnizacion": False, "recargos_extras": False})
    indem = NominaCalculationService.calcular_indemnizacion_despido(
        contrato, date(2026, 6, 30), "SIN_JUSTA_CAUSA", reglas=resolver(tipo_contrato="INDEF")[1]
    )
    assert indem["valor"] == 0 and "no causa indemnizacion" in indem["explicacion"]
    nomina = NominaCalculationService.calcular_liquidacion(
        contrato,
        dias_laborados=30,
        horas_extras_diurnas=10,
        reglas=resolver(tipo_contrato="INDEF")[1],
    )
    assert Decimal(nomina["valor_horas_extras"]) == 0


def test_sin_nomina_electronica_no_exige_resolucion_dian(activa):
    from apps.empleados.models import ResolucionDIAN
    from apps.empleados.services.business_service import DevengoBusinessService

    contrato = _contrato("7108", tipo="PRESTACION")  # honorarios: sin nomina electronica
    contrato = Contrato.objects.get(pk=contrato.pk)
    datos = {
        "contrato": contrato,
        "periodo_mes": "2026-02",
        "fecha_inicio": date(2026, 2, 1),
        "fecha_fin": date(2026, 2, 15),
        "fecha_pago": date(2026, 2, 15),
        "dias_laborados": Decimal("15"),
    }
    assert not ResolucionDIAN.objects.exists()
    devengo = DevengoBusinessService.procesar_devengo(contrato.empleado, contrato, datos)
    assert devengo.pk and devengo.salud_empleado == 0


def test_el_formulario_de_contrato_ofrece_la_plantilla_y_acepta_vacia(api_admin, activa):
    empleado = _empleado("7109")
    crear = api_admin.get(f"{CONTRATOS}render-offcanvas/crear/?empleado={empleado.id}")
    assert 'name="plantilla_uuid"' in crear.content.decode()

    r = _crear_contrato_api(api_admin, empleado, "INDEF", plantilla_uuid="")
    assert r.status_code == 201, r.content  # "" = automatica (lo que manda el formulario)
    editar = api_admin.get(f"{CONTRATOS}{r.json()['uuid']}/render-offcanvas/editar/")
    assert "Mantener" in editar.content.decode()


# SMLMV_VIGENTE (hallazgo Etapa 7, CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md / memoria.md
# 2026-11-06): sin tabla versionada por año, sin alerta si queda desactualizado. Estos
# tests verifican la alerta nueva (log WARNING, nunca bloquea) en parametros_defecto().
def test_smlmv_sin_confirmar_deja_warning(settings, caplog):
    settings.SMLMV_VIGENTE_ACTUALIZADO = ""
    with caplog.at_level("WARNING", logger="empleados"):
        parametros_defecto()
    assert "nunca se confirmo" in caplog.text


def test_smlmv_confirmado_este_anio_no_deja_warning(settings, caplog):
    settings.SMLMV_VIGENTE_ACTUALIZADO = f"{date.today().year}-01-01"
    with caplog.at_level("WARNING", logger="empleados"):
        parametros_defecto()
    assert "SMLMV_VIGENTE" not in caplog.text


def test_smlmv_confirmado_otro_anio_deja_warning(settings, caplog):
    settings.SMLMV_VIGENTE_ACTUALIZADO = "2020-01-01"
    with caplog.at_level("WARNING", logger="empleados"):
        parametros_defecto()
    assert "se confirmo en 2020" in caplog.text


def test_smlmv_fecha_invalida_deja_warning_sin_reventar(settings, caplog):
    settings.SMLMV_VIGENTE_ACTUALIZADO = "no-es-una-fecha"
    with caplog.at_level("WARNING", logger="empleados"):
        parametros = parametros_defecto()
    assert "no es una fecha" in caplog.text
    assert "smlmv" in parametros["general"]  # nunca bloquea la creacion de la plantilla


def test_neto_de_nomina_es_la_suma_de_los_componentes_redondeados(activa):
    """H-07 del plan de credito: el neto es devengos - descuentos de lo que se guarda, al centavo.

    Si no, el asiento de nomina (que suma esas columnas) no cuadra por $0,01
    (devengo 644: DEBE 1.010.000,00 contra HABER 1.010.000,01).
    """
    contrato = _contrato("7110", salario="1750905")
    for dias in range(1, 31):
        r = NominaCalculationService.calcular_liquidacion(
            contrato, dias_laborados=dias, otros_devengos=100000, prestamos=100000
        )
        d = {k: Decimal(v) for k, v in r.items()}
        esperado = (
            d["salario_base"]
            + d["auxilio_transporte"]
            + d["valor_horas_extras"]
            + Decimal("100000")
            - d["salud_empleado"]
            - d["pension_empleado"]
            - Decimal("100000")
        )
        assert d["neto_pagar"] == esperado, dias
