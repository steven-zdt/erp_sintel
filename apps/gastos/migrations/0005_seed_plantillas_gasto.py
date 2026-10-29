"""Siembra la plantilla general y una plantilla vigente por tipo de gasto.

Todas parten del comportamiento de siempre (nada obligatorio, IVA y retenciones segun el tercero).
Diferencias sembradas, editables desde la UI:
- Aportes, impuestos y costos financieros no llevan IVA ni retenciones al proveedor.
- Honorarios, servicios profesionales y arrendamientos exigen la descripcion del servicio.
"""

import datetime

from django.db import migrations

_SIN_IMPUESTOS = {
    "IMPUESTOS_TASAS",
    "TRIBUTARIOS",
    "SEGURIDAD_SOCIAL",
    "PARAFISCALES",
    "GASTOS_FINANCIEROS",
}
_EXIGEN_DESCRIPCION = {"HONORARIOS", "SERVICIOS_PROFESIONALES", "ARRENDAMIENTOS"}

_CATEGORIAS = [
    ("ARRENDAMIENTOS", "Arrendamientos"),
    ("SERVICIOS_PUBLICOS", "Servicios Publicos"),
    ("PAPELERIA_UTILES", "Papeleria y Utiles"),
    ("MANTENIMIENTO_REPARACIONES", "Mantenimiento y Reparaciones"),
    ("EQUIPOS_HERRAMIENTAS", "Equipos y Herramientas"),
    ("LICENCIAS_SOFTWARE", "Licencias y Software"),
    ("HOSTING_DOMINIO", "Hosting y Dominios"),
    ("TRANSPORTE_FLETES", "Transporte y Fletes"),
    ("COMBUSTIBLE", "Combustible"),
    ("VIATICOS", "Viaticos"),
    ("PUBLICIDAD_MARKETING", "Publicidad y Marketing"),
    ("SEGUROS", "Seguros"),
    ("IMPUESTOS_TASAS", "Impuestos, Tasas y Contribuciones"),
    ("HONORARIOS", "Honorarios"),
    ("SERVICIOS_PROFESIONALES", "Servicios Profesionales"),
    ("ASEO_CAFETERIA", "Aseo y Cafeteria"),
    ("VIGILANCIA_SEGURIDAD", "Vigilancia y Seguridad"),
    ("CAPACITACION", "Capacitacion"),
    ("GASTOS_FINANCIEROS", "Gastos Financieros"),
    ("COMISIONES_BANCARIAS", "Comisiones Bancarias"),
    ("SUSCRIPCIONES", "Suscripciones"),
    ("ELEMENTOS_PROTECCION", "Elementos de Proteccion"),
    ("MATERIALES_INSUMOS", "Materiales e Insumos"),
    ("ADECUACIONES_INSTALACIONES", "Adecuaciones e Instalaciones"),
    ("COMUNICACIONES", "Comunicaciones"),
    ("ENERGIA", "Energia"),
    ("LIMPEZA_ASEO", "Limpieza y Aseo"),
    ("TECNOLOGIA_INFORMATICA", "Tecnologia e Informatica"),
    ("GASTOS_LEGALES", "Gastos Legales"),
    ("SEGURIDAD_SOCIAL", "Seguridad Social (aportes del empleador)"),
    ("PARAFISCALES", "Parafiscales (Caja, SENA, ICBF)"),
    ("TRIBUTARIOS", "Gastos Tributarios"),
    ("OTROS", "Otros Gastos"),
]


def _parametros(categoria):
    sin_impuestos = categoria in _SIN_IMPUESTOS
    return {
        "requisitos": {
            "numero_documento_proveedor": False,
            "descripcion": categoria in _EXIGEN_DESCRIPCION,
            "proyecto": False,
            "movimiento_inventario": False,
        },
        "impuestos": {
            "iva_permitido": not sin_impuestos,
            "iva_max_pct": 100,
            "retefuente_aplica": not sin_impuestos,
            "retefuente_base_minima": 0,
            "reteica_aplica": not sin_impuestos,
            "reteica_base_minima": 0,
            "reteiva_aplica": not sin_impuestos,
        },
        "limites": {"monto_maximo": 0, "facturable_permitido": True},
    }


def sembrar(apps, schema_editor):
    Plantilla = apps.get_model("gastos", "PlantillaGasto")
    hoy = datetime.date.today()
    filas = [("GENERAL", "Plantilla general de gastos")] + [
        (codigo, f"Gasto: {nombre}") for codigo, nombre in _CATEGORIAS
    ]
    for ambito, nombre in filas:
        if Plantilla.objects.filter(ambito=ambito, activa=True).exists():
            continue
        Plantilla.objects.get_or_create(
            nombre=nombre,
            version=1,
            defaults={
                "ambito": ambito,
                "descripcion": "Reglas de gobernanza del tipo de gasto (editables desde la UI).",
                "parametros": _parametros(ambito),
                "activa": True,
                "vigente_desde": hoy,
            },
        )


def borrar(apps, schema_editor):
    apps.get_model("gastos", "PlantillaGasto").objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [("gastos", "0004_plantillas_gasto")]

    operations = [migrations.RunPython(sembrar, borrar)]
