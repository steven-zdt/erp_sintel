"""
Comando de auditoría: verifica estado de anexos en facturas.

Uso: python manage.py audit_facturas_anexos
"""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Audita anexos: facturas con/sin anexo y columnas antiguas (si existen)."

    def handle(self, *args, **options):
        from apps.facturas.models import Factura, FacturaAnexos

        total_facturas = 0
        total_con_anexo = 0
        total_con_columnas_antiguas = 0

        facturas_count = Factura.objects.count()
        anexos_count = FacturaAnexos.objects.count()

        # Detectar columnas antiguas si existieran
        old_cols = []
        field_candidates = [
            "xml_content",
            "xml_ubl",
            "xml_raw",
            "dian_response_xml",
            "application_response_xml",
            "app_response_xml",
            "attached_document_xml",
        ]

        for field_name in field_candidates:
            try:
                Factura._meta.get_field(field_name)
                old_cols.append(field_name)
            except Exception:
                pass

        # Contar facturas con columnas antiguas pobladas
        facturas_con_antiguas = 0
        if old_cols:
            from django.db.models import Q

            q = Q()
            for col in old_cols:
                q |= Q(**{f"{col}__isnull": False}) & ~Q(**{col: ""})
            facturas_con_antiguas = Factura.objects.filter(q).count()

        msg = (
            f""
            f"total_facturas={facturas_count} "
            f"con_anexo={anexos_count} "
            f"old_cols={','.join(old_cols) or '-'} "
            f"con_old_cols={facturas_con_antiguas}"
        )
        self.stdout.write(self.style.SUCCESS(msg))

        total_facturas += facturas_count
        total_con_anexo += anexos_count
        total_con_columnas_antiguas += facturas_con_antiguas

        # Resumen global
        self.stdout.write(
            self.style.SUCCESS(
                f"\n=== RESUMEN GLOBAL ===\n"
                f"Total facturas: {total_facturas}\n"
                f"Total con anexo: {total_con_anexo}\n"
                f"Total con columnas antiguas: {total_con_columnas_antiguas}\n"
                f"Pendientes de migración: {total_con_columnas_antiguas - total_con_anexo}"
            )
        )
