"""
PLAN_SSOT_PAGOS_FACTURACION.md, Fase 1 -- corrige la premisa equivocada de la migracion 0015.

Hallazgo real (verificado en el Docker, 2026-10-30): `Factura.estado_pago` NUNCA se sincroniza
desde CuentasPagar/Cartera cuando se registra un abono -- solo se puede cambiar a mano via PATCH
directo a la factura (`GobernanzaFactura.validar_pago`). La 0015 filtraba por
`estado_pago__in=["PAGO_PARCIAL", "PAGADA"]` confiando en ese campo como si reflejara la
realidad; en el Docker real, 178 de 179 facturas de COMPRA y 27 de 42 de VENTA tienen pagos
reales en CuentasPagar/Cartera (factura_uuid + valor_pagado > 0) pero las 222 facturas
mostraban NO_PAGADA -- la 0015 no corrigio ninguna porque su filtro nunca las encontro.

Esta migracion ignora `Factura.estado_pago` por completo: recorre CADA CuentasPagar/Cartera
con `factura_uuid`, y para la Factura correspondiente fija `valor_pagado` (acotado al total) y
recalcula `estado_pago` a partir de esa cifra (0 = NO_PAGADA, 0 < x < total = PAGO_PARCIAL,
x >= total = PAGADA) -- la unica fuente real es CuentasPagar/Cartera, nunca el campo previo.
"""

from django.db import migrations


def backfill_desde_fuente_real(apps, schema_editor):
    Factura = apps.get_model("facturas", "Factura")
    CuentasPagar = apps.get_model("proveedores", "CuentasPagar")
    Cartera = apps.get_model("clientes", "Cartera")

    for modelo, naturaleza in ((CuentasPagar, "COMPRA"), (Cartera, "VENTA")):
        pagos_por_factura = dict(
            modelo.objects.filter(factura_uuid__isnull=False)
            .order_by("updated_at")
            .values_list("factura_uuid", "valor_pagado")
        )
        if not pagos_por_factura:
            continue
        facturas = Factura.objects.filter(naturaleza=naturaleza, uuid__in=pagos_por_factura.keys())
        for factura in facturas.iterator():
            valor_pagado = min(pagos_por_factura[factura.uuid], factura.total)
            if valor_pagado <= 0:
                nuevo_estado = "NO_PAGADA"
            elif valor_pagado >= factura.total:
                nuevo_estado = "PAGADA"
            else:
                nuevo_estado = "PAGO_PARCIAL"
            if factura.valor_pagado != valor_pagado or factura.estado_pago != nuevo_estado:
                factura.valor_pagado = valor_pagado
                factura.estado_pago = nuevo_estado
                factura.save(update_fields=["valor_pagado", "estado_pago"])


class Migration(migrations.Migration):
    dependencies = [
        ("facturas", "0015_backfill_valor_pagado"),
        ("proveedores", "0007_seed_plantillas_proveedor"),
        ("clientes", "0009_plazo_pago_por_defecto"),
    ]

    operations = [
        migrations.RunPython(backfill_desde_fuente_real, migrations.RunPython.noop),
    ]
