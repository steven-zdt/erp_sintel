"""
Crea periodos contables mensuales para un año dado.

Idempotente: usa get_or_create por (empresa, periodo). Seguro de re-ejecutar.

Uso:
    python manage.py seed_periodos_contables
    python manage.py seed_periodos_contables --year=2026
    python manage.py seed_periodos_contables --year=2025
    python manage.py seed_periodos_contables --year=2024,2025,2026
    python manage.py seed_periodos_contables --dry-run
"""

import calendar
from datetime import date

from django.core.management.base import BaseCommand

MESES = [
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
]


class Command(BaseCommand):
    help = "Crear periodos contables mensuales (ABIERTO)"

    def add_arguments(self, parser):
        parser.add_argument(
            "--year",
            type=str,
            default=str(date.today().year),
            help="Año(s) separados por coma (default: año actual). Ej: --year=2025,2026",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Mostrar que se crearia sin persistir",
        )

    def handle(self, *args, **options):
        from django.db import connection

        dry_run = options.get("dry_run", False)

        # Parsear año(s)
        years = [int(y.strip()) for y in options["year"].split(",")]

        total = len(years) * 12
        self.stdout.write(
            self.style.SUCCESS(
                f"Periodos Contables — "
                f"{len(years)} año(s): {', '.join(str(y) for y in years)} | "
                f"{total} periodos a verificar"
            )
        )

        from django.apps import apps as django_apps

        try:
            Empresa = django_apps.get_model("empresa", "Empresa")
            empresa = Empresa.objects.first()
            if not empresa:
                self.stdout.write(self.style.ERROR("    Sin Empresa configurada — omitir"))
                return
        except Exception as exc:
            self.stdout.write(self.style.WARNING(f"    [WARN] {exc}"))
            return

        try:
            with connection.cursor() as cur:
                cur.execute(
                    "SELECT EXISTS(SELECT 1 FROM information_schema.tables "
                    "WHERE table_name='contabilidad_periodocontable')"
                )
                if not cur.fetchone()[0]:
                    self.stdout.write(
                        self.style.WARNING("    Tabla no existe — ejecutar migrate primero")
                    )
                    return
        except Exception as exc:
            self.stdout.write(self.style.WARNING(f"    No se pudo verificar tabla: {exc}"))
            return

        from apps.contabilidad.models import PeriodoContable

        creados = existentes = errores = 0

        for year in years:
            for mes in range(1, 13):
                periodo_str = f"{year}-{mes:02d}"
                ultimo_dia = calendar.monthrange(year, mes)[1]
                f_inicio = date(year, mes, 1)
                f_fin = date(year, mes, ultimo_dia)
                nombre = f"{MESES[mes - 1]} {year}"

                try:
                    if dry_run:
                        existe = PeriodoContable.objects.filter(periodo=periodo_str).exists()
                        if existe:
                            existentes += 1
                            self.stdout.write(f"    [DRY-EXIST] {periodo_str}  {nombre}")
                        else:
                            creados += 1
                            self.stdout.write(
                                f"    [DRY-CREAR] {periodo_str}  {nombre}  ({f_inicio} → {f_fin})"
                            )
                    else:
                        _, created = PeriodoContable.objects.get_or_create(
                            periodo=periodo_str,
                            defaults={
                                "fecha_inicio": f_inicio,
                                "fecha_fin": f_fin,
                                "estado": "ABIERTO",
                            },
                        )
                        if created:
                            creados += 1
                            self.stdout.write(
                                f"    [CREADO]  {periodo_str}  {nombre}  ({f_inicio} → {f_fin})"
                            )
                        else:
                            existentes += 1
                except Exception as exc:
                    errores += 1
                    self.stdout.write(self.style.ERROR(f"    [ERROR] {periodo_str}: {exc}"))

        fn = self.style.WARNING if dry_run else self.style.SUCCESS
        msg = (
            f"    [DRY-RUN] Crearia {creados} | Ya existen {existentes} | Errores {errores}"
            if dry_run
            else f"    [OK] Creados: {creados} | Ya existian: {existentes} | Errores: {errores}"
        )
        self.stdout.write(fn(msg))

        self.stdout.write(self.style.SUCCESS("\n[DONE] Periodos contables completado."))
