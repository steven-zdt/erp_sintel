"""Siembra la plantilla general y una vigente por tipo de persona del cliente.

Todas parten del comportamiento de siempre (nada obligatorio y sin topes): lo que cada tipo exige lo
define el administrador desde la UI. Las ventas ya existentes no se tocan: sin copia de plantilla no
se validan.
"""

import datetime

from django.db import migrations

_PARAMETROS = {
    "requisitos": {"fecha_vencimiento": False, "proyecto": False, "observaciones": False},
    "limites": {"valor_maximo": 0, "plazo_maximo_dias": 0, "items_maximos": 0, "iva_maximo_pct": 0},
    "facturacion": {"exige_proyecto": False, "exige_fecha_vencimiento": False},
}

_FILAS = [
    ("GENERAL", "Plantilla general de ventas"),
    ("NATURAL", "Venta: Cliente persona natural"),
    ("JURIDICA", "Venta: Cliente persona jurídica"),
]


def sembrar(apps, schema_editor):
    Plantilla = apps.get_model("ventas", "PlantillaVenta")
    hoy = datetime.date.today()
    for ambito, nombre in _FILAS:
        if Plantilla.objects.filter(ambito=ambito, activa=True).exists():
            continue
        Plantilla.objects.get_or_create(
            nombre=nombre,
            version=1,
            defaults={
                "ambito": ambito,
                "descripcion": "Reglas de gobernanza del tipo de persona del cliente (editables desde la UI).",
                "parametros": _PARAMETROS,
                "activa": True,
                "vigente_desde": hoy,
            },
        )


def borrar(apps, schema_editor):
    apps.get_model("ventas", "PlantillaVenta").objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [("ventas", "0003_plantillas_venta")]

    operations = [migrations.RunPython(sembrar, borrar)]
