"""Siembra una plantilla vigente por tipo de contrato y la asigna a los contratos existentes.

Indefinido, fijo y obra o labor: todo lo de ley (CST). Prestacion de servicios: honorarios sin
prestaciones ni indemnizacion, con la seguridad social a cargo del contratista.
"""

import datetime

from django.db import migrations

_LABORAL = {
    "prima": True,
    "cesantias": True,
    "vacaciones": True,
    "auxilio_transporte": True,
    "recargos_extras": True,
    "indemnizacion": True,
    "pila_empleador": True,
    "nomina_electronica": True,
}


def _base(naturaleza):
    return {
        # Sin "smlmv": sigue al valor de settings.SMLMV_VIGENTE hasta que se edite en la UI.
        "general": {"dias_mes": 30, "horas_mes": 200},
        "naturaleza": dict(naturaleza),
        "pila": {
            "salud_empleado_pct": 4,
            "pension_empleado_pct": 4,
            "eps_patronal_pct": 8.5,
            "pension_patronal_pct": 12,
            "caja_pct": 4,
            "icbf_pct": 3,
            "sena_pct": 2,
            "arl_riesgo_I": 0.522,
            "arl_riesgo_II": 1.044,
            "arl_riesgo_III": 2.436,
            "arl_riesgo_IV": 4.35,
            "arl_riesgo_V": 6.96,
        },
        "recargos": {
            "he_diurna": 1.25,
            "he_nocturna": 1.75,
            "rec_nocturno": 0.35,
            "rec_festivo": 1.75,
        },
        "cesantias": {
            "dias_anio": 360,
            "intereses_pct_anual": 12,
            "incluir_auxilio": True,
            "incluir_variable": True,
        },
        "prima": {"dias_anio": 360, "incluir_auxilio": True, "incluir_variable": True},
        "vacaciones": {
            "dias_habiles_anio": 15,
            "dias_anio": 360,
            "incluir_auxilio": False,
            "incluir_variable": False,
        },
        "indemnizacion": {
            "umbral_smlmv": 10,
            "indef_menor_dias_base": 30,
            "indef_menor_dias_adicional": 20,
            "indef_mayor_dias_base": 20,
            "indef_mayor_dias_adicional": 15,
            "obra_minimo_dias": 15,
        },
    }


PLANTILLAS = [
    (
        "INDEF",
        "Contrato a término indefinido",
        "Todo lo de ley en Colombia: prima, cesantías e intereses, vacaciones, auxilio de transporte, "
        "recargos, indemnización (art. 64 CST), PILA con aportes del empleado y del empleador y "
        "nómina electrónica DIAN.",
        _LABORAL,
    ),
    (
        "FIJO",
        "Contrato a término fijo",
        "Todo lo de ley en Colombia. La indemnización por despido sin justa causa es el tiempo que "
        "falta para el vencimiento pactado.",
        _LABORAL,
    ),
    (
        "OBRA",
        "Contrato de obra o labor",
        "Todo lo de ley en Colombia. La indemnización es el tiempo que falta de la obra (mínimo 15 días).",
        _LABORAL,
    ),
    (
        "PRESTACION",
        "Prestación de servicios (honorarios)",
        "Contrato civil: honorarios todo incluido, sin prima, cesantías, vacaciones, auxilio ni "
        "indemnización. El contratista paga toda su seguridad social (PILA) y no hay nómina electrónica.",
        {clave: False for clave in _LABORAL},
    ),
]


def sembrar(apps, schema_editor):
    Plantilla = apps.get_model("empleados", "PlantillaLiquidacion")
    Contrato = apps.get_model("empleados", "Contrato")
    hoy = datetime.date.today()
    for ambito, nombre, descripcion, naturaleza in PLANTILLAS:
        if Plantilla.objects.filter(ambito=ambito).exists():
            continue
        Plantilla.objects.create(
            nombre=nombre,
            version=1,
            descripcion=descripcion,
            ambito=ambito,
            parametros=_base(naturaleza),
            activa=True,
            vigente_desde=hoy,
        )
    # Los contratos existentes quedan con la plantilla de su tipo (y su copia).
    for contrato in Contrato.objects.filter(plantilla__isnull=True, plantilla_snapshot__isnull=True):
        plantilla = Plantilla.objects.filter(ambito=contrato.tipo, activa=True).first()
        if plantilla is None:
            continue
        contrato.plantilla = plantilla
        contrato.plantilla_snapshot = {
            "uuid": str(plantilla.uuid),
            "nombre": plantilla.nombre,
            "version": plantilla.version,
            "ambito": plantilla.ambito,
            "parametros": plantilla.parametros,
        }
        contrato.save(update_fields=["plantilla", "plantilla_snapshot"])


class Migration(migrations.Migration):
    dependencies = [("empleados", "0006_contrato_plantilla")]

    operations = [migrations.RunPython(sembrar, migrations.RunPython.noop)]
