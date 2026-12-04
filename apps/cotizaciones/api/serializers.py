"""
Serializadores para Cotizaciones v2.62.0 - SINTEL FSD
"""

import logging
from decimal import Decimal

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.clientes.models import Cliente
from apps.core.api.utils import UUIDOrPKRelatedField
from apps.empresa.models import Sede

from ..configuracion.models import ConfiguracionCotizacion
from ..models import (
    Cotizacion,
    CotizacionItem,
    CotizacionSoporteAprobacion,
    Producto,
    Servicio,
)

logger = logging.getLogger(__name__)


class ProductoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Producto
        fields = [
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
        ]
        read_only_fields = ["uuid", "created_at"]
        # Sin empresa en uniq_producto_codigo, DRF agregaria un UniqueValidator
        # que se adelanta al mensaje de negocio de ProductoBusinessService.registrar().
        extra_kwargs = {"codigo": {"validators": []}}


class ServicioSerializer(serializers.ModelSerializer):
    class Meta:
        model = Servicio
        fields = ["id", "uuid", "nombre", "precio_venta", "activo", "created_at"]
        read_only_fields = ["uuid", "created_at"]


class RangosItemMixin:
    """Rangos de negocio de una linea de cotizacion (nested y standalone)."""

    def validate_cantidad(self, value):
        if value is None or value <= 0:
            raise serializers.ValidationError("La cantidad debe ser mayor a 0.")
        return value

    def validate_costo_unitario(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("El costo unitario no puede ser negativo.")
        return value

    def validate_porcentaje_utilidad(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("El porcentaje de utilidad no puede ser negativo.")
        return value


class CotizacionItemNestedSerializer(RangosItemMixin, serializers.ModelSerializer):
    """Items embebidos en CotizacionSerializer. Sin campo cotizacion - lo asigna el servicio."""

    id = serializers.IntegerField(required=False, allow_null=True)

    def validate_descripcion(self, value):
        if not (value or "").strip():
            raise serializers.ValidationError("La descripcion del item es obligatoria.")
        return value

    class Meta:
        model = CotizacionItem
        fields = [
            "id",
            "uuid",
            "tipo_item",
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
        ]
        read_only_fields = ["uuid", "precio_unitario_venta", "subtotal_linea"]


class CotizacionItemSerializer(RangosItemMixin, serializers.ModelSerializer):
    """Standalone para CRUD directo de items via CotizacionItemViewSet."""

    class Meta:
        model = CotizacionItem
        fields = [
            "id",
            "uuid",
            "cotizacion",
            "tipo_item",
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
        ]
        read_only_fields = ["uuid", "precio_unitario_venta", "subtotal_linea"]


class CotizacionListSerializer(serializers.ModelSerializer):
    cliente_nombre = serializers.ReadOnlyField(source="cliente.nombre_comercial")
    cliente_razon_social = serializers.CharField(
        source="destinatario_nombre",
        read_only=True,
        help_text="Cliente o, si no esta registrado, el tercero",
    )
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)

    # DT-SEDE-04: sede para KPIs por sede
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, allow_null=True)
    # Procesos abiertos, anotados por el listado del dt (procesos_service); sin anotar, None.
    factura_numero = serializers.CharField(read_only=True, default=None)
    requisicion_numero = serializers.CharField(read_only=True, default=None)
    requisiciones_total = serializers.IntegerField(read_only=True, default=None, allow_null=True)
    proyecto_codigo = serializers.CharField(read_only=True, default=None)

    class Meta:
        model = Cotizacion
        fields = [
            "id",
            "uuid",
            "numero_cotizacion",
            "codigo_unico",
            "tipo_cotizacion",
            "estado",
            "estado_display",
            "fecha_emision",
            "fecha_vencimiento",
            "total_con_impuestos",
            "cliente",
            "cliente_nombre",
            "cliente_razon_social",
            "created_at",
            "sede_nombre",  # DT-SEDE-04
            "factura_numero",
            "requisicion_numero",
            "requisiciones_total",
            "proyecto_codigo",
        ]
        read_only_fields = fields


