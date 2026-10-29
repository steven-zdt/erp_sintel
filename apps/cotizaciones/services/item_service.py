import logging
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction

from ..models import CotizacionItem

logger = logging.getLogger(__name__)

ITEM_LIST_FIELDS = (
    "id",
    "uuid",
    "cotizacion_id",
    "tipo_item",
    "producto_id",
    "servicio_id",
    "descripcion",
    "marca",
    "referencia",
    "unidad",
    "cantidad",
    "costo_unitario",
    "porcentaje_utilidad",
    "precio_unitario_venta",
    "subtotal_linea",
    "orden",
)


class CotizacionItemSelector:
    @staticmethod
    def get_list(cotizacion_id):
        filters = {}
        if cotizacion_id:
            if "-" in str(cotizacion_id):  # Probable UUID
                filters["cotizacion__uuid"] = cotizacion_id
            else:
                filters["cotizacion_id"] = cotizacion_id

        return CotizacionItem.objects.filter(**filters).only(*ITEM_LIST_FIELDS).order_by("orden")

    @staticmethod
    def get_detail(uuid=None, pk=None):
        if uuid:
            return CotizacionItem.objects.filter(uuid=uuid).only(*ITEM_LIST_FIELDS).first()
        return CotizacionItem.objects.filter(pk=pk).only(*ITEM_LIST_FIELDS).first()


class CotizacionItemCRUDService:
    @staticmethod
    @transaction.atomic
    def crear(data):
        return CotizacionItem.objects.create(**data)

    @staticmethod
    @transaction.atomic
    def actualizar(instance, data):
        for attr, value in data.items():
            setattr(instance, attr, value)
        instance.save()
        return instance

    @staticmethod
    @transaction.atomic
    def eliminar(instance):
        instance.delete()
        return True


class CotizacionItemBusinessService:
    HUNDRED = Decimal("100")
    MONEY_Q = Decimal("0.01")

    @staticmethod
    def _q(value):
        return value.quantize(CotizacionItemBusinessService.MONEY_Q, rounding=ROUND_HALF_UP)

    @staticmethod
    def calcular_precios(cantidad, costo_unitario, porcentaje_utilidad):
        factor = Decimal("1") + (porcentaje_utilidad / CotizacionItemBusinessService.HUNDRED)
        precio_venta = CotizacionItemBusinessService._q(costo_unitario * factor)
        subtotal = CotizacionItemBusinessService._q(cantidad * precio_venta)
        return precio_venta, subtotal

    @classmethod
    @transaction.atomic
    def registrar(cls, data, instance=None, recalcular=True):
        from .business_service import (
            CotizacionService,  # WARNING: IMPORT LAZY — circular: business_service imports CotizacionItemBusinessService from this module
        )

        # En una edicion parcial (PATCH) lo que no viene conserva el valor del item: calcular con
        # 0 dejaba precio y subtotal en 0 al cambiar, por ejemplo, solo la descripcion.
        def _valor(campo):
            if campo in data:
                return data[campo] or 0
            return (getattr(instance, campo, 0) if instance else 0) or 0

        cantidad = Decimal(str(_valor("cantidad")))
        costo = Decimal(str(_valor("costo_unitario")))
        utilidad = Decimal(str(_valor("porcentaje_utilidad")))

        precio_venta, subtotal = cls.calcular_precios(cantidad, costo, utilidad)

        data["precio_unitario_venta"] = precio_venta
        data["subtotal_linea"] = subtotal

        # Limpieza de datos antes de persistir
        data.pop("id", None)
        data.pop("uuid", None)

        if instance:
            # Asegurar que no cambiamos la cotizacion del item
            data.pop("cotizacion", None)
            item = CotizacionItemCRUDService.actualizar(instance, data)
        else:
            item = CotizacionItemCRUDService.crear(data)

        # recalcular=False: usado por CotizacionService._sync_items(), que ya
        # recalcula una sola vez al final del loop completo -- antes cada
        # item del loop disparaba su propio recalculo (2 SELECT + 1 UPDATE
        # cada uno) que se descartaba de inmediato, N+1 real (hallazgo real,
        # auditoria de modernizacion, 2026-08-27). El contrato para
        # CotizacionItemViewSet (item individual via API) no cambia --
        # sigue recalculando de inmediato por defecto.
        if recalcular:
            CotizacionService.calcular_totales(item.cotizacion_id)

        return item

    @classmethod
    @transaction.atomic
    def eliminar_item(cls, instance, recalcular=True):
        from .business_service import CotizacionService  # WARNING: IMPORT LAZY — circular

        cotizacion_id = instance.cotizacion_id
        CotizacionItemCRUDService.eliminar(instance)
        if recalcular:
            CotizacionService.calcular_totales(cotizacion_id)
        return True


class CotizacionItemServiceMixin:
    @property
    def selector_class(self):
        return CotizacionItemSelector

    @property
    def business_service_class(self):
        return CotizacionItemBusinessService

    def get_qs_list(self):
        cotizacion_id = self.request.query_params.get("cotizacion_id")
        return self.selector_class.get_list(cotizacion_id)

    def get_qs_detail(self):
        return CotizacionItem.objects.all().only(*ITEM_LIST_FIELDS)

    @staticmethod
    def _exigir_cotizacion_editable(cotizacion):
        """Los items siguen la regla de su cotizacion: solo BORRADOR sin aprobacion pendiente."""
        from ..models import Cotizacion
        from .business_service import CotizacionService

        if not isinstance(cotizacion, Cotizacion):
            cotizacion = Cotizacion.objects.get(pk=cotizacion)
        CotizacionService.exigir_editable(cotizacion)

    @staticmethod
    def _gobernar_utilidad(cotizacion, datos):
        """La utilidad del item debe estar en el rango de la plantilla con la que nacio la
        cotizacion (las anteriores a las plantillas no se validan)."""
        from .plantilla_service import GobernanzaCotizacion, reglas_de_snapshot

        if "porcentaje_utilidad" not in datos:
            return
        reglas = reglas_de_snapshot(cotizacion.plantilla_snapshot)
        if reglas is not None:
            GobernanzaCotizacion.validar_utilidad_items(reglas, [datos["porcentaje_utilidad"]])

    def service_crear_item(self, serializer):
        cotizacion = serializer.validated_data["cotizacion"]
        self._exigir_cotizacion_editable(cotizacion)
        self._gobernar_utilidad(cotizacion, serializer.validated_data)
        return self.business_service_class.registrar(serializer.validated_data)

    def service_actualizar_item(self, instance, serializer):
        self._exigir_cotizacion_editable(instance.cotizacion_id)
        self._gobernar_utilidad(instance.cotizacion, serializer.validated_data)
        return self.business_service_class.registrar(serializer.validated_data, instance=instance)

    def service_eliminar_item(self, instance):
        self._exigir_cotizacion_editable(instance.cotizacion_id)
        return self.business_service_class.eliminar_item(instance)
