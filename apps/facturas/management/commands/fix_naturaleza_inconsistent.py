"""
Comando de corrección: Corrige naturaleza para todas las facturas recalculando contra Empresa.nit.

# WARNING: ADVERTENCIA: Este comando modifica datos en producción. Ejecutar con precaución.

Uso:
    python manage.py fix_naturaleza_inconsistent [--dry-run]
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.empresa.models import Empresa
from apps.facturas.models import Factura
from apps.facturas.services import _determinar_naturaleza


class Command(BaseCommand):
    help = "Corrige naturaleza para todas las facturas recalculando contra Empresa.nit"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Solo mostrar qué se corregiría sin hacer cambios",
        )

    def handle(self, *args, **options):
        dry_run = options.get("dry_run", False)

        if dry_run:
            self.stdout.write(
                self.style.WARNING("# WARNING:  MODO DRY-RUN: No se realizarán cambios")
            )

        total_fixed = 0

        emp = Empresa.objects.first()
        if not emp:
            self.stdout.write(self.style.WARNING("Sin Empresa configurada"))
            return

        empresa_nit = getattr(emp, "nit", None)
        if not empresa_nit:
            self.stdout.write(self.style.WARNING("Empresa sin NIT"))
            return

        fixed = 0

        with transaction.atomic():
            for f in (
                Factura.objects.all().only("id", "emisor_nit", "naturaleza").iterator()
            ):
                expected = _determinar_naturaleza(f.emisor_nit, empresa_nit)

                if f.naturaleza != expected:
                    if not dry_run:
                        f.naturaleza = expected
                        f.save(update_fields=["naturaleza"])
                    fixed += 1
                    self.stdout.write(
                        f"  Factura ID={f.id} "
                        f"Actual={f.naturaleza} → Esperada={expected}"
                    )

        if fixed > 0:
            if dry_run:
                self.stdout.write(
                    self.style.WARNING(f"Se corregirían {fixed} facturas")
                )
            else:
                self.stdout.write(
                    self.style.SUCCESS(f"Corregidas {fixed} facturas")
                )
            total_fixed += fixed
        else:
            self.stdout.write(
                self.style.SUCCESS("OK (0 correcciones necesarias)")
            )

        if total_fixed > 0:
            if dry_run:
                self.stdout.write(
                    self.style.WARNING(f"\n# WARNING:  Total de facturas a corregir: {total_fixed}")
                )
                self.stdout.write(self.style.WARNING("Ejecuta sin --dry-run para aplicar cambios"))
            else:
                self.stdout.write(
                    self.style.SUCCESS(f"\n[OK] Total de facturas corregidas: {total_fixed}")
                )
        else:
            self.stdout.write(
                self.style.SUCCESS("\n[OK] Todas las facturas están correctas (0 correcciones)")
            )
