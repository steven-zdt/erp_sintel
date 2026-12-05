"""
Management command (PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_VIABILIDAD_
APROBACION, Seccion 61 "Backfill propuesto para facturas"): crea el
vinculo explicito `ProyectoFacturaVenta` para Proyectos que ya tenian un
`factura_costo` asignado ANTES de que existiera esta Fase 1, cuando esa
Factura es realmente una Factura de Venta ACEPTADA (unico criterio
valido, Decision 03). Nunca toca `factura_costo` (se conserva intacto,
Seccion 9: "NO repurposear factura_costo"). Nunca "corrige" en silencio
un caso no migrable -- se reporta explicitamente (Seccion 61.5).

Uso:
    python manage.py backfill_proyecto_facturas_venta
    python manage.py backfill_proyecto_facturas_venta --dry-run
"""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = (
        "Backfill: crea ProyectoFacturaVenta desde Proyecto.factura_costo "
        "para Proyectos existentes, cuando esa Factura es VENTA+ACEPTADA."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Solo reporta que se migraria, sin escribir cambios.",
        )

    def handle(self, *args, **options):
        from apps.facturas.models import Factura
        from apps.proyectos.models import Proyecto, ProyectoFacturaVenta

        dry_run = options["dry_run"]
        if dry_run:
            self.stdout.write(self.style.WARNING("DRY RUN: no se escribira ningun cambio."))

        candidatos = (
            Proyecto.objects.filter(factura_costo_id__isnull=False)
            .only("id", "uuid", "nombre", "factura_costo_id")
            .order_by("id")
        )

        omitidos = []
        migrados = 0
        for proyecto in candidatos.iterator(chunk_size=200):
            factura = (
                Factura.objects.filter(pk=proyecto.factura_costo_id)
                .only("id", "uuid", "numero", "naturaleza", "estado")
                .first()
            )
            if not factura:
                omitidos.append((proyecto.nombre, "factura_costo no existe"))
                continue
            if factura.naturaleza != Factura.Naturaleza.VENTA:
                omitidos.append(
                    (
                        proyecto.nombre,
                        f"factura_costo no es de VENTA (naturaleza={factura.naturaleza})",
                    )
                )
                continue
            if factura.estado != Factura.Estado.ACEPTADA:
                omitidos.append(
                    (proyecto.nombre, f"factura_costo no esta ACEPTADA (estado={factura.estado})")
                )
                continue

            if ProyectoFacturaVenta.objects.filter(
                proyecto_id=proyecto.id, factura_uuid=factura.uuid
            ).exists():
                omitidos.append((proyecto.nombre, "ya tenia el vinculo (idempotente)"))
                continue

            if dry_run:
                self.stdout.write(
                    f"  [DRY RUN] migraria: {proyecto.nombre} -> Factura {factura.numero}"
                )
                migrados += 1
                continue

            ProyectoFacturaVenta.objects.create(
                proyecto_id=proyecto.id,
                factura_uuid=factura.uuid,
                factura_numero=factura.numero,
                vinculado_por=None,
            )
            self.stdout.write(f"  Migrado: {proyecto.nombre} -> Factura {factura.numero}")
            migrados += 1

        for nombre, motivo in omitidos:
            self.stdout.write(self.style.WARNING(f"  Omitido: {nombre} -- {motivo}"))

        self.stdout.write(
            self.style.SUCCESS(
                f"Backfill completo: migrados={migrados}, omitidos={len(omitidos)}"
                + (" (dry-run, sin escribir)" if dry_run else "")
            )
        )
