"""Actualiza los textos de SOP-10 (PILA) y SOP-16 (extractos), que quedaron desfasados del libro.

Solo cambia un soporte que conserve el texto con que se sembro: lo editado a mano no se toca.
"""

from decimal import Decimal

from django.db import migrations

SEMBRADO = {
    "SOP-10": {
        "ajuste": "PILA pagada por PSE y no registrada (diferencia contra el extracto; no se registro como gasto por decision del usuario).",
        "valor": Decimal("6267300.00"),
        "requerido": "Planillas PILA con el detalle de cotizantes.",
    },
    "SOP-16": {
        "ajuste": "Conciliacion bancaria al 31-dic-2026; los pagos fechados en noviembre quedaron asociados a movimientos de octubre.",
        "valor": None,
        "requerido": "Extractos bancarios de noviembre y diciembre de 2026.",
    },
}

VIGENTE = {
    "SOP-10": {
        "ajuste": (
            "Aportes PILA 2026: el aporte del empleador esta registrado como gasto (documento soporte OPERADOR PILA) y "
            "el del empleado se descargo del pasivo en la fecha de pago de cada planilla recibida. La planilla en mora "
            "1085471296 se registro el 02-oct-2026 y se anulo el estimado de abril. Ya no queda el valor sin registrar "
            "con el que se creo este soporte."
        ),
        "valor": None,
        "requerido": (
            "Planillas PILA 2026 con el detalle por cotizante (abril: no se encontro planilla ni debito). Confirmar con "
            "el contador el documento soporte del 07-oct-2026 (654.900), que no coincide con el aporte del empleador de "
            "la planilla de octubre 1085689466 (1.011.450)."
        ),
    },
    "SOP-16": {
        "ajuste": (
            "Conciliacion bancaria al 31-dic-2026. Mientras falte el extracto de noviembre, los pagos fechados en ese mes "
            "quedan sin movimiento bancario o asignados a movimientos de meses anteriores sin comprobante que lo "
            "confirme; el informe de cada periodo los lista como excepcion."
        ),
        "valor": None,
        "requerido": (
            "Extractos de noviembre y diciembre de 2026 de la cuenta 10800014844, la que se concilia en el ERP (los PDF "
            "de enero a marzo son de esa misma cuenta)."
        ),
    },
}


def _cambiar(apps, desde, hacia):
    SoporteContable = apps.get_model("contabilidad", "SoporteContable")
    for codigo, textos in hacia.items():
        SoporteContable.objects.filter(codigo=codigo, ajuste=desde[codigo]["ajuste"]).update(
            **textos
        )


def actualizar(apps, schema_editor):
    _cambiar(apps, SEMBRADO, VIGENTE)


def restaurar(apps, schema_editor):
    _cambiar(apps, VIGENTE, SEMBRADO)


class Migration(migrations.Migration):
    dependencies = [("contabilidad", "0012_ficha_activo_fijo")]

    operations = [migrations.RunPython(actualizar, restaurar)]
