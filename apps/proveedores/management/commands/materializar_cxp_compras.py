"""
D-P6: crea la cuenta por pagar de las compras ya cargadas que aun no la tienen (las nuevas la reciben al cargarse).

Ensayo por defecto; `--ejecutar` escribe. Solo materializa lo que `materializar_al_cargar` considera cierto
(compra no anulada/rechazada/NC, posterior al corte de saldos, valor > 0, proveedor ya existente). Lo demas se
lista con su motivo para revision y no se toca.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.core.corte_saldos import es_anterior_o_igual_al_corte
from apps.proveedores.models import CuentasPagar, Proveedor
from apps.proveedores.services.business_service import CuentasPagarBusinessService


def _motivo(f) -> str:
    from apps.facturas.models import Factura

    if f.tipo == Factura.TipoFactura.NC:
        return "nota credito"
    if f.estado in (Factura.Estado.ANULADA, Factura.Estado.RECHAZADA):
        return f"estado {f.estado}"
    if not f.total or f.total <= Decimal("0"):
        return "valor cero"
    if not f.fecha_emision:
        return "sin fecha de emision"
    if es_anterior_o_igual_al_corte(f.fecha_emision):
        return "anterior al corte (D-P5)"
    if not f.proveedor_uuid or not Proveedor.objects.filter(uuid=f.proveedor_uuid).exists():
        return "sin proveedor registrado"
    return ""


class Command(BaseCommand):
    help = "Crea la CxP de las compras cargadas que aun no la tienen (ensayo por defecto)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--ejecutar", action="store_true", help="Escribe (por defecto solo ensaya)."
        )

    def handle(self, *args, **opciones):
        from apps.facturas.models import Factura

        con_cxp = set(
            CuentasPagar.objects.exclude(factura_uuid__isnull=True).values_list(
                "factura_uuid", flat=True
            )
        )
        pendientes = [
            f
            for f in Factura.objects.filter(naturaleza=Factura.Naturaleza.COMPRA).order_by(
                "fecha_emision", "id"
            )
            if f.uuid not in con_cxp
        ]
        creables, omitidas = [], []
        for f in pendientes:
            (omitidas if _motivo(f) else creables).append(f)

        resumen_omitidas = {}
        for f in omitidas:
            resumen_omitidas.setdefault(_motivo(f), []).append(f)
        self.stdout.write(f"Compras sin CxP: {len(pendientes)}  creables: {len(creables)}")
        for motivo, filas in sorted(resumen_omitidas.items()):
            self.stdout.write(f"  omitidas por {motivo}: {len(filas)}")
        for f in creables:
            self.stdout.write(f"  CREAR {f.numero} {f.emisor_razon_social} {f.total}")

        if not opciones["ejecutar"]:
            self.stdout.write("Ensayo: no se escribio nada (use --ejecutar).")
            return
        creadas = 0
        with transaction.atomic():
            for f in creables:
                if CuentasPagarBusinessService.materializar_al_cargar(f) is not None:
                    creadas += 1
        self.stdout.write(self.style.SUCCESS(f"CxP creadas: {creadas}"))
