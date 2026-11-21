"""
Serializers para Inventario v2.60.

WARNING: SINTEL v2.60: Sincronización Arquitectónica
- NormalizationMixin: Todos los serializadores heredan de este Mixin para sanitizar strings y validar tipos
- Validación Estricta: validate_<field> para asegurar que ForeignKeys existan
- Separación List/Detail: ListSerializer para tablas, DetailSerializer para formularios
- Campos Explícitos: PROHIBIDO __all__, usar campos explícitos alineados con LIST_FIELDS y DETAIL_FIELDS
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from rest_framework import serializers

from apps.core.api.utils import NormalizationMixin as BaseMixin
from apps.empresa.models import Area, Sede
from apps.inventario.models import (
    ActivoFijo,
    CategoriaItem,
    HistorialServicio,
    MovimientoInventario,
    Producto,
    Servicio,
    TrasladoInventario,
)

# WARNING: v2.60: Importar campos desde services.py (SSoT)


# ==============================================================================
# EXTENDED NORMALIZATION MIXIN (Module-specific enhancements)
# ==============================================================================
class NormalizationMixin(BaseMixin):
    """
    WARNING: v2.60: Extiende mixin base con normalizaciones específicas de Inventario.
    """


class UUIDOrPKRelatedField(serializers.PrimaryKeyRelatedField):
    """Campo relacionado que acepta UUID publico o PK interno en formularios legacy."""

    def get_queryset(self):
        queryset = super().get_queryset()
        return queryset

    def to_internal_value(self, data):
        if data in (None, ""):
            if self.allow_null:
                return None
            self.fail("required")
        data_str = str(data)
        if not data_str.isdigit():
            queryset = self.get_queryset()
            try:
                return queryset.get(uuid=data_str)
            except TypeError, ValueError, queryset.model.DoesNotExist:
                self.fail("does_not_exist", pk_value=data)
        return super().to_internal_value(data)


# ==============================================================================
# CATEGORÍAS
# ==============================================================================
class CategoriaItemListSerializer(serializers.ModelSerializer):
    """
    WARNING: v2.60: Serializer optimizado para LISTAS (Tabulator Factory).
    Solo incluye campos estrictamente necesarios para la tabla del frontend.
    Campos alineados con CATEGORIA_LIST_FIELDS de services.py.
    """

    id = serializers.UUIDField(source="uuid", read_only=True)
    pk = serializers.IntegerField(source="id", read_only=True)

    class Meta:
        model = CategoriaItem
        fields = ["id", "pk", "nombre", "descripcion", "aplicacion", "activo"]
        read_only_fields = ["id", "pk"]


class CategoriaItemDetailSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    WARNING: v2.60: Serializer completo para DETALLE/EDICIÓN de Categorías.
    Campos alineados con CATEGORIA_DETAIL_FIELDS de services.py.
    Aplica NormalizationMixin para sanitizar datos de entrada.
    """

    id = serializers.UUIDField(source="uuid", read_only=True)
    pk = serializers.IntegerField(source="id", read_only=True)

    class Meta:
        model = CategoriaItem
        fields = [
            "id",
            "pk",
            "nombre",
            "descripcion",
            "aplicacion",
            "imagen",
            "activo",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "pk", "created_at", "updated_at"]

    def validate(self, attrs):
        """WARNING: Zero Trust: Normalización estricta antes de persistir."""
        attrs = self.normalize_data(attrs)
        return attrs

    def validate_nombre(self, value):
        """
        WARNING: v2.60: Validación estricta - Evitar nombres duplicados.
        Zero Trust: No confiar en el frontend.
        """
        if not value:
            return value

        # Normalizar para comparación
        nombre_clean = value.strip()

        qs = CategoriaItem.objects.filter(nombre__iexact=nombre_clean)

        # Si estamos editando, excluir la instancia actual
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)

        if qs.exists():
            raise ValidationError(
                f"Ya existe una categoría con el nombre '{nombre_clean}'. Elija un nombre diferente."
            )

        return nombre_clean


