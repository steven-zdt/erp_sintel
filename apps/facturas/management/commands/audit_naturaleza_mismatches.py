"""
Comando de auditoría: Lista facturas cuya naturaleza no coincide con la comparación (emisor vs Empresa.nit).

Uso:
    python manage.py audit_naturaleza_mismatches [--limit 50]
"""

from django.core.management.base import BaseCommand

from apps.empresa.models import Empresa
from apps.facturas.models import Factura
from apps.facturas.services import _norm_nit


class Command(BaseCommand):
    help = "Lista facturas cuya naturaleza no coincide con la comparación (emisor vs Empresa.nit)"

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=50,
            help="Límite de facturas a mostrar (default: 50)",
        )

    def handle(self, *args, **options):
        limit = options.get("limit", 50)

        total_mismatches = 0

        emp = Empresa.objects.first()
        if not emp:
            self.stdout.write(self.style.WARNING("Sin Empresa configurada"))
            return

        empresa_nit = getattr(emp, "nit", None)
        if not empresa_nit:
            self.stdout.write(self.style.WARNING("Empresa sin NIT"))
            return

        en = _norm_nit(empresa_nit)
        wrong = []

        for f in Factura.objects.only(
            "id", "numero", "emisor_nit", "naturaleza"
        ).iterator():
            emisor_norm = _norm_nit(f.emisor_nit)
            match = bool(emisor_norm and en and emisor_norm == en)
            expected = "VENTA" if match else "COMPRA"

            if f.naturaleza != expected:
                wrong.append(
                    {
                        "id": f.id,
                        "numero": f.numero,
                        "naturaleza_actual": f.naturaleza,
                        "naturaleza_esperada": expected,
                        "emisor_nit": f.emisor_nit,
                        "empresa_nit": empresa_nit,
                        "match": match,
                    }
                )

        if wrong:
            self.stdout.write(self.style.ERROR(f"Mismatches: {len(wrong)}"))
            for item in wrong[:limit]:
                self.stdout.write(
                    f"  ID={item['id']} Numero={item['numero']} "
                    f"Actual={item['naturaleza_actual']} Esperada={item['naturaleza_esperada']} "
                    f"Emisor={item['emisor_nit']} Empresa={item['empresa_nit']}"
                )
            if len(wrong) > limit:
                self.stdout.write(f"  ... y {len(wrong) - limit} más")
            total_mismatches += len(wrong)
        else:
            self.stdout.write(self.style.SUCCESS("OK (0 mismatches)"))

        if total_mismatches > 0:
            self.stdout.write(
                self.style.ERROR(f"\nTotal de mismatches encontrados: {total_mismatches}")
            )
        else:
            self.stdout.write(
                self.style.SUCCESS("\n[OK] Todas las facturas están correctas (0 mismatches)")
            )
