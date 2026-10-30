"""
PLAN_SSOT_PAGOS_FACTURACION.md, Fase 1: backfill de Factura.valor_pagado desde las fuentes
reales de hoy (CuentasPagar para COMPRA, Cartera para VENTA) -- antes de que facturas gane
su propio motor de abonos (Fase 2), el dato ya debe quedar disponible y correcto.

Solo toca facturas en PAGO_PARCIAL o PAGADA (NO_PAGADA ya tiene valor_pagado=0 por default).
Si una factura quedo PAGADA/PAGO_PARCIAL sin una CuentasPagar/Cartera materializada con su
factura_uuid (p. ej. estado_pago sincronizado a mano o un flujo antiguo): PAGADA se backfillea
con el total completo (saldo 0, coherente con el estado); PAGO_PARCIAL sin fuente queda en 0
(no hay de donde sacar el monto exacto) -- `scripts/verificar_backfill_valor_pagado.py` lista
esos casos para revision manual despues de aplicar esta migracion.
"""

from django.db import migrations


def backfill(apps, schema_editor):
    Factura = apps.get_model("facturas", "Factura")
    CuentasPagar = apps.get_model("proveedores", "CuentasPagar")
    Cartera = apps.get_model("clientes", "Cartera")

    # factura_uuid -> valor_pagado mas reciente (por updated_at) de cada fuente.
    cxp_por_factura = dict(
        CuentasPagar.objects.filter(factura_uuid__isnull=False)
        .order_by("updated_at")
        .values_list("factura_uuid", "valor_pagado")
    )
    cartera_por_factura = dict(
        Cartera.objects.filter(factura_uuid__isnull=False)
        .order_by("updated_at")
        .values_list("factura_uuid", "valor_pagado")
    )

    for factura in Factura.objects.filter(estado_pago__in=["PAGO_PARCIAL", "PAGADA"]).iterator():
        fuente = cxp_por_factura if factura.naturaleza == "COMPRA" else cartera_por_factura
        valor_pagado = fuente.get(factura.uuid)
        if valor_pagado is None:
            if factura.estado_pago != "PAGADA":
                continue  # PAGO_PARCIAL huerfana: sin fuente, queda en 0 (ver docstring).
            valor_pagado = factura.total
        valor_pagado = min(valor_pagado, factura.total)
        if valor_pagado != factura.valor_pagado:
            factura.valor_pagado = valor_pagado
            factura.save(update_fields=["valor_pagado"])


class Migration(migrations.Migration):
    dependencies = [
        ("facturas", "0014_valor_pagado"),
        ("proveedores", "0007_seed_plantillas_proveedor"),
        ("clientes", "0009_plazo_pago_por_defecto"),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
