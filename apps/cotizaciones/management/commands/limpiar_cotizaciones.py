"""
Comando de gestion para limpiar todos los datos de la app cotizaciones.

# WARNING: ADVERTENCIA: Este comando elimina TODOS los datos de las tablas de cotizaciones.
Incluye:
- CotizacionItem (items de cotizaciones)
- Cotizacion (cotizaciones)
- Producto (catalogo de productos)
- Servicio (catalogo de servicios)
- ConfiguracionCotizacion (perfiles de configuracion)

Uso:
    python manage.py limpiar_cotizaciones --dry-run
    python manage.py limpiar_cotizaciones --confirm
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion
from apps.cotizaciones.models import Cotizacion, CotizacionItem, Producto, Servicio


class Command(BaseCommand):
    help = "Elimina todos los datos de las tablas de cotizaciones (# WARNING: DESTRUCTIVO)"

    def add_arguments(self, parser):
        parser.add_argument(
            "--confirm", action="store_true", help="Confirmar eliminacion (requerido para ejecutar)"
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="Simular sin eliminar (muestra conteos)"
        )

    def handle(self, *args, **options):
        confirm = options.get("confirm", False)
        dry_run = options.get("dry_run", False)

        if not confirm and not dry_run:
            raise CommandError(
                "# WARNING: ADVERTENCIA: Este comando eliminara TODOS los datos de cotizaciones.\n"
                "Use --confirm para confirmar o --dry-run para ver que se eliminaria."
            )

        # Obtener conteos antes de eliminar
        conteos = {
            "cotizacion_items": CotizacionItem.objects.count(),
            "cotizaciones": Cotizacion.objects.count(),
            "productos": Producto.objects.count(),
            "servicios": Servicio.objects.count(),
            "configuraciones": ConfiguracionCotizacion.objects.count(),
        }

        self.stdout.write(self.style.WARNING("\n" + "=" * 60))
        self.stdout.write(
            self.style.WARNING("# WARNING:  LIMPIEZA DE BASE DE DATOS - APP COTIZACIONES")
        )
        self.stdout.write(self.style.WARNING("=" * 60 + "\n"))

        self.stdout.write("Conteos actuales:")
        for modelo, count in conteos.items():
            self.stdout.write(f"  - {modelo}: {count} registros")

        total = sum(conteos.values())
        self.stdout.write(f"\n  TOTAL: {total} registros a eliminar\n")

        if dry_run:
            self.stdout.write(self.style.SUCCESS("[OK] Modo DRY-RUN: No se elimino nada."))
            return

        if not confirm:
            raise CommandError("Use --confirm para confirmar la eliminacion.")

        # Confirmacion final
        self.stdout.write(self.style.ERROR("# WARNING:  ADVERTENCIA FINAL:"))
        self.stdout.write(self.style.ERROR("   Se eliminaran TODOS los datos de:"))
        self.stdout.write(self.style.ERROR("   - CotizacionItem"))
        self.stdout.write(self.style.ERROR("   - Cotizacion"))
        self.stdout.write(self.style.ERROR("   - Producto"))
        self.stdout.write(self.style.ERROR("   - Servicio"))
        self.stdout.write(self.style.ERROR("   - ConfiguracionCotizacion"))
        self.stdout.write(self.style.ERROR("\n   Esta accion NO se puede deshacer.\n"))

        # Proceder con la eliminacion en orden (respetando foreign keys)
        try:
            with transaction.atomic():
                self.stdout.write("Eliminando datos...")

                # 1. Eliminar items de cotizaciones primero (dependen de Cotizacion)
                deleted_items = CotizacionItem.objects.all().delete()
                self.stdout.write(
                    self.style.SUCCESS(f"[OK] Eliminados {deleted_items[0]} CotizacionItem")
                )

                # 2. Eliminar cotizaciones
                deleted_cotizaciones = Cotizacion.objects.all().delete()
                self.stdout.write(
                    self.style.SUCCESS(f"[OK] Eliminadas {deleted_cotizaciones[0]} Cotizacion")
                )

                # 3. Eliminar productos del catalogo
                deleted_productos = Producto.objects.all().delete()
                self.stdout.write(
                    self.style.SUCCESS(f"[OK] Eliminados {deleted_productos[0]} Producto")
                )

                # 4. Eliminar servicios del catalogo
                deleted_servicios = Servicio.objects.all().delete()
                self.stdout.write(
                    self.style.SUCCESS(f"[OK] Eliminados {deleted_servicios[0]} Servicio")
                )

                # 5. Eliminar configuraciones
                deleted_configs = ConfiguracionCotizacion.objects.all().delete()
                self.stdout.write(
                    self.style.SUCCESS(
                        f"[OK] Eliminadas {deleted_configs[0]} ConfiguracionCotizacion"
                    )
                )

                self.stdout.write(self.style.SUCCESS("\n" + "=" * 60))
                self.stdout.write(self.style.SUCCESS("[OK] LIMPIEZA COMPLETADA EXITOSAMENTE"))
                self.stdout.write(self.style.SUCCESS("=" * 60 + "\n"))

        except Exception as e:
            raise CommandError(f"Error al eliminar datos: {str(e)}") from e
