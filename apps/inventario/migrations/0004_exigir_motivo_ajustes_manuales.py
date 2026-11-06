"""
INV-013 (CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md / memoria.md 2026-11-06): el
seed de 0003 dejo "nada obligatorio" a proposito y documento en su propio
docstring que "las diferencias (motivo obligatorio en bajas y ajustes...) las
define el administrador desde la UI" -- pero nadie lo hizo nunca, asi que un
ajuste de stock (ENTRADA_AJUSTE/SALIDA_BAJA) o una baja de activo
(SALIDA_BAJA_ACTIVO) se podia registrar sin ninguna observacion. Esta
migracion activa `requisitos.observaciones=True` para esos 3 ambitos,
cerrando el gap por defecto (el administrador sigue pudiendo desactivarlo
desde la UI si lo decide -- la plantilla sigue siendo editable, esto solo
cambia el valor inicial).

Idempotente y respeta personalizaciones: si la plantilla activa de un ambito
ya tiene `requisitos.observaciones=True` (el administrador ya lo configuro,
o esta migracion ya corrio), no crea una version nueva. Nunca edita in situ
la plantilla activa -- crea una version nueva (mismo patron que
PlantillaMovimientoService.duplicar()+activar()) y desactiva la anterior, asi
que los movimientos ya existentes conservan su `plantilla_snapshot` congelado
sin cambios.
"""

import datetime

from django.db import migrations
from django.db.models import Max

_AMBITOS_CON_MOTIVO_OBLIGATORIO = ("ENTRADA_AJUSTE", "SALIDA_BAJA", "SALIDA_BAJA_ACTIVO")


def sembrar(apps, schema_editor):
    Plantilla = apps.get_model("inventario", "PlantillaMovimiento")
    hoy = datetime.date.today()

    for ambito in _AMBITOS_CON_MOTIVO_OBLIGATORIO:
        actual = Plantilla.objects.filter(ambito=ambito, activa=True).first()
        if actual is None:
            continue
        requisitos = dict((actual.parametros or {}).get("requisitos") or {})
        if requisitos.get("observaciones") is True:
            continue

        nueva_version = (
            Plantilla.objects.filter(nombre=actual.nombre).aggregate(m=Max("version"))["m"]
            or actual.version
        ) + 1
        parametros_nuevos = dict(actual.parametros or {})
        parametros_nuevos["requisitos"] = {**requisitos, "observaciones": True}

        Plantilla.objects.filter(pk=actual.pk).update(activa=False)
        Plantilla.objects.create(
            nombre=actual.nombre,
            version=nueva_version,
            descripcion=actual.descripcion,
            ambito=actual.ambito,
            parametros=parametros_nuevos,
            activa=True,
            vigente_desde=hoy,
        )


def revertir(apps, schema_editor):
    """No revierte el contenido (seria editar una plantilla que puede ya haber cambiado de
    nuevo por la UI) -- solo documenta que el 'migrate 0003' anterior queda como estaba."""


class Migration(migrations.Migration):
    dependencies = [("inventario", "0003_seed_plantillas_movimiento")]

    operations = [migrations.RunPython(sembrar, revertir)]
