from decimal import Decimal

from django.db import migrations

TOLERANCIA = Decimal("50")  # igual a NotaCredito.TOLERANCIA_ANULACION


def anular(apps, schema_editor):
    """Facturas ACEPTADA cuya nota credito cubre todo su valor pasan a ANULADA (regla vigente al cargar la nota)."""
    Factura = apps.get_model("facturas", "Factura")
    NotaCredito = apps.get_model("facturas", "NotaCredito")
    for nota in NotaCredito.objects.select_related("factura"):
        factura = nota.factura
        if factura.estado == "ACEPTADA" and factura.total and nota.total >= factura.total - TOLERANCIA:
            Factura.objects.filter(pk=factura.pk).update(estado="ANULADA")


class Migration(migrations.Migration):
    dependencies = [("facturas", "0006_propuestas_correccion_dian")]

    operations = [migrations.RunPython(anular, migrations.RunPython.noop)]