class AprobacionClienteSerializer(serializers.Serializer):
    """POST cotizaciones/{uuid}/aprobar-cliente/ (multipart si lleva documento)."""

    fecha_aprobacion = serializers.DateField(help_text="Fecha en que el cliente aprobó")
    tipo = serializers.ChoiceField(
        choices=CotizacionSoporteAprobacion.Tipo.choices,
        required=False,
        allow_blank=True,
        help_text="Obligatorio si se anexa archivo",
    )
    referencia = serializers.CharField(required=False, allow_blank=True, max_length=100)
    observacion = serializers.CharField(required=False, allow_blank=True, max_length=500)
    archivo = serializers.FileField(required=False, allow_empty_file=True)
    cliente = UUIDOrPKRelatedField(
        queryset=Cliente.objects.filter(activo=True),
        required=False,
        allow_null=True,
        help_text="Obligatorio si la cotización no tiene un cliente registrado",
    )


class SoporteAprobacionSerializer(serializers.ModelSerializer):
    tipo_display = serializers.CharField(source="get_tipo_display", read_only=True)
    subido_por = serializers.CharField(source="subido_por.user", read_only=True, default=None)
    archivo = serializers.FileField(write_only=True, allow_empty_file=True)

    class Meta:
        model = CotizacionSoporteAprobacion
        fields = [
            "uuid",
            "tipo",
            "tipo_display",
            "referencia",
            "archivo",
            "nombre_original",
            "subido_por",
            "created_at",
        ]
        read_only_fields = ["uuid", "nombre_original", "created_at"]


class VincularFacturasSerializer(serializers.Serializer):
    """POST cotizaciones/vincular-facturas/: asocia por valor las facturas de venta a sus cotizaciones."""

    modo = serializers.ChoiceField(choices=["simular", "aplicar"], default="simular")
    confianza_minima = serializers.ChoiceField(
        choices=["EXACTA", "PROBABLE"],
        default="EXACTA",
        help_text="Solo se asocian las propuestas con esta coincidencia o mejor.",
    )
    desde = serializers.DateField(required=False)
    hasta = serializers.DateField(required=False)
    precio_primero = serializers.BooleanField(
        default=False,
        help_text=(
            "El valor manda: asocia aunque la cotizacion tenga otro cliente o una fecha posterior, "
            "y la cotizacion toma el cliente de la factura."
        ),
    )
    tolerancia = serializers.DecimalField(
        max_digits=4,
        decimal_places=2,
        default=Decimal("0.02"),
        min_value=Decimal("0.00"),
        max_value=Decimal("0.05"),
        help_text="Diferencia maxima de valor como fraccion de la factura (0.02 = 2 %).",
    )


class CrearDesdeFacturasSerializer(serializers.Serializer):
    """POST cotizaciones/crear-desde-facturas/: crea la cotizacion que falta a cada factura de venta."""

    modo = serializers.ChoiceField(choices=["simular", "aplicar"], default="simular")
    facturas = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        allow_empty=False,
        help_text="Solo estas facturas; si se omite, todas las que siguen sin cotizacion.",
    )


class VincularFacturaSerializer(serializers.Serializer):
    """POST cotizaciones/{uuid}/vincular-factura/."""

    factura_uuid = serializers.UUIDField()


