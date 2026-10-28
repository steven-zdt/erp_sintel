from django.db import migrations


def anular(apps, schema_editor):
    """Ventas FACTURADA_DIAN cuya factura quedo ANULADA por una nota credito pasan a ANULADA."""
    Venta = apps.get_model("ventas", "Venta")
    Venta.objects.filter(estado="FACTURADA_DIAN", factura_asociada__estado="ANULADA").update(
        estado="ANULADA"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("ventas", "0001_initial"),
        ("facturas", "0007_anular_facturas_con_nota_credito_total"),
    ]

    operations = [migrations.RunPython(anular, migrations.RunPython.noop)]
