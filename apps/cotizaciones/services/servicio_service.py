import logging

from django.db import transaction

from ..models import Servicio

logger = logging.getLogger(__name__)

SERVICIO_LIST_FIELDS = (
    "id",
    "uuid",
    "nombre",
    "precio_venta",
    "activo",
    "created_at",
)
SERVICIO_DETAIL_FIELDS = SERVICIO_LIST_FIELDS


class ServicioSelector:
    @staticmethod
    def get_list(search=None, activo=None):
        qs = Servicio.objects.all()
        if search:
            qs = qs.filter(nombre__icontains=search)
        if activo is not None:
            qs = qs.filter(activo=activo)
        return qs.only(*SERVICIO_LIST_FIELDS).order_by("-created_at")

    @staticmethod
    def get_detail(pk=None, uuid=None):
        if uuid:
            return Servicio.objects.filter(uuid=uuid).only(*SERVICIO_DETAIL_FIELDS).first()
        return Servicio.objects.filter(pk=pk).only(*SERVICIO_DETAIL_FIELDS).first()


class ServicioCRUDService:
    @staticmethod
    @transaction.atomic
    def crear(data):
        return Servicio.objects.create(**data)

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


class ServicioBusinessService:
    @staticmethod
    def registrar(data, instance=None):
        if instance:
            return ServicioCRUDService.actualizar(instance, data)
        return ServicioCRUDService.crear(data)

    @staticmethod
    def eliminar(instance):
        return ServicioCRUDService.eliminar(instance)


class ServicioServiceMixin:
    @property
    def selector_class(self):
        return ServicioSelector

    @property
    def business_service_class(self):
        return ServicioBusinessService

    def get_qs_list(self):
        search = self.request.query_params.get("search")
        return self.selector_class.get_list(search=search)

    def get_qs_detail(self):
        return self.selector_class.get_list()

    def service_crear_servicio(self, serializer):
        return self.business_service_class.registrar(serializer.validated_data)

    def service_actualizar_servicio(self, instance, serializer):
        return self.business_service_class.registrar(serializer.validated_data, instance=instance)

    def service_eliminar_servicio(self, instance):
        return self.business_service_class.eliminar(instance)
