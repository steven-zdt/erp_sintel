"""Siembra la plantilla general y una vigente por naturaleza (venta / compra).

Todas parten del comportamiento de siempre (fecha de pago obligatoria, sin fechas futuras ni anteriores
a la emision, la nota credito total anula): lo que cada naturaleza exige lo define el administrador
desde la UI. Las facturas ya cargadas no se tocan: sin copia de plantilla se gestionan con esos mismos
valores por defecto.
"""

import datetime

from django.db import migrations

_PARAMETROS = {
    "pago": {
        "exige_fecha_pago": True,
        "admite_fecha_futura": False,
        "admite_antes_de_emision": False,
        "plazo_maximo_dias": 0,
        "exige_sede": False,
        "exige_categoria_definida": False,
        "exige_forma_pago": False,
    },
    "anulacion": {"nota_total_anula": True, "no_anular_si_pagada": False},
}

_FILAS = [
    ("GENERAL", "Plantilla general de facturas"),
    ("VENTA", "Factura de venta"),
    ("COMPRA", "Factura de compra"),
]


def sembrar(apps, schema_editor):
    Plantilla = apps.get_model("facturas", "PlantillaFactura")
    hoy = datetime.date.today()
    for ambito, nombre in _FILAS:
        if Plantilla.objects.filter(ambito=ambito, activa=True).exists():
            continue
        Plantilla.objects.get_or_create(
            nombre=nombre,
            version=1,
            defaults={
                "ambito": ambito,
                "descripcion": "Reglas de gobernanza de la naturaleza de la factura (editables desde la UI).",
                "parametros": _PARAMETROS,
                "activa": True,
                "vigente_desde": hoy,
            },
        )


def borrar(apps, schema_editor):
    apps.get_model("facturas", "PlantillaFactura").objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [("facturas", "0010_plantillas_factura")]

    operations = [migrations.RunPython(sembrar, borrar)]
