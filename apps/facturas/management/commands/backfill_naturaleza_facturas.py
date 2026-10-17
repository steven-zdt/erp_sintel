"""
Comando de backfill para calcular naturaleza (VENTA/COMPRA) en facturas existentes.

Uso: python manage.py backfill_naturaleza_facturas
"""

from django.core.management.base import BaseCommand

from apps.empresa.models import Empresa
from apps.facturas.models import Factura
from apps.facturas.services import _determinar_naturaleza


class Command(BaseCommand):
    help = "Backfill de naturaleza (VENTA/COMPRA) en facturas con naturaleza NULL"

    def handle(self, *args, **opts):

        total_updated = 0

        try:
            # Empresa singleton (SSoT)
            empresa = Empresa.objects.first()
            empresa_nit = getattr(empresa, "nit", None) if empresa else None

            if not empresa_nit:
                self.stdout.write(
                    self.style.WARNING(
                        "No hay empresa con NIT configurado."
                    )
                )
                return

            # Buscar facturas con naturaleza NULL
            facturas_sin_naturaleza = Factura.objects.filter(naturaleza__isnull=True).only(
                "id", "emisor_nit"
            )
            count = facturas_sin_naturaleza.count()

            if count == 0:
                self.stdout.write(
                    self.style.SUCCESS(
                        "No hay facturas sin naturaleza."
                    )
                )
                return

            updated = 0
            for factura in facturas_sin_naturaleza:
                factura.naturaleza = _determinar_naturaleza(factura.emisor_nit, empresa_nit)
                factura.save(update_fields=["naturaleza"])
                updated += 1

            total_updated += updated
            self.stdout.write(
                self.style.SUCCESS(f"Naturaleza backfilled: {updated} facturas")
            )

        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Error: {str(e)}"))

        self.stdout.write(
            self.style.SUCCESS(f"\n[OK] Total de facturas actualizadas: {total_updated}")
        )
