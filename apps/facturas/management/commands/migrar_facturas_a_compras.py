"""
Reconciliacion masiva Facturas -> Compras (espejo de
`migrar_facturas_a_ventas.py`; ver AUDITORIA_DOMINIOS_FACTURACION.md
2026-11-03: Compras nunca tuvo un pipeline equivalente al de Ventas, asi
que ninguna Factura de naturaleza COMPRA quedaba con una OrdenCompra que
mostrara la tarjeta "Pagos" ni el boton editar).

"Migrar las facturas existentes a Compras" NO significa duplicar facturas
ni crear una segunda factura fiscal -- Facturas sigue siendo el unico SSoT
fiscal (CUFE/XML/autorizacion/consecutivo). Este comando solo actua del
lado comercial (RequisicionCompra + OrdenCompra, propiedad de Compras),
via `OrdenCompraBusinessService.crear_requisicion_y_orden_desde_factura_
compra()`.

A diferencia de Ventas, `OrdenCompraBusinessService.crear_orden_compra()`
(el flujo normal) exige una Solicitud de Compra APROBADA real con control de
presupuesto -- pensado para compras NUEVAS, no para reconstruir compras
historicas ya recibidas y pagadas. Por eso este comando crea tambien una
RequisicionCompra de migracion (sin cliente ni plantilla, mismo patron ya
usado por ~30 filas historicas reales que existian antes de que esos
campos fueran obligatorios en el Service Layer) -- decision explicita del
usuario (2026-11-03).

Criterio de match (mismo principio que Ventas, secc. 18, deliberadamente
estricto): solo se migra una Factura naturaleza COMPRA (tipo FE, con items)
que no tenga ya una OrdenCompra vinculada (`factura.orden_compra_origen`).
A diferencia de Ventas, no hay candidatas "a vincular" (Compras no tenia
ningun registro previo que pudiera coincidir por numero) -- toda Factura
sin OrdenCompra genera una OrdenCompra nueva.

Uso (reporte, no escribe nada -- default seguro):
    python manage.py migrar_facturas_a_compras

Para ejecutar de verdad (escribe en BD), requiere el flag explicito --apply:
    python manage.py migrar_facturas_a_compras --apply

Idempotente: correrlo dos veces sobre el mismo estado no crea duplicados
-- la segunda corrida solo encuentra facturas ya_vinculadas.
Concurrencia: select_for_update() sobre la Factura durante la creacion --
dos ejecuciones simultaneas no pueden migrar la misma factura dos veces
(la segunda pierde la carrera con IntegrityError, capturado y contado como
error, no crashea el comando).
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError as DRFValidationError

from apps.empresa.models import Empresa
from apps.facturas.models import Factura
from apps.perfil.services.crud_service import PerfilCRUDService


class Command(BaseCommand):
    help = (
        "Reconcilia Facturas de naturaleza COMPRA sin OrdenCompra vinculada: crea una "
        "RequisicionCompra + OrdenCompra de migracion y las vincula. Reporte solo por "
        "defecto -- requiere --apply para escribir. NUNCA crea una segunda factura fiscal."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Ejecuta de verdad (escribe en BD). Sin este flag, solo reporta (DRY RUN).",
        )
        parser.add_argument(
            "--solicitante-email",
            type=str,
            default=None,
            help=(
                "Email del usuario ADMIN cuyo Perfil queda como solicitante de las "
                "Requisiciones de migracion. Por defecto usa el primer ADMIN encontrado."
            ),
        )
        parser.add_argument(
            "--limit-detalle",
            type=int,
            default=20,
            help="Maximo de facturas a listar por categoria en el detalle (default: 20).",
        )

    def handle(self, *args, **options):
        from apps.compras.services.business_service import OrdenCompraBusinessService

        self.OrdenCompraBusinessService = OrdenCompraBusinessService
        apply_changes = options.get("apply")
        limit_detalle = options.get("limit_detalle", 20)

        modo = "APLICANDO CAMBIOS" if apply_changes else "DRY RUN (solo reporte, nada se escribe)"
        self.stdout.write(self.style.WARNING(f"Modo: {modo}"))

        if Empresa.get_solo() is None:
            self.stdout.write(
                self.style.WARNING("Sin Empresa configurada -- nada que reconciliar.")
            )
            return

        solicitante = self._resolver_solicitante(options.get("solicitante_email"))
        if apply_changes and solicitante is None:
            raise CommandError(
                "No se encontro un usuario ADMIN para usar como solicitante de las "
                "Requisiciones de migracion. Pasa --solicitante-email=<email>."
            )

        self._reconciliar(apply_changes, limit_detalle, solicitante)

    def _resolver_solicitante(self, email):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        qs = User.objects.filter(rol="ADMIN")
        if email:
            qs = qs.filter(email=email)
        user = qs.order_by("id").first()
        if not user:
            return None
        return PerfilCRUDService.perfil_de(user)

    def _reconciliar(self, apply_changes, limit_detalle, solicitante):
        stats = {
            "facturas_naturaleza_compra_total": 0,
            "facturas_naturaleza_venta": Factura.objects.filter(
                naturaleza=Factura.Naturaleza.VENTA
            ).count(),
            "notas_credito": Factura.objects.filter(tipo=Factura.TipoFactura.NC).count(),
            "notas_debito": Factura.objects.filter(tipo=Factura.TipoFactura.ND).count(),
            "ya_vinculadas": 0,
            "ordenes_creadas": 0,
            "omitidas_sin_items": 0,
            "errores": 0,
        }
        detalle_errores = []

        qs = (
            Factura.objects.filter(
                naturaleza=Factura.Naturaleza.COMPRA,
                tipo=Factura.TipoFactura.FE,
            )
            .prefetch_related("items")
            .order_by("id")
        )
        stats["facturas_naturaleza_compra_total"] = qs.count()

        for factura in qs.iterator(chunk_size=100):
            if hasattr(factura, "orden_compra_origen"):
                stats["ya_vinculadas"] += 1
                continue

            if not list(factura.items.all()):
                stats["omitidas_sin_items"] += 1
                continue

            if not apply_changes:
                stats["ordenes_creadas"] += 1
                continue

            try:
                with transaction.atomic():
                    factura_lock = Factura.objects.select_for_update().get(pk=factura.pk)
                    if hasattr(factura_lock, "orden_compra_origen"):
                        stats["ya_vinculadas"] += 1
                        continue
                    self.OrdenCompraBusinessService.crear_requisicion_y_orden_desde_factura_compra(
                        factura_lock, solicitante
                    )
                    stats["ordenes_creadas"] += 1
            except (ValueError, DRFValidationError) as exc:
                stats["errores"] += 1
                detalle_errores.append({"factura": factura.numero, "error": str(exc)})
            except IntegrityError as exc:
                stats["errores"] += 1
                detalle_errores.append(
                    {"factura": factura.numero, "error": f"race/integridad: {exc}"}
                )

        self.stdout.write(self.style.SUCCESS("\n=== Resultado ==="))
        for k, v in stats.items():
            self.stdout.write(f"  {k}: {v}")
        if detalle_errores:
            self.stdout.write(self.style.ERROR("  Errores:"))
            for err in detalle_errores[:limit_detalle]:
                self.stdout.write(f"    - {err['factura']}: {err['error']}")
            if len(detalle_errores) > limit_detalle:
                self.stdout.write(
                    f"    ... {len(detalle_errores) - limit_detalle} adicionales omitidos"
                )

        return stats
