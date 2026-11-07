"""
Management command to backfill accounting journal entries from source apps.

Orchestrates the extractors (Gastos, Facturas, Nomina, Inventario). Safe to re-run: idempotent by design (skips already-journalized
documents).

Usage:
    python manage.py backfill_contabilidad
    python manage.py backfill_contabilidad --extractores=gastos,facturas
    python manage.py backfill_contabilidad --dry-run
"""

import traceback

from django.core.management.base import BaseCommand

from apps.contabilidad.integracion.extractores import extractores_disponibles


class Command(BaseCommand):
    help = "Backfill contabilidad: genera asientos desde las apps origen instaladas"

    def add_arguments(self, parser):
        parser.add_argument(
            "--extractores",
            type=str,
            default=None,
            help="Comma-separated extractor names (gastos, facturas, nomina, inventario). "
            "Defaults to all available.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Preview counts without persisting entries.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        disponibles = extractores_disponibles()

        if options["extractores"]:
            nombres = [n.strip() for n in options["extractores"].split(",")]
            extractores_seleccionados = {k: v for k, v in disponibles.items() if k in nombres}
            if not extractores_seleccionados:
                self.stderr.write(f"Extractores invalidos. Disponibles: {', '.join(disponibles)}")
                return
        else:
            extractores_seleccionados = disponibles

        if dry_run:
            self.stdout.write(self.style.WARNING("DRY RUN: no se persistiran asientos."))

        totales = {"contabilizados": 0, "omitidos": 0, "errores": 0}

        for nombre, ClaseExtractor in extractores_seleccionados.items():
            self.stdout.write(f"  [{nombre}] extrayendo pendientes...")
            try:
                extractor = ClaseExtractor()
                pendientes = extractor.extraer_pendientes_contabilizables()
                self.stdout.write(f"  [{nombre}] {len(pendientes)} pendientes encontrados")

                if dry_run:
                    # Simulacion real: periodo, reglas y cuadre, dentro de una transaccion revertida.
                    sim = extractor.simular_pendientes()
                    totales["contabilizados"] += sim["contabilizables"]
                    totales["errores"] += len(sim["errores"])
                    self.stdout.write(
                        f"  [{nombre}] simulados={sim['contabilizables']} "
                        f"errores={len(sim['errores'])}"
                    )
                    for err in sim["errores"]:
                        self.stderr.write(f"    ERROR {err['ref']}: {err['error']}")
                    continue

                resultado = extractor.contabilizar_pendientes()
                totales["contabilizados"] += resultado["contabilizados"]
                totales["omitidos"] += resultado["omitidos"]
                totales["errores"] += len(resultado["errores"])

                self.stdout.write(
                    self.style.SUCCESS(
                        f"  [{nombre}] contabilizados={resultado['contabilizados']} "
                        f"omitidos={resultado['omitidos']} "
                        f"errores={len(resultado['errores'])}"
                    )
                )

                for err in resultado["errores"]:
                    self.stderr.write(f"    ERROR {err['ref']}: {err['error']}")

            except Exception as exc:
                self.stderr.write(self.style.ERROR(f"  [{nombre}] FALLO: {exc}"))
                self.stderr.write(traceback.format_exc())

        label = "DRY RUN — pendientes" if dry_run else "contabilizados"
        self.stdout.write(
            self.style.SUCCESS(
                f"\nResumen: {label}={totales['contabilizados']} "
                f"omitidos={totales['omitidos']} "
                f"errores={totales['errores']}"
            )
        )
