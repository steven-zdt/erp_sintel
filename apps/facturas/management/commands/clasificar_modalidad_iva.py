"""Clasifica la modalidad del IVA (NORMAL / AIU / REVISAR) de las facturas ya cargadas.

    python manage.py clasificar_modalidad_iva --dry-run   # solo muestra lo que cambiaria
    python manage.py clasificar_modalidad_iva

Idempotente. Nunca toca una modalidad confirmada a mano (origen MANUAL). Ningun monto cambia.
"""

from collections import Counter

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.facturas.models import Factura
from apps.facturas.services.modalidad_iva_service import ModalidadIvaService


class Command(BaseCommand):
    help = "Clasifica la modalidad del IVA (NORMAL/AIU/REVISAR) con la evidencia del XML."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="No guarda nada.")

    def handle(self, *args, **opciones):
        guardar = not opciones["dry_run"]
        conteo, cambios = Counter(), []
        with transaction.atomic():
            for factura in Factura.objects.select_related("anexos").order_by("id").iterator():
                antes = factura.modalidad_iva
                r = ModalidadIvaService.clasificar(factura, guardar=guardar)
                conteo[r["modalidad"]] += 1
                if r["omitida"]:
                    conteo["confirmada_a_mano"] += 1
                elif r["modalidad"] != antes or (r["cambio"] and r["modalidad"] != "NORMAL"):
                    cambios.append(
                        (factura.numero, factura.naturaleza, antes, r["modalidad"], r["motivo"])
                    )
        for numero, naturaleza, antes, ahora, motivo in cambios:
            self.stdout.write(f"{numero} ({naturaleza}): {antes} -> {ahora}. {motivo}")
        self.stdout.write(
            ("[dry-run] " if not guardar else "")
            + ", ".join(f"{k}={v}" for k, v in sorted(conteo.items()))
            + f"; cambios={len(cambios)}"
        )
