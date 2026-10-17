import logging

from django.db import IntegrityError, transaction
from django.db.models import Q

from ..models import Producto

logger = logging.getLogger(__name__)

PRODUCTO_LIST_FIELDS = (
    "id",
    "uuid",
    "codigo",
    "nombre",
    "marca",
    "referencia",
    "unidad",
    "precio_venta",
    "activo",
    "created_at",
)
PRODUCTO_DETAIL_FIELDS = PRODUCTO_LIST_FIELDS


class ProductoSelector:
    @staticmethod
    def get_list(search=None, activo=None):
        qs = Producto.objects.all()
        if search:
            qs = qs.filter(
                Q(nombre__icontains=search)
                | Q(codigo__icontains=search)
                | Q(marca__icontains=search)
                | Q(referencia__icontains=search)
            )
        if activo is not None:
            qs = qs.filter(activo=activo)
        return qs.only(*PRODUCTO_LIST_FIELDS).order_by("-created_at")

    @staticmethod
    def get_detail(pk=None, uuid=None):
        if uuid:
            return Producto.objects.filter(uuid=uuid).only(*PRODUCTO_DETAIL_FIELDS).first()
        return Producto.objects.filter(pk=pk).only(*PRODUCTO_DETAIL_FIELDS).first()


class ProductoCRUDService:
    @staticmethod
    @transaction.atomic
    def crear(data):
        return Producto.objects.create(**data)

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


class ProductoBusinessService:
    @staticmethod
    def registrar(data, instance=None):
        # DSV and logic
        codigo = data.get("codigo")
        if codigo:
            exists = Producto.objects.filter(codigo=codigo)
            if instance:
                exists = exists.exclude(pk=instance.pk)
            if exists.exists():
                raise ValueError(f"El codigo {codigo} ya esta en uso.")

        try:
            if instance:
                return ProductoCRUDService.actualizar(instance, data)
            return ProductoCRUDService.crear(data)
        except IntegrityError as exc:
            # Ultima linea de defensa contra la condicion de carrera que el
            # chequeo de arriba no cubre (uniq_producto_codigo,
            # ver models.py) -- mismo mensaje de negocio, sin exponer SQL.
            if "uniq_producto_codigo" in str(exc):
                raise ValueError(f"El codigo {codigo} ya esta en uso.") from exc
            raise

    @staticmethod
    def eliminar(instance):
        return ProductoCRUDService.eliminar(instance)


class ProductoServiceMixin:
    @property
    def selector_class(self):
        return ProductoSelector

    @property
    def business_service_class(self):
        return ProductoBusinessService

    def get_qs_list(self):
        search = self.request.query_params.get("search")
        return self.selector_class.get_list(search=search)

    def get_qs_detail(self):
        return self.selector_class.get_list()

    def service_crear_producto(self, serializer):
        return self.business_service_class.registrar(serializer.validated_data)

    def service_actualizar_producto(self, instance, serializer):
        return self.business_service_class.registrar(serializer.validated_data, instance=instance)

    def service_eliminar_producto(self, instance):
        return self.business_service_class.eliminar(instance)