# ==============================================================================
# PRODUCTOS
# ==============================================================================
class ProductoListSerializer(serializers.ModelSerializer):
    """
    WARNING: v2.60: Serializer optimizado para LISTAS (Tabulator Factory).
    Solo incluye campos estrictamente necesarios para la tabla del frontend.
    Campos alineados con PRODUCTO_LIST_FIELDS de services.py.
    Incluye campos calculados para visualización.
    """

    categoria_nombre = serializers.CharField(source="categoria.nombre", read_only=True)
    activo_display = serializers.CharField(source="get_activo_display", read_only=True)
    id = serializers.UUIDField(source="uuid", read_only=True)
    pk = serializers.IntegerField(source="id", read_only=True)

    # WARNING: v2.60: Campos calculados (lógica en backend - Zero Trust)
    stock_total = serializers.DecimalField(
        source="stock_actual", max_digits=14, decimal_places=3, read_only=True
    )
    valor_inventario = serializers.SerializerMethodField()
    alerta_stock = serializers.SerializerMethodField()

    class Meta:
        model = Producto
        fields = [
            "id",
            "pk",
            "codigo",
            "nombre",
            "categoria",
            "categoria_nombre",
            "stock_actual",
            "stock_total",
            "stock_minimo",
            "precio_venta",
            "costo_promedio",
            "valor_inventario",
            "alerta_stock",
            "activo",
            "activo_display",
            "imagen",
            "unidad",
        ]
        read_only_fields = [
            "id",
            "pk",
            "categoria_nombre",
            "activo_display",
            "stock_total",
            "valor_inventario",
            "alerta_stock",
        ]

    def get_valor_inventario(self, obj) -> float:
        """
        WARNING: v2.60: Calcula el valor total del inventario: stock_actual * costo_promedio
        Lógica en backend (Zero Trust) - No confiar en cálculos del frontend.
        """
        stock = obj.stock_actual or Decimal("0")
        costo = obj.costo_promedio or Decimal("0")
        return float(stock * costo)

    def get_alerta_stock(self, obj) -> bool:
        """
        WARNING: v2.60: Retorna True si el stock actual es menor o igual al stock mínimo.
        Lógica en backend (Zero Trust).
        """
        stock_actual = obj.stock_actual or 0
        stock_minimo = obj.stock_minimo or 0
        return stock_actual <= stock_minimo


class ProductoDetailSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    WARNING: v2.60: Serializer completo para DETALLE/EDICIÓN de Productos.
    Campos alineados con PRODUCTO_DETAIL_FIELDS de services.py.
    Aplica NormalizationMixin para sanitizar datos de entrada.
    """

    categoria_nombre = serializers.CharField(source="categoria.nombre", read_only=True)
    id = serializers.UUIDField(source="uuid", read_only=True)
    pk = serializers.IntegerField(source="id", read_only=True)
    categoria = UUIDOrPKRelatedField(
        queryset=CategoriaItem.objects.all(),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Producto
        fields = [
            "id",
            "pk",
            "codigo",
            "nombre",
            "categoria",
            "categoria_nombre",
            "descripcion",
            "unidad",
            "imagen",
            "precio_venta",
            "costo_promedio",
            "stock_actual",
            "stock_minimo",
            "activo",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "pk",
            "created_at",
            "updated_at",
            "stock_actual",
            "costo_promedio",
        ]

    def validate(self, attrs):
        """WARNING: Zero Trust: Normalización estricta antes de persistir."""
        attrs = self.normalize_data(attrs)
        return attrs

    def validate_stock_minimo(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("El stock minimo no puede ser negativo.")
        return value

    def validate_categoria(self, value):
        """
        WARNING: v2.60: Validación estricta - Asegurar que la categoría exista.
        Zero Trust: No confiar en el frontend.
        """
        if value is None:
            return value  # Permitir None (categoría opcional)

        if not CategoriaItem.objects.filter(pk=value.id).exists():
            raise ValidationError(f"La categoría con ID {value.id} no existe.")

        # Validar que la categoría sea aplicable a productos
        if value.aplicacion not in [
            CategoriaItem.Aplicacion.PRODUCTO,
            CategoriaItem.Aplicacion.TODO,
        ]:
            raise ValidationError(f"La categoría '{value.nombre}' no es aplicable a productos.")

        return value


class StockResponseSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    pk = serializers.IntegerField(required=False)
    nombre = serializers.CharField()
    stock_actual = serializers.DecimalField(max_digits=14, decimal_places=3)


# ==============================================================================
# SERVICIOS
# ==============================================================================
class ServicioListSerializer(serializers.ModelSerializer):
    """
    WARNING: v2.60: Serializer optimizado para LISTAS (Tabulator Factory).
    Solo incluye campos estrictamente necesarios para la tabla del frontend.
    Campos alineados con SERVICIO_LIST_FIELDS de services.py.
    """

    categoria_nombre = serializers.CharField(source="categoria.nombre", read_only=True)
    activo_display = serializers.CharField(source="get_activo_display", read_only=True)
    id = serializers.UUIDField(source="uuid", read_only=True)
    pk = serializers.IntegerField(source="id", read_only=True)

    class Meta:
        model = Servicio
        fields = [
            "id",
            "pk",
            "codigo",
            "nombre",
            "categoria",
            "categoria_nombre",
            "precio_venta",
            "activo",
            "activo_display",
            "imagen",
        ]
        read_only_fields = ["id", "pk", "categoria_nombre", "activo_display"]


class ServicioDetailSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    WARNING: v2.60: Serializer completo para DETALLE/EDICIÓN de Servicios.
    Campos alineados con SERVICIO_DETAIL_FIELDS de services.py.
    Aplica NormalizationMixin para sanitizar datos de entrada.
    """

    categoria_nombre = serializers.CharField(source="categoria.nombre", read_only=True)
    id = serializers.UUIDField(source="uuid", read_only=True)
    pk = serializers.IntegerField(source="id", read_only=True)
    categoria = UUIDOrPKRelatedField(
        queryset=CategoriaItem.objects.all(),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Servicio
        fields = [
            "id",
            "pk",
            "codigo",
            "nombre",
            "categoria",
            "categoria_nombre",
            "descripcion",
            "imagen",
            "precio_venta",
            "activo",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "pk", "created_at", "updated_at"]

    def validate(self, attrs):
        """WARNING: Zero Trust: Normalización estricta antes de persistir."""
        attrs = self.normalize_data(attrs)
        return attrs

    def validate_categoria(self, value):
        """
        WARNING: v2.60: Validación estricta - Asegurar que la categoría exista.
        Zero Trust: No confiar en el frontend.
        """
        if value is None:
            return value  # Permitir None (categoría opcional)

        if not CategoriaItem.objects.filter(pk=value.id).exists():
            raise ValidationError(f"La categoría con ID {value.id} no existe.")

        # Validar que la categoría sea aplicable a servicios
        if value.aplicacion not in [
            CategoriaItem.Aplicacion.SERVICIO,
            CategoriaItem.Aplicacion.TODO,
        ]:
            raise ValidationError(f"La categoría '{value.nombre}' no es aplicable a servicios.")

        return value


# ==============================================================================
# ACTIVOS FIJOS
# ==============================================================================
class ActivoFijoListSerializer(serializers.ModelSerializer):
    """
    WARNING: v2.60: Serializer optimizado para LISTAS (Tabulator Factory).
    Solo incluye campos estrictamente necesarios para la tabla del frontend.
    Campos alineados con ACTIVO_LIST_FIELDS de services.py.
    """

    categoria_nombre = serializers.CharField(source="categoria.nombre", read_only=True)
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    id = serializers.UUIDField(source="uuid", read_only=True)
    pk = serializers.IntegerField(source="id", read_only=True)

    class Meta:
        model = ActivoFijo
        fields = [
            "id",
            "pk",
            "codigo",
            "nombre",
            "categoria",
            "categoria_nombre",
            "fecha_adquisicion",
            "costo_adquisicion",
            "ubicacion",
            "responsable",
            "estado",
            "estado_display",
        ]
        read_only_fields = ["id", "pk", "categoria_nombre", "estado_display"]


class ActivoFijoDetailSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    WARNING: v2.60: Serializer completo para DETALLE/EDICIÓN de Activos Fijos.
    Campos alineados con ACTIVO_DETAIL_FIELDS de services.py.
    Aplica NormalizationMixin para sanitizar datos de entrada.
    """

    categoria_nombre = serializers.CharField(source="categoria.nombre", read_only=True)
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    id = serializers.UUIDField(source="uuid", read_only=True)
    pk = serializers.IntegerField(source="id", read_only=True)
    categoria = UUIDOrPKRelatedField(
        queryset=CategoriaItem.objects.all(),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = ActivoFijo
        fields = [
            "id",
            "pk",
            "codigo",
            "nombre",
            "categoria",
            "categoria_nombre",
            "marca",
            "modelo",
            "descripcion",
            "imagen",
            "ubicacion",
            "responsable",
            "fecha_adquisicion",
            "costo_adquisicion",
            "estado",
            "estado_display",
            "fecha_venta",
            "valor_venta",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "pk", "created_at", "updated_at"]

    # I-01: BAJA/VENDIDO son estados finales; solo se admite ajustar la descripcion y registrar los datos de la
    # venta, que el F-2593 necesita (plan DIAN 1.5).
    CAMPOS_EDITABLES_EN_ESTADO_FINAL = {"descripcion", "fecha_venta", "valor_venta"}

    def validate(self, attrs):
        """WARNING: Zero Trust: Normalización estricta antes de persistir."""
        attrs = self.normalize_data(attrs)
        if self.instance is not None and self.instance.estado in (
            ActivoFijo.Estado.BAJA,
            ActivoFijo.Estado.VENDIDO,
        ):
            cambios = {
                campo
                for campo, valor in attrs.items()
                if campo not in self.CAMPOS_EDITABLES_EN_ESTADO_FINAL
                and getattr(self.instance, campo, None) != valor
            }
            if cambios:
                raise serializers.ValidationError(
                    {
                        "estado": (
                            f"El activo esta {self.instance.estado}: solo se puede editar la "
                            f"descripcion (no {', '.join(sorted(cambios))})."
                        )
                    }
                )
        return attrs

    def validate_valor_venta(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("El valor de venta no puede ser negativo.")
        return value

    def validate_costo_adquisicion(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("El costo de adquisicion no puede ser negativo.")
        return value

    def validate_categoria(self, value):
        """
        WARNING: v2.60: Validación estricta - Asegurar que la categoría exista.
        Zero Trust: No confiar en el frontend.
        """
        if value is None:
            return value  # Permitir None (categoría opcional)

        if not CategoriaItem.objects.filter(pk=value.id).exists():
            raise ValidationError(f"La categoría con ID {value.id} no existe.")

        # Validar que la categoría sea aplicable a activos
        if value.aplicacion not in [CategoriaItem.Aplicacion.ACTIVO, CategoriaItem.Aplicacion.TODO]:
            raise ValidationError(f"La categoría '{value.nombre}' no es aplicable a activos fijos.")

        return value


# ==============================================================================
# MOVIMIENTOS INVENTARIO (KARDEX)
# ==============================================================================
class MovimientoInventarioListSerializer(serializers.ModelSerializer):
    """
    WARNING: v3.8.2: Serializer optimizado para LISTAS (Tabulator Factory).
    Soporta Productos y Activos Fijos con campos dinamicos item_tipo/item_nombre/item_codigo.
    """

    producto_nombre = serializers.CharField(
        source="producto.nombre", read_only=True, allow_null=True, default=None
    )
    producto_codigo = serializers.CharField(
        source="producto.codigo", read_only=True, allow_null=True, default=None
    )
    activo_fijo_nombre = serializers.CharField(
        source="activo_fijo.nombre", read_only=True, allow_null=True, default=None
    )
    activo_fijo_codigo = serializers.CharField(
        source="activo_fijo.codigo", read_only=True, allow_null=True, default=None
    )
    tipo_display = serializers.CharField(source="get_tipo_display", read_only=True)
    id = serializers.UUIDField(source="uuid", read_only=True)
    pk = serializers.IntegerField(source="id", read_only=True)
    item_tipo = serializers.SerializerMethodField()
    item_nombre = serializers.SerializerMethodField()
    item_codigo = serializers.SerializerMethodField()
    item_uuid = serializers.SerializerMethodField()

    # DT-SEDE-05: sede para KPIs por sede
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, allow_null=True)

    # INV-013: autor del registro manual (NULL en movimientos automaticos/historicos).
    creado_por_nombre = serializers.SerializerMethodField()

    class Meta:
        model = MovimientoInventario
        fields = [
            "id",
            "pk",
            "created_at",
            "fecha",
            "producto",
            "producto_codigo",
            "producto_nombre",
            "activo_fijo",
            "activo_fijo_codigo",
            "activo_fijo_nombre",
            "item_tipo",
            "item_nombre",
            "item_codigo",
            "item_uuid",
            "tipo",
            "tipo_display",
            "cantidad",
            "costo_unitario",
            "origen_referencia",
            "cliente_referencia",
            "observaciones",
            "factura_uuid",
            "factura_numero",
            "sede_nombre",  # DT-SEDE-05
            "creado_por_nombre",
        ]
        read_only_fields = [
            "id",
            "pk",
            "fecha",
            "producto_codigo",
            "producto_nombre",
            "activo_fijo_codigo",
            "activo_fijo_nombre",
            "item_tipo",
            "item_nombre",
            "item_codigo",
            "item_uuid",
            "tipo_display",
            "creado_por_nombre",
        ]

    def get_creado_por_nombre(self, obj) -> str | None:
        perfil = obj.creado_por
        if not perfil:
            return None
        user = perfil.user
        return f"{user.first_name} {user.last_name}".strip() or user.email

    def get_item_tipo(self, obj) -> str | None:
        if obj.producto_id:
            return "PRODUCTO"
        if obj.activo_fijo_id:
            return "ACTIVO_FIJO"
        return None

    def get_item_nombre(self, obj) -> str | None:
        if obj.producto_id and obj.producto:
            return obj.producto.nombre
        if obj.activo_fijo_id and obj.activo_fijo:
            return obj.activo_fijo.nombre
        return None

    def get_item_codigo(self, obj) -> str | None:
        if obj.producto_id and obj.producto:
            return obj.producto.codigo
        if obj.activo_fijo_id and obj.activo_fijo:
            return obj.activo_fijo.codigo
        return None

    def get_item_uuid(self, obj) -> str | None:
        if obj.producto_id and obj.producto:
            return str(obj.producto.uuid)
        if obj.activo_fijo_id and obj.activo_fijo:
            return str(obj.activo_fijo.uuid)
        return None


class MovimientoInventarioDetailSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    WARNING: v3.8.0: Serializer unificado para Productos y Activos Fijos (Kardex).
    Campos alineados con MOVIMIENTO_DETAIL_FIELDS de services.py.
    Soporta routing dinámico según categoría de origen.
    WARNING: IMPORTANTE: Los movimientos NO se pueden editar/eliminar (integridad del Kardex).
    """

    producto_nombre = serializers.CharField(
        source="producto.nombre", read_only=True, allow_null=True
    )
    producto_codigo = serializers.CharField(
        source="producto.codigo", read_only=True, allow_null=True
    )
    activo_fijo_nombre = serializers.CharField(
        source="activo_fijo.nombre", read_only=True, allow_null=True
    )
    activo_fijo_codigo = serializers.CharField(
        source="activo_fijo.codigo", read_only=True, allow_null=True
    )
    tipo_display = serializers.CharField(source="get_tipo_display", read_only=True)
    id = serializers.UUIDField(source="uuid", read_only=True)
    pk = serializers.IntegerField(source="id", read_only=True)
    producto = UUIDOrPKRelatedField(
        queryset=Producto.objects.all(), required=False, allow_null=True
    )
    activo_fijo = UUIDOrPKRelatedField(
        queryset=ActivoFijo.objects.all(), required=False, allow_null=True
    )

    # DT-SEDE-05: sede para KPIs por sede
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, allow_null=True)

    # INV-013: autor del registro manual (NULL en movimientos automaticos/historicos).
    creado_por_nombre = serializers.SerializerMethodField()

    class Meta:
        model = MovimientoInventario
        fields = [
            "id",
            "pk",
            "producto",
            "producto_codigo",
            "producto_nombre",
            "activo_fijo",
            "activo_fijo_codigo",
            "activo_fijo_nombre",
            "tipo",
            "tipo_display",
            "cantidad",
            "costo_unitario",
            "origen_referencia",
            "cliente_referencia",
            "observaciones",
            "created_at",
            "updated_at",
            "factura_uuid",
            "factura_numero",
            "sede_nombre",  # DT-SEDE-05
            "plantilla_snapshot",
            "creado_por_nombre",
        ]
        read_only_fields = [
            "id",
            "pk",
            "created_at",
            "updated_at",
            "sede_nombre",
            "plantilla_snapshot",
            "creado_por_nombre",
        ]

    def get_creado_por_nombre(self, obj) -> str | None:
        perfil = obj.creado_por
        if not perfil:
            return None
        user = perfil.user
        return f"{user.first_name} {user.last_name}".strip() or user.email

    def validate(self, attrs):
        """WARNING: v3.8.0: Validar exactly-one de producto/activo_fijo.
        En PATCH parcial se omite la validación si ninguno de los dos está en el payload.
        """
        cantidad = attrs.get(
            "cantidad"
        )  # el normalizador la redondea a 2 decimales; el campo es de 3
        attrs = self.normalize_data(attrs)
        if cantidad is not None:
            attrs["cantidad"] = cantidad

        producto = attrs.get("producto")
        activo_fijo = attrs.get("activo_fijo")

        # En modo parcial (PATCH) solo validar si al menos uno viene en el payload
        ambos_ausentes = "producto" not in attrs and "activo_fijo" not in attrs
        if self.partial and ambos_ausentes:
            return attrs

        if not producto and not activo_fijo:
            raise ValidationError("Debe seleccionar un Producto o un Activo Fijo.")
        if producto and activo_fijo:
            raise ValidationError("No puede seleccionar simultáneamente Producto y Activo Fijo.")

        return attrs

    def validate_cantidad(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("La cantidad debe ser mayor a cero.")
        return value

    def validate_costo_unitario(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("El costo unitario no puede ser negativo.")
        return value

    def validate_producto(self, value):
        """WARNING: v3.8.0: Validación estricta del Producto."""
        if value is None:
            return value

        if not Producto.objects.filter(pk=value.id).exists():
            raise ValidationError(f"El producto con ID {value.id} no existe.")

        return value

    def validate_activo_fijo(self, value):
        """WARNING: v3.8.0: Validación estricta del Activo Fijo."""
        if value is None:
            return value

        if not ActivoFijo.objects.filter(pk=value.id).exists():
            raise ValidationError(f"El activo fijo con ID {value.id} no existe.")

        return value


# ==============================================================================
# HISTORIAL SERVICIOS
# ==============================================================================
class HistorialServicioDetailSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    WARNING: v2.60: Serializer completo para DETALLE/CREACIÓN de Historial de Servicios.
    Aplica NormalizationMixin para sanitizar datos de entrada.
    """

    servicio_nombre = serializers.CharField(source="servicio.nombre", read_only=True)
    id = serializers.UUIDField(source="uuid", read_only=True)
    pk = serializers.IntegerField(source="id", read_only=True)
    servicio = UUIDOrPKRelatedField(queryset=Servicio.objects.all())
    proyecto_uuid = serializers.UUIDField(read_only=True, allow_null=True)
    proyecto_nombre = serializers.CharField(read_only=True, allow_null=True)

    class Meta:
        model = HistorialServicio
        fields = [
            "id",
            "pk",
            "servicio",
            "servicio_nombre",
            "fecha_registro",
            "cantidad",
            "valor_cobrado",
            "origen_referencia",
            "cliente_referencia",
            "observaciones",
            "created_at",
            "updated_at",
            "proyecto_uuid",
            "proyecto_nombre",
        ]
        read_only_fields = [
            "id",
            "pk",
            "created_at",
            "updated_at",
            "proyecto_uuid",
            "proyecto_nombre",
        ]

    def validate(self, attrs):
        """WARNING: Zero Trust: Normalización estricta antes de persistir."""
        attrs = self.normalize_data(attrs)
        return attrs

    def validate_cantidad(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("La cantidad debe ser mayor a cero.")
        return value

    def validate_valor_cobrado(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("El valor cobrado no puede ser negativo.")
        return value

    def validate_servicio(self, value):
        """
        WARNING: v2.60: Validación estricta - Asegurar que el servicio exista.
        Zero Trust: No confiar en el frontend.
        """
        if value is None:
            raise ValidationError("El servicio es requerido.")

        if not Servicio.objects.filter(pk=value.id).exists():
            raise ValidationError(f"El servicio con ID {value.id} no existe.")

        return value


# ==============================================================================
# INGESTA MASIVA
# ==============================================================================
class ProductoCargaMasivaItemSerializer(serializers.Serializer):
    """DTO de producto para carga masiva idempotente."""

    codigo = serializers.CharField(max_length=64)
    nombre = serializers.CharField(max_length=200)
    # Sin default: lo que no viene no se toca al reingestar un producto existente.
    categoria = serializers.CharField(max_length=100, required=False, allow_blank=True)
    descripcion = serializers.CharField(required=False, allow_blank=True)
    unidad = serializers.CharField(max_length=16, required=False, allow_blank=True)
    precio_venta = serializers.DecimalField(
        max_digits=14, decimal_places=2, required=False, min_value=0
    )
    costo_promedio = serializers.DecimalField(
        max_digits=14, decimal_places=2, required=False, min_value=0
    )
    stock_actual = serializers.DecimalField(
        max_digits=14, decimal_places=3, required=False, min_value=0
    )

    def validate_codigo(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("El codigo es obligatorio.")
        return value

    def validate_nombre(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("El nombre es obligatorio.")
        return value


class CargaMasivaInventarioSerializer(serializers.Serializer):
    """Payload de carga masiva de productos."""

    items = ProductoCargaMasivaItemSerializer(many=True)

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError("Debe enviar al menos un item.")
        return value


# ==============================================================================
# TIMELINE UNIFICADO — Ledger Universal (v3.9.0)
# ==============================================================================


class MovimientoUnificadoListSerializer(serializers.Serializer):
    """
    Read-only serializer para el Ledger Universal.
    Proyecta DTOs unificados de MovimientoInventario + HistorialServicio.
    """

    uuid = serializers.CharField(read_only=True)
    documento_id = serializers.IntegerField(read_only=True)
    modelo_origen = serializers.CharField(read_only=True)
    fecha = serializers.CharField(read_only=True)
    modulo_origen = serializers.ChoiceField(
        choices=["PRODUCTO", "ACTIVO_FIJO", "SERVICIO"], read_only=True
    )
    item_uuid = serializers.CharField(read_only=True)
    item_codigo = serializers.CharField(read_only=True)
    item_nombre = serializers.CharField(read_only=True)
    tipo_accion = serializers.CharField(read_only=True)
    tipo_accion_display = serializers.CharField(read_only=True)
    cantidad = serializers.CharField(read_only=True)
    valor_costo = serializers.CharField(read_only=True)
    referencia = serializers.CharField(read_only=True)
    observaciones = serializers.CharField(read_only=True)
    proyecto_uuid = serializers.CharField(read_only=True, default="")
    proyecto_nombre = serializers.CharField(read_only=True, default="")


# ==============================================================================
# ALIASES PARA COMPATIBILIDAD (v2.60)
# ==============================================================================
# WARNING: v2.60: Mantener aliases para compatibilidad con codigo existente
# Los ViewSets deben usar los nombres Detail/List explicitos
CategoriaItemSerializer = CategoriaItemDetailSerializer
ProductoSerializer = ProductoDetailSerializer
ServicioSerializer = ServicioDetailSerializer
ActivoFijoSerializer = ActivoFijoDetailSerializer
MovimientoInventarioSerializer = MovimientoInventarioDetailSerializer
HistorialServicioSerializer = HistorialServicioDetailSerializer


# ==============================================================================
# TRASLADO ENTRE SEDES (F21)
# ==============================================================================
class TrasladoInventarioListSerializer(serializers.ModelSerializer):
    """Serializer aplanado para listado de Traslados de Inventario."""

    producto_nombre = serializers.CharField(source="producto.nombre", read_only=True)
    producto_codigo = serializers.CharField(source="producto.codigo", read_only=True)
    sede_origen_nombre = serializers.CharField(source="sede_origen.nombre", read_only=True)
    sede_destino_nombre = serializers.CharField(source="sede_destino.nombre", read_only=True)
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)

    class Meta:
        model = TrasladoInventario
        fields = (
            "id",
            "uuid",
            "producto",
            "producto_codigo",
            "producto_nombre",
            "cantidad",
            "sede_origen",
            "sede_origen_nombre",
            "sede_destino",
            "sede_destino_nombre",
            "estado",
            "estado_display",
            "motivo",
            "fecha_solicitud",
            "fecha_aprobacion",
            "fecha_envio",
            "fecha_recepcion",
            "created_at",
        )
        read_only_fields = fields


class TrasladoInventarioDetailSerializer(TrasladoInventarioListSerializer):
    area_origen_nombre = serializers.CharField(
        source="area_origen.nombre", read_only=True, default=""
    )
    area_destino_nombre = serializers.CharField(
        source="area_destino.nombre", read_only=True, default=""
    )

    class Meta(TrasladoInventarioListSerializer.Meta):
        fields = TrasladoInventarioListSerializer.Meta.fields + (
            "area_origen",
            "area_origen_nombre",
            "area_destino",
            "area_destino_nombre",
            "usuario_solicita",
            "usuario_aprueba",
            "usuario_recibe",
        )
        read_only_fields = fields


class TrasladoInventarioCreateSerializer(serializers.ModelSerializer):
    """Serializer de escritura: crea un TrasladoInventario en SOLICITADO."""

    producto = UUIDOrPKRelatedField(queryset=Producto.objects.all())
    sede_origen = UUIDOrPKRelatedField(queryset=Sede.objects.all())
    sede_destino = UUIDOrPKRelatedField(queryset=Sede.objects.all())
    area_origen = UUIDOrPKRelatedField(queryset=Area.objects.all(), required=False, allow_null=True)
    area_destino = UUIDOrPKRelatedField(
        queryset=Area.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = TrasladoInventario
        fields = (
            "producto",
            "cantidad",
            "sede_origen",
            "sede_destino",
            "area_origen",
            "area_destino",
            "motivo",
        )

    def validate_cantidad(self, value):
        if value <= 0:
            raise serializers.ValidationError("La cantidad a trasladar debe ser mayor a cero.")
        return value

    def validate(self, attrs):
        if (
            attrs.get("sede_origen")
            and attrs.get("sede_destino")
            and attrs["sede_origen"] == attrs["sede_destino"]
        ):
            raise serializers.ValidationError(
                {"sede_destino": "La sede de destino debe ser distinta de la sede de origen."}
            )
        return attrs
