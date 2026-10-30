"""
PLAN_SSOT_PAGOS_FACTURACION.md, Fase 1: verifica el resultado del backfill de
Factura.valor_pagado (migracion 0015) contra las fuentes reales (CuentasPagar/Cartera).

Solo lectura -- informa, no corrige nada. Lista:
  - facturas PAGO_PARCIAL que quedaron en valor_pagado=0 (huerfanas: sin CuentasPagar/Cartera
    materializada con su factura_uuid al momento del backfill; revisar a mano).
  - facturas donde Factura.valor_pagado no coincide con la fuente actual (CuentasPagar/Cartera
    pudo cambiar DESPUES del backfill, p. ej. un abono registrado entre la migracion y esta
    verificacion).

Uso: python manage.py verificar_backfill_valor_pagado
"""

from django.core.management.base import BaseCommand

from apps.clientes.models import Cartera
from apps.facturas.models import Factura
from apps.proveedores.models import CuentasPagar


class Command(BaseCommand):
    help = "Verifica Factura.valor_pagado contra CuentasPagar/Cartera tras el backfill (Fase 1)"

    def handle(self, *args, **options):
        cxp_por_factura = dict(
            CuentasPagar.objects.filter(factura_uuid__isnull=False).values_list(
                "factura_uuid", "valor_pagado"
            )
        )
        cartera_por_factura = dict(
            Cartera.objects.filter(factura_uuid__isnull=False).values_list(
                "factura_uuid", "valor_pagado"
            )
        )

        huerfanas = []
        desincronizadas = []
        for factura in Factura.objects.filter(
            estado_pago__in=["PAGO_PARCIAL", "PAGADA"]
        ).iterator():
            fuente = cxp_por_factura if factura.naturaleza == "COMPRA" else cartera_por_factura
            valor_fuente = fuente.get(factura.uuid)
            if valor_fuente is None:
                if factura.estado_pago == "PAGO_PARCIAL" and factura.valor_pagado == 0:
                    huerfanas.append(factura)
                continue
            if valor_fuente != factura.valor_pagado:
                desincronizadas.append((factura, valor_fuente))

        if huerfanas:
            self.stdout.write(
                self.style.WARNING(
                    f"\n{len(huerfanas)} factura(s) PAGO_PARCIAL sin fuente (valor_pagado=0, revisar a mano):"
                )
            )
            for f in huerfanas:
                self.stdout.write(f"  - {f.naturaleza} {f.numero} (uuid={f.uuid}) total={f.total}")
        else:
            self.stdout.write(self.style.SUCCESS("Sin facturas PAGO_PARCIAL huerfanas."))

        if desincronizadas:
            self.stdout.write(
                self.style.WARNING(
                    f"\n{len(desincronizadas)} factura(s) con valor_pagado desincronizado de su fuente:"
                )
            )
            for f, valor_fuente in desincronizadas:
                self.stdout.write(
                    f"  - {f.naturaleza} {f.numero} (uuid={f.uuid}) "
                    f"Factura.valor_pagado={f.valor_pagado} fuente={valor_fuente}"
                )
        else:
            self.stdout.write(
                self.style.SUCCESS("Sin desincronizaciones contra CuentasPagar/Cartera.")
            )
