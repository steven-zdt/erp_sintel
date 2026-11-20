"""
FacturaCRUDService — Acceso a datos y persistencia para Facturas.

Responsabilidad única: Operaciones DML (Create/Delete) y acceso a QuerySets.
No contiene lógica de negocio compleja — delega la validación a BusinessService.

Reglas SINTEL v3.5:
- Todos los métodos son @staticmethod.
- Operaciones de escritura envueltas en @transaction.atomic.
"""

import logging
from typing import Any

from django.db import transaction

from apps.facturas.models import Factura, FacturaAnexos
from apps.facturas.services.plantilla_service import identificar, snapshot
from apps.facturas.services.selectors import FacturaSelectors

logger = logging.getLogger(__name__)


class FacturaCRUDService:
    """
    Servicio para operaciones CRUD de Facturas.
    """

    @staticmethod
    def qs_list(search: str | None = None):
        """Retorna el QuerySet para listados (vía Selectors)."""
        return FacturaSelectors.qs_list(search=search)

    @staticmethod
    def qs_detail():
        """Retorna el QuerySet para detalle (vía Selectors)."""
        return FacturaSelectors.qs_detail()

    @staticmethod
    @transaction.atomic
    def crear(factura_data: dict[str, Any], anexos_data: dict[str, Any] | None = None) -> Factura:
        """
        Persistencia básica de Factura y Anexos.
        """
        # Gobernanza: todo documento nace con la plantilla de lo que es (venta, compra, nota credito,
        # nota debito) y una copia de sus reglas. La carga desde XML ya las resolvio y valido
        # (`guardar_desde_dto`); los demas caminos (una venta que emite factura) la toman aqui.
        if "plantilla_snapshot" not in factura_data:
            ambito, plantilla, reglas = identificar(
                factura_data.get("tipo"), factura_data.get("naturaleza")
            )
            factura_data = {
                **factura_data,
                "plantilla": plantilla,
                "plantilla_snapshot": snapshot(plantilla, reglas, ambito),
            }
        factura = Factura.objects.create(**factura_data)

        if anexos_data:
            FacturaAnexos.objects.update_or_create(
                factura=factura,
                defaults=anexos_data,
            )

        # Modalidad del IVA (NORMAL / AIU / REVISAR) con la evidencia del XML recien guardado.
        from apps.facturas.services.modalidad_iva_service import ModalidadIvaService

        ModalidadIvaService.clasificar_sin_bloquear(
            factura, ubl_xml=(anexos_data or {}).get("ubl_xml") or None
        )
        return factura

    @staticmethod
    @transaction.atomic
    def eliminar(factura: Factura) -> None:
        """
        Elimina una factura y sus registros relacionados (v2.95).
        """
        # Eliminar nota de crédito asociada primero (OneToOne PROTECT workaround)
        # Usar la relación inversa "nota_credito" definida en el modelo
        if hasattr(factura, "nota_credito") and factura.nota_credito:
            try:
                factura.nota_credito.delete()
            except Exception as e:
                logger.warning(f"Error al eliminar NotaCredito: {str(e)}")

        # Anexos se eliminan por cascada o manualmente por seguridad
        try:
            anexos = FacturaAnexos.objects.get(factura=factura)
            anexos.delete()
        except FacturaAnexos.DoesNotExist:
            pass

        # Items se eliminan por CASCADE en el modelo
        factura.delete()
        logger.info(f"Factura {factura.numero} eliminada exitosamente.")

    @staticmethod
    @transaction.atomic
    def actualizar(factura: Factura, update_data: dict[str, Any]) -> Factura:
        """
        Actualiza campos específicos de una factura.

        # WARNING: SINTEL v3.5: Persistencia transaccional.
        """
        for field, value in update_data.items():
            setattr(factura, field, value)

        # SINTEL v3.5: Forzar timestamp de actualización
        if hasattr(factura, "updated_at"):
            factura.save(update_fields=list(update_data.keys()) + ["updated_at"])
        else:
            factura.save(update_fields=list(update_data.keys()))

        # Cartera: una venta pagada sale de Cartera de inmediato (nunca bloquea el guardado)
        if update_data.get("estado_pago") == "PAGADA":
            from apps.clientes.services.business_service import CarteraBusinessService

            CarteraBusinessService.sincronizar_pago_factura(factura)

        return factura
