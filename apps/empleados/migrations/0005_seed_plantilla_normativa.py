"""Siembra la plantilla normativa por defecto (los valores que estaban fijos en el codigo)."""

import datetime

from django.db import migrations


def _defecto():
    return {
        # Sin "smlmv": sigue al valor de settings.SMLMV_VIGENTE hasta que se edite en la UI.
        "general": {"dias_mes": 30, "horas_mes": 200},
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


def sembrar(apps, schema_editor):
    Plantilla = apps.get_model("empleados", "PlantillaLiquidacion")
    if Plantilla.objects.exists():
        return
    Plantilla.objects.create(
        nombre="Normativa laboral Colombia",
        version=1,
        descripcion="Reglas vigentes al crear el sistema (Ley 100/1993, Ley 789/2002, CST). "
        "Duplícala para preparar una versión nueva cuando cambie la ley.",
        ambito="GENERAL",
        parametros=_defecto(),
        activa=True,
        vigente_desde=datetime.date.today(),
    )


class Migration(migrations.Migration):
    dependencies = [("empleados", "0004_plantillas_liquidacion")]

    operations = [migrations.RunPython(sembrar, migrations.RunPython.noop)]
