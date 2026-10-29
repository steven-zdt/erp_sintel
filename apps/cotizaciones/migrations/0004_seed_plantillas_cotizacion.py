"""Siembra la plantilla general y una vigente por tipo de cotizacion.

Todas parten del comportamiento de siempre (IVA 19 %, AIU en 0, nada obligatorio y sin topes):
lo que cada tipo exige lo define el administrador desde la UI. Las cotizaciones ya existentes no se tocan: sin copia de plantilla no se validan.
"""

import datetime

from django.db import migrations

_PARAMETROS = {
    "requisitos": {"cliente_registrado": False, "sede": False},
    "impuestos": {
        "iva_defecto_pct": 19,
        "iva_editable": True,
        "aiu_admin_defecto_pct": 0,
        "aiu_imprevistos_defecto_pct": 0,
        "aiu_utilidad_defecto_pct": 0,
        "aiu_maximo_pct": 0,
    },
    "items": {"utilidad_minima_pct": 0, "utilidad_maxima_pct": 0},
    "envio": {"exige_items": False, "valor_minimo": 0},
}

_FILAS = [
    ("GENERAL", "Plantilla general de cotizaciones"),
    ("MIXTO", "Cotización: Mixta"),
    ("PRODUCTOS", "Cotización: Productos"),
    ("SERVICIOS", "Cotización: Servicios"),
]


def sembrar(apps, schema_editor):
    Plantilla = apps.get_model("cotizaciones", "PlantillaCotizacion")
    hoy = datetime.date.today()
    for ambito, nombre in _FILAS:
        if Plantilla.objects.filter(ambito=ambito, activa=True).exists():
            continue
        Plantilla.objects.get_or_create(
            nombre=nombre,
            version=1,
            defaults={
                "ambito": ambito,
                "descripcion": "Reglas de gobernanza del tipo de cotizacion (editables desde la UI).",
                "parametros": _PARAMETROS,
                "activa": True,
                "vigente_desde": hoy,
            },
        )


def borrar(apps, schema_editor):
    apps.get_model("cotizaciones", "PlantillaCotizacion").objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [("cotizaciones", "0003_plantillas_cotizacion")]

    operations = [migrations.RunPython(sembrar, borrar)]