class CotizacionSerializer(serializers.ModelSerializer):
    items = CotizacionItemNestedSerializer(many=True, required=False)
    cliente_nombre = serializers.ReadOnlyField(source="cliente.nombre_comercial")
    configuracion_nombre = serializers.ReadOnlyField(source="configuracion.nombre_configuracion")
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    cliente = UUIDOrPKRelatedField(
        queryset=Cliente.objects.filter(activo=True), required=False, allow_null=True
    )
    configuracion = UUIDOrPKRelatedField(queryset=ConfiguracionCotizacion.objects.all())

    # DT-SEDE-04: sede para KPIs por sede
    sede = UUIDOrPKRelatedField(
        queryset=Sede.objects.only("id", "uuid", "nombre"),
        required=False,
        allow_null=True,
        help_text="UUID de la sede que emite la cotizacion (opcional)",
    )
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, allow_null=True)
    # Gobernanza: la plantilla se elige por tipo de cotizacion (o se fuerza con `plantilla_uuid` al
    # crear); la copia de sus reglas queda en `plantilla_snapshot` y nunca se escribe a mano.
    plantilla = serializers.SerializerMethodField()
    plantilla_uuid = serializers.UUIDField(
        write_only=True,
        required=False,
        allow_null=True,
        help_text="Plantilla de gobernanza (solo al crear). Si no viene se usa la vigente del tipo de cotizacion.",
    )

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_plantilla(self, obj):
        return (obj.plantilla_snapshot or {}).get("uuid")

    class Meta:
        model = Cotizacion
        fields = [
            "uuid",
            "numero_cotizacion",
            "codigo_unico",
            "cliente",
            "cliente_nombre",
            "tercero_nombre",
            "tercero_documento",
            "tercero_email",
            "tercero_telefono",
            "configuracion",
            "configuracion_nombre",
            "tipo_cotizacion",
            "estado",
            "estado_display",
            "fecha_emision",
            "fecha_vencimiento",
            "aplica_aiu",
            "porcentaje_aiu_admin",
            "porcentaje_aiu_imprevistos",
            "porcentaje_aiu_utilidad",
            "iva_porcentaje",
            "total_con_impuestos",
            "dias_totales",
            "dias_infraestructura",
            "dias_instalacion",
            "dias_configuracion",
            "dias_pruebas",
            "sede",
            "sede_nombre",  # DT-SEDE-04
            "plantilla",
            "plantilla_uuid",
            "plantilla_snapshot",
            "items",
        ]
        read_only_fields = [
            "plantilla_snapshot",
            "numero_cotizacion",
            "codigo_unico",
            "total_con_impuestos",
            "estado_display",
            "sede_nombre",
        ]
        # Opcional: sin el, el servicio lo calcula con los dias de validez del perfil
        extra_kwargs = {"fecha_vencimiento": {"required": False}}

    def validate(self, attrs):
        """Debe haber un cliente registrado o un tercero con nombre.

        En un PATCH se toma lo que no vino de la instancia (un PATCH parcial no
        debe fallar ni borrar el destinatario existente).
        """
        inst = self.instance
        cliente = attrs["cliente"] if "cliente" in attrs else getattr(inst, "cliente", None)
        if "tercero_nombre" in attrs:
            tercero = (attrs["tercero_nombre"] or "").strip()
        else:
            tercero = getattr(inst, "tercero_nombre", "")
        if not cliente and not tercero:
            raise serializers.ValidationError(
                {"cliente": "Elige un cliente o escribe el nombre del tercero."}
            )
        return attrs

    @staticmethod
    def _porcentaje(value, nombre):
        if value is not None and not 0 <= value <= 100:
            raise serializers.ValidationError(f"{nombre} debe estar entre 0 y 100.")
        return value

    def validate_iva_porcentaje(self, value):
        return self._porcentaje(value, "El IVA")

    def validate_porcentaje_aiu_admin(self, value):
        return self._porcentaje(value, "El AIU de administracion")

    def validate_porcentaje_aiu_imprevistos(self, value):
        return self._porcentaje(value, "El AIU de imprevistos")

    def validate_porcentaje_aiu_utilidad(self, value):
        return self._porcentaje(value, "El AIU de utilidad")

    def _dias(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Los dias no pueden ser negativos.")
        return value

    validate_dias_totales = _dias
    validate_dias_infraestructura = _dias
    validate_dias_instalacion = _dias
    validate_dias_configuracion = _dias
    validate_dias_pruebas = _dias
