"""Modalidad AIU explicita y plantilla «Cotizacion con AIU» (2026-11-18).

- `Cotizacion.aplica_aiu`: se marca en las que ya traian algun % AIU (antes la modalidad se inferia).
- Siembra la plantilla vigente del ambito AIU con los valores de siempre (A/I/U en 0: los fija el
  administrador desde la UI). Las cuatro existentes quedan como las normales.
"""

import datetime

from django.db import migrations, models
from django.db.models import F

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


def marcar_aiu(apps, schema_editor):
    Cotizacion = apps.get_model("cotizaciones", "Cotizacion")
    Cotizacion.objects.annotate(
        _aiu=F("porcentaje_aiu_admin")
        + F("porcentaje_aiu_imprevistos")
        + F("porcentaje_aiu_utilidad")
    ).filter(_aiu__gt=0).update(aplica_aiu=True)


def sembrar(apps, schema_editor):
    """Idempotente (conftest la re-ejecuta en cada sesion de pytest)."""
    Plantilla = apps.get_model("cotizaciones", "PlantillaCotizacion")
    if Plantilla.objects.filter(ambito="AIU", activa=True).exists():
        return
    Plantilla.objects.get_or_create(
        nombre="Cotización con AIU",
        version=1,
        defaults={
            "ambito": "AIU",
            "descripcion": (
                "Cotizaciones con AIU: A, I y U sobre el valor sin IVA; IVA 19 % solo sobre la utilidad."
            ),
            "parametros": _PARAMETROS,
            "activa": True,
            "vigente_desde": datetime.date.today(),
        },
    )


def borrar(apps, schema_editor):
    apps.get_model("cotizaciones", "PlantillaCotizacion").objects.filter(ambito="AIU").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("cotizaciones", "0004_seed_plantillas_cotizacion"),
    ]

    operations = [
        migrations.AddField(
            model_name="cotizacion",
            name="aplica_aiu",
            field=models.BooleanField(default=False),
        ),
        migrations.AlterField(
            model_name="plantillacotizacion",
            name="ambito",
            field=models.CharField(
                choices=[
                    ("GENERAL", "General (todas las cotizaciones)"),
                    ("MIXTO", "Mixto"),
                    ("PRODUCTOS", "Productos"),
                    ("SERVICIOS", "Servicios"),
                    ("AIU", "Cotización con AIU"),
                ],
                default="GENERAL",
                max_length=30,
            ),
        ),
        migrations.RunPython(marcar_aiu, migrations.RunPython.noop),
        migrations.RunPython(sembrar, borrar),
    ]
