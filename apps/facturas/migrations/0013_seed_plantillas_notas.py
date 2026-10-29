"""Siembra la plantilla vigente de la nota credito y de la nota debito.

El sistema identifica al cargar cada documento (venta, compra, nota credito, nota debito) y lo procesa
bajo la plantilla de su tipo. Parten del comportamiento de siempre; lo que cada tipo exige lo define el
administrador desde la UI.
"""

import datetime

from django.db import migrations

_PARAMETROS = {
    "identificacion": {
        "exige_cufe": False,
        "exige_factura_original": False,
        "admite_documento_ajeno": False,
    },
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
    ("NOTA_CREDITO", "Nota crédito"),
    ("NOTA_DEBITO", "Nota débito"),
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
                "descripcion": "Reglas de gobernanza del tipo de documento (editables desde la UI).",
                "parametros": _PARAMETROS,
                "activa": True,
                "vigente_desde": hoy,
            },
        )


def borrar(apps, schema_editor):
    apps.get_model("facturas", "PlantillaFactura").objects.filter(
        ambito__in=["NOTA_CREDITO", "NOTA_DEBITO"]
    ).delete()


class Migration(migrations.Migration):
    dependencies = [("facturas", "0012_plantillas_factura_tipos_documento")]

    operations = [migrations.RunPython(sembrar, borrar)]
