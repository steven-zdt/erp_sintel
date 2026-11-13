"""
Relee del buzon (solo lectura: no marca, mueve ni borra correos) los correos de los soportes de pago ya
registrados para guardar el cuerpo del correo y el detalle por factura (que antes se descartaba cuando el
correo traia PDF). Solo completa `cuerpo_correo`, `detalle_facturas` y `facturas_referidas`.

Uso: manage.py completar_detalle_soportes [--buzon <uuid>] [--todos] [--dry-run]
Sin --buzon recorre cada buzon que tenga soportes. --todos tambien relee los que ya tienen cuerpo.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.bancos.models import SoportePagoCorreo
from apps.bancos.services.soportes_correo_service import SoportesPagoCorreoService


class Command(BaseCommand):
    help = "Completa el cuerpo del correo y el detalle por factura de los soportes de pago ya registrados."

    def add_arguments(self, parser):
        parser.add_argument(
            "--buzon", help="uuid del MailInboxConfig (por defecto, todos los que tengan soportes)"
        )
        parser.add_argument(
            "--todos", action="store_true", help="Relee tambien los que ya tienen cuerpo"
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="Lee el buzon pero no guarda nada"
        )

    def handle(self, *args, **op):
        if op["buzon"]:
            buzones = [op["buzon"]]
        else:
            # sin order_by() el ordenamiento por defecto del modelo rompe el distinct (repetia buzones)
            buzones = sorted(
                set(
                    SoportePagoCorreo.objects.exclude(buzon_uuid__isnull=True)
                    .order_by()
                    .values_list("buzon_uuid", flat=True)
                ),
                key=str,
            )
        sin_buzon = SoportePagoCorreo.objects.filter(buzon_uuid__isnull=True).count()
        if sin_buzon:
            self.stdout.write(f"{sin_buzon} soportes sin buzon registrado: no se pueden releer.")
        for buzon in buzones:
            with transaction.atomic():
                r = SoportesPagoCorreoService.completar_detalle_desde_buzon(
                    buzon, solo_faltantes=not op["todos"]
                )
                if op["dry_run"]:
                    transaction.set_rollback(True)
            self.stdout.write(f"{r.pop('buzon')}: {r}")
        if op["dry_run"]:
            self.stdout.write(self.style.WARNING("--dry-run: no se guardo nada."))
