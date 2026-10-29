"""Siembra la plantilla general y una vigente por tipo de persona.

Todas parten del comportamiento de siempre (nada obligatorio, todo admitido). Diferencias
sembradas, editables desde la UI:
- Persona juridica: exige representante legal (regla previa a las plantillas) y se identifica
  con NIT.
- Persona natural: admite todos los documentos (tambien NIT, por el RUT del comerciante).
Los clientes ya existentes no se tocan: sin copia de plantilla solo rige la regla previa del
representante legal.
"""

import datetime

from django.db import migrations


def _parametros(ambito):
    juridica = ambito == "JURIDICA"
    return {
        "requisitos": {
            "nombre_comercial": False,
            "email": False,
            "telefono": False,
            "direccion": False,
            "ciudad": False,
            "departamento": False,
            "representante_legal": juridica,
            "contacto_comercial": False,
            "cuenta_bancaria": False,
        },
        "documento": {"cc": not juridica, "ce": not juridica, "nit": True, "pa": not juridica},
        "tributario": {"simple": True, "ordinario": True, "no_resp": True},
        "retenciones": {
            "retenedor_permitido": True,
            "retefuente_max_pct": 100,
            "reteica_max_pct": 100,
            "reteiva_max_pct": 100,
        },
    }


_FILAS = [
    ("GENERAL", "Plantilla general de clientes"),
    ("NATURAL", "Cliente: Persona natural"),
    ("JURIDICA", "Cliente: Persona jurídica"),
]


def sembrar(apps, schema_editor):
    Plantilla = apps.get_model("clientes", "PlantillaCliente")
    hoy = datetime.date.today()
    for ambito, nombre in _FILAS:
        if Plantilla.objects.filter(ambito=ambito, activa=True).exists():
            continue
        Plantilla.objects.get_or_create(
            nombre=nombre,
            version=1,
            defaults={
                "ambito": ambito,
                "descripcion": "Reglas de gobernanza del tipo de persona (editables desde la UI).",
                "parametros": _parametros(ambito),
                "activa": True,
                "vigente_desde": hoy,
            },
        )


def borrar(apps, schema_editor):
    apps.get_model("clientes", "PlantillaCliente").objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [("clientes", "0006_plantillas_cliente")]

    operations = [migrations.RunPython(sembrar, borrar)]
