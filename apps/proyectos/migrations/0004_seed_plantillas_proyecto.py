"""Siembra la plantilla general y una vigente por tipo de servicio.

Todas parten del comportamiento de siempre (nada obligatorio, sin topes ni exigencias extra para
avanzar de fase): lo que cada tipo exige lo define el administrador desde la UI. Los proyectos ya
existentes no se tocan: sin copia de plantilla no se validan.
"""

import datetime

from django.db import migrations

_PARAMETROS = {
    "requisitos": {
        "cliente": False,
        "descripcion": False,
        "valor_contrato": False,
        "fecha_inicio": False,
        "fecha_fin_estimada": False,
        "sede": False,
    },
    "contrato": {"valor_minimo": 0, "valor_maximo": 0, "duracion_maxima_dias": 0},
    "fases": {
        "planeacion_exige_supervisor": False,
        "planeacion_exige_proveedor": False,
        "planeacion_exige_cotizacion": False,
        "ejecucion_margen_minimo_pct": 0,
        "cierre_avance_minimo_pct": 0,
    },
}

_FILAS = [
    ("GENERAL", "Plantilla general de proyectos"),
    ("PROYECTO_INTEGRAL", "Proyecto: Proyecto integral"),
    ("INSTALACION", "Proyecto: Instalación técnica"),
    ("MANTENIMIENTO", "Proyecto: Mantenimiento"),
    ("SUPERVISION", "Proyecto: Supervisión / interventoría"),
    ("CONSULTORIA", "Proyecto: Consultoría"),
]


def sembrar(apps, schema_editor):
    Plantilla = apps.get_model("proyectos", "PlantillaProyecto")
    hoy = datetime.date.today()
    for ambito, nombre in _FILAS:
        if Plantilla.objects.filter(ambito=ambito, activa=True).exists():
            continue
        Plantilla.objects.get_or_create(
            nombre=nombre,
            version=1,
            defaults={
                "ambito": ambito,
                "descripcion": "Reglas de gobernanza del tipo de proyecto (editables desde la UI).",
                "parametros": _PARAMETROS,
                "activa": True,
                "vigente_desde": hoy,
            },
        )


def borrar(apps, schema_editor):
    apps.get_model("proyectos", "PlantillaProyecto").objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [("proyectos", "0003_plantillas_proyecto")]

    operations = [migrations.RunPython(sembrar, borrar)]
