"""Backfill de la gobernanza: el total a pagar de las ordenes existentes es su total (no tenian
descuento ni retenciones) y cada tipo de documento queda con una plantilla por defecto (la vigente
mas reciente) para que el formulario la preseleccione."""

from django.db import migrations
from django.db.models import F


def rellenar(apps, schema_editor):
    Orden = apps.get_model("compras", "OrdenCompra")
    Plantilla = apps.get_model("compras", "PlantillaOrdenCompra")
    Orden.objects.filter(total_a_pagar=0).update(total_a_pagar=F("total"))
    for tipo in ("ORDEN_COMPRA", "REQUISICION"):
        if Plantilla.objects.filter(tipo_documento=tipo, por_defecto=True).exists():
            continue
        elegida = (
            Plantilla.objects.filter(tipo_documento=tipo, vigente=True)
            .order_by("-created_at")
            .first()
        )
        if elegida:
            Plantilla.objects.filter(pk=elegida.pk).update(por_defecto=True)


class Migration(migrations.Migration):
    dependencies = [("compras", "0003_gobernanza_plantillas")]

    operations = [migrations.RunPython(rellenar, migrations.RunPython.noop)]
