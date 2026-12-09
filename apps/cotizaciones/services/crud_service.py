import logging
from decimal import Decimal

from django.db.models import DecimalField, ExpressionWrapper, F, Sum

from ..models import Cotizacion, CotizacionItem

logger = logging.getLogger(__name__)


class CotizacionCRUDService:
    @staticmethod
    def create_cotizacion(**kwargs):
        return Cotizacion.objects.create(**kwargs)

    @staticmethod
    def update_cotizacion(instance, **kwargs):
        for field, value in kwargs.items():
            setattr(instance, field, value)
        instance.save()
        return instance

    @staticmethod
    def delete_items_for_cotizacion(cotizacion):
        cotizacion.items.all().delete()

    @staticmethod
    def delete_cotizacion(instance):
        instance.delete()

    @staticmethod
    def get_cotizacion_for_totals(cotizacion_id):
        cotizacion = (
            Cotizacion.objects.filter(id=cotizacion_id)
            .only(
                "id",
                "iva_porcentaje",
                "aplica_aiu",
                "porcentaje_aiu_admin",
                "porcentaje_aiu_imprevistos",
                "porcentaje_aiu_utilidad",
                "total_con_impuestos",
            )
            .first()
        )
        if not cotizacion:
            raise ValueError("cotizacion not found")
        return cotizacion

    @staticmethod
    def get_items_subtotal(cotizacion_id):
        subtotal_db = (
            CotizacionItem.objects.filter(cotizacion_id=cotizacion_id)
            .only("subtotal_linea")
            .aggregate(total=Sum("subtotal_linea"))
            .get("total")
        )
        return Decimal("0.00") if subtotal_db is None else Decimal(str(subtotal_db))

    @staticmethod
    def get_items_costo_por_tipo(cotizacion_id) -> dict:
        """{tipo_item: suma de cantidad x costo_unitario} (lo que cuesta, sin utilidad)."""
        filas = (
            CotizacionItem.objects.filter(cotizacion_id=cotizacion_id)
            .values("tipo_item")
            .annotate(
                total=Sum(
                    ExpressionWrapper(
                        F("cantidad") * F("costo_unitario"),
                        output_field=DecimalField(max_digits=24, decimal_places=4),
                    )
                )
            )
            .order_by()
        )
        return {f["tipo_item"]: Decimal(str(f["total"] or 0)) for f in filas}

    @staticmethod
    def get_items_subtotales_por_tipo(cotizacion_id) -> dict:
        """{tipo_item: suma de subtotal_linea} (sin IVA), agregado en BD."""
        filas = (
            CotizacionItem.objects.filter(cotizacion_id=cotizacion_id)
            .values("tipo_item")
            .annotate(total=Sum("subtotal_linea"))
            .order_by()
        )
        return {f["tipo_item"]: Decimal(str(f["total"] or 0)) for f in filas}
