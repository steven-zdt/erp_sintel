"""Siembra la plantilla general y una vigente por tipo de movimiento manual del Kardex.

Todas parten del comportamiento de siempre (nada obligatorio, sin topes): las diferencias
(motivo obligatorio en bajas y ajustes, topes de cantidad o valor) las define el administrador
desde la UI. Los movimientos ya existentes no se tocan: sin copia de plantilla no se validan.
"""

import datetime

from django.db import migrations

_PARAMETROS = {
    "requisitos": {"observaciones": False, "origen_referencia": False},
    "cantidad": {"cantidad_maxima": 0},
    "costo": {"costo_obligatorio": False, "variacion_costo_max_pct": 0, "valor_maximo": 0},
}

_FILAS = [
    ("GENERAL", "Plantilla general de movimientos"),
    ("ENTRADA_COMPRA", "Movimiento: Entrada por compra"),
    ("ENTRADA_AJUSTE", "Movimiento: Entrada por ajuste"),
    ("ENTRADA_DEVOLUCION", "Movimiento: Entrada por devolución"),
    ("SALIDA_VENTA", "Movimiento: Salida por venta"),
    ("SALIDA_BAJA", "Movimiento: Salida por baja"),
    ("SALIDA_CONSUMO", "Movimiento: Salida por consumo"),
    ("ASIGNACION_RESPONSABLE", "Movimiento: Asignación de responsable"),
    ("TRASLADO_MANTENIMIENTO", "Movimiento: Traslado a mantenimiento"),
    ("RETORNO_MANTENIMIENTO", "Movimiento: Retorno de mantenimiento"),
    ("SALIDA_BAJA_ACTIVO", "Movimiento: Baja de activo"),
]


def sembrar(apps, schema_editor):
    Plantilla = apps.get_model("inventario", "PlantillaMovimiento")
    hoy = datetime.date.today()
    for ambito, nombre in _FILAS:
        if Plantilla.objects.filter(ambito=ambito, activa=True).exists():
            continue
        Plantilla.objects.get_or_create(
            nombre=nombre,
            version=1,
            defaults={
                "ambito": ambito,
                "descripcion": "Reglas de gobernanza del tipo de movimiento (editables desde la UI).",
                "parametros": _PARAMETROS,
                "activa": True,
                "vigente_desde": hoy,
            },
        )


def borrar(apps, schema_editor):
    apps.get_model("inventario", "PlantillaMovimiento").objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [("inventario", "0002_plantillas_movimiento")]

    operations = [migrations.RunPython(sembrar, borrar)]
