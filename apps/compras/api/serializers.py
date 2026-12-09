from decimal import Decimal

from rest_framework import serializers

from apps.compras.models import (
    ItemOrdenCompra,
    OrdenCompra,
    PlantillaOrdenCompra,
    RecepcionCompra,
    RecepcionCompraItem,
)
from apps.compras.requisiciones.models import RequisicionCompra
from apps.compras.services.control_costos_service import ControlCostosService
from apps.compras.services.plantilla_parametros import ReglasCompra, validar_parametros
from apps.cotizaciones.models import Cotizacion
from apps.empresa.models import Area
from apps.facturas.models import Factura
from apps.gastos.models import DocumentoSoporte
from apps.proveedores.models import Proveedor
from apps.proyectos.models import Proyecto


class UUIDOrPKRelatedField(serializers.PrimaryKeyRelatedField):
    """
    Campo relacionado que acepta UUID publico o ID interno de Django.
    Garantiza compatibilidad con interfaces FSD y Zero Trust.
    """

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


class PlantillaOrdenCompraSerializer(serializers.ModelSerializer):
    """
    Serializer para Plantilla de Orden de Compra.
    """

    class Meta:
        model = PlantillaOrdenCompra
        fields = (
            "id",
            "uuid",
            "tipo_documento",
            "nombre",
            "prefijo",
            "rango_desde",
            "rango_hasta",
            "consecutivo_actual",
            "vigente",
            "descripcion",
            "sufijo",
            "relleno_ceros",
            "por_defecto",
            "parametros",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "uuid", "created_at", "updated_at")
        # La unicidad de la plantilla por defecto (UniqueConstraint condicional) la resuelve el
        # servicio; el validador automatico de DRF exigiria tipo_documento y por_defecto en un PATCH.
        validators = []

    def to_representation(self, instance):
        datos = super().to_representation(instance)
        datos["parametros"] = ReglasCompra(instance.parametros).datos
        datos["numero_ejemplo"] = instance.formar_numero()
        return datos

    def validate_parametros(self, value):
        return validar_parametros(value)


class ItemOrdenCompraSerializer(serializers.ModelSerializer):
    """
    Serializer para el detalle de items de la Orden de Compra.

    `uuid` es opcional en escritura (Fase 6, PLAN_OPTIMIZACION_COMPRAS...):
    al editar una Orden, el frontend lo envia solo para filas que ya
    existian, permitiendo a OrdenCompraCRUDService.actualizar_orden()
    sincronizar por diferencia (UPDATE/INSERT/DELETE) en vez de reemplazar
    toda la coleccion. Sigue sin ser escribible para crear un item con un
    uuid elegido por el cliente: sin match en la Orden, simplemente se trata
    como item nuevo e ignora el valor recibido (el modelo genera el suyo).
    """

    uuid = serializers.UUIDField(required=False)
    # Linea de la solicitud de compra de la que sale este item: define cuanto consume cada solicitud de compra de
    # una orden que consolida varias (ver RequisicionConsumoService).
    requisicion_item_uuid = serializers.UUIDField(required=False, allow_null=True)

    class Meta:
        model = ItemOrdenCompra
        fields = (
            "id",
            "uuid",
            "descripcion",
            "item_inventario_uuid",
            "requisicion_item_uuid",
            "cantidad",
            "valor_unitario",
            "costo_real_unitario",
            "porcentaje_iva",
            "valor_iva",
            "subtotal",
            "total",
        )
        read_only_fields = ("id", "valor_iva", "subtotal", "total")


class OrdenCompraListSerializer(serializers.ModelSerializer):
    """
    Serializer aplanado para renderizado en grillas (Tabulator) y listado general.
    """

    proveedor_nombre = serializers.CharField(source="proveedor.razon_social", read_only=True)
    proveedor_nit = serializers.CharField(source="proveedor.numero_documento", read_only=True)
    proyecto_nombre = serializers.CharField(source="proyecto.nombre", read_only=True, default="")
    documento_soporte_numero = serializers.SerializerMethodField()
    plantilla_nombre = serializers.CharField(source="plantilla.nombre", read_only=True, default="")
    # [OSF Fase F5] antes invisible: un listado puede traer ordenes de
    # multiples sedes/areas a la vez (ver OrdenCompraSelector.get_list),
    # sin esto no habia forma de distinguir de donde era cada fila.
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, default="")
    area_nombre = serializers.CharField(source="area.nombre", read_only=True, default="")
    requisiciones_origen = serializers.SerializerMethodField()

    def get_documento_soporte_numero(self, obj) -> str:
        if obj.documento_soporte:
            return obj.documento_soporte.numero_documento_proveedor or ""
        return ""

    def get_requisiciones_origen(self, obj) -> str:
        """Numeros de las solicitudes de compra que dieron origen a la orden (una orden puede tener varias)."""
        return ", ".join(
            v.requisicion.numero_documento
            for v in obj.requisiciones_vinculadas.all()
            if v.requisicion.numero_documento
        )

    class Meta:
        model = OrdenCompra
        fields = (
            "id",
            "uuid",
            "consecutivo",
            "numero_documento",
            "fecha",
            "fecha_entrega",
            "estado",
            "subtotal",
            "descuento",
            "impuestos",
            "retefuente",
            "reteica",
            "reteiva",
            "total",
            "total_a_pagar",
            "proveedor_nombre",
            "proveedor_nit",
            "proyecto_nombre",
            "documento_soporte_numero",
            "plantilla_nombre",
            "sede_nombre",
            "area_nombre",
            "requisiciones_origen",
        )
        read_only_fields = fields


class OrdenCompraRequisicionSerializer(serializers.Serializer):
    """Lectura de una fila del N:N OrdenCompra<->RequisicionCompra (ver
    apps.compras.models.OrdenCompraRequisicion)."""

    requisicion_uuid = serializers.CharField(source="requisicion.uuid", read_only=True)
    requisicion_numero = serializers.CharField(
        source="requisicion.numero_documento", read_only=True
    )
    monto_asignado = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)


class OrdenCompraDetailSerializer(serializers.ModelSerializer):
    """
    Serializer detallado que incluye la lista de items.
    """

    items = ItemOrdenCompraSerializer(many=True, read_only=True)
    proveedor_nombre = serializers.CharField(source="proveedor.razon_social", read_only=True)
    proveedor_nit = serializers.CharField(source="proveedor.numero_documento", read_only=True)
    proyecto_nombre = serializers.CharField(source="proyecto.nombre", read_only=True, default="")
    documento_soporte_numero = serializers.SerializerMethodField()
    plantilla_nombre = serializers.CharField(source="plantilla.nombre", read_only=True, default="")
    plantilla_uuid = serializers.CharField(source="plantilla.uuid", read_only=True, default="")
    # [OSF Fase F5] ver nota en OrdenCompraListSerializer.
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, default="")
    area_nombre = serializers.CharField(source="area.nombre", read_only=True, default="")
    # FACTURAS-UI-CRONO-01: vinculacion manual a una Factura ya persistida.
    factura_uuid = serializers.CharField(
        source="factura_asociada.uuid", read_only=True, default=None
    )
    factura_numero = serializers.CharField(
        source="factura_asociada.numero", read_only=True, default=""
    )
    # Auditoria 2026-11-01: estado de pago de la Factura vinculada, para la tarjeta de Pagos
    # editable del detalle (Compras es la unica duena de este proceso para naturaleza COMPRA).
    factura_estado_pago = serializers.CharField(
        source="factura_asociada.estado_pago", read_only=True, default=None
    )
    factura_valor_pagado = serializers.DecimalField(
        source="factura_asociada.valor_pagado",
        read_only=True,
        default=None,
        max_digits=15,
        decimal_places=2,
    )
    factura_saldo = serializers.DecimalField(
        source="factura_asociada.saldo",
        read_only=True,
        default=None,
        max_digits=15,
        decimal_places=2,
    )
    # N:N (2026-09-26) -- ver nota en OrdenCompraCreateUpdateSerializer.
    requisiciones_vinculadas = OrdenCompraRequisicionSerializer(many=True, read_only=True)

    cotizacion = serializers.UUIDField(source="cotizacion.uuid", read_only=True, default=None)
    cotizacion_numero = serializers.CharField(
        source="cotizacion.numero_cotizacion", read_only=True, default=""
    )
    factura_venta = serializers.UUIDField(source="factura_venta.uuid", read_only=True, default=None)
    factura_venta_numero = serializers.CharField(
        source="factura_venta.numero", read_only=True, default=""
    )
    tiene_cotizacion_proveedor = serializers.SerializerMethodField()
    diferencia_costo_proveedor = serializers.SerializerMethodField()

    control_costos = serializers.SerializerMethodField()

    def get_control_costos(self, obj) -> dict:
        resultado = ControlCostosService.evaluar(obj)
        return {
            **resultado,
            "controles": [
                {k: (v if isinstance(v, str) else str(v)) for k, v in c.items()}
                for c in resultado["controles"]
            ],
        }

    def get_tiene_cotizacion_proveedor(self, obj) -> bool:
        return bool(obj.cotizacion_proveedor_pdf)

    def get_diferencia_costo_proveedor(self, obj) -> str | None:
        """Costo real menos total de la orden: positivo = cuesta mas de lo ordenado."""
        if obj.costo_real_proveedor is None:
            return None
        return str(obj.costo_real_proveedor - obj.total)

    def get_documento_soporte_numero(self, obj) -> str:
        if obj.documento_soporte:
            return obj.documento_soporte.numero_documento_proveedor or ""
        return ""

    class Meta:
        model = OrdenCompra
        fields = (
            "id",
            "uuid",
            "consecutivo",
            "numero_documento",
            "fecha",
            "fecha_entrega",
            "estado",
            "subtotal",
            "descuento",
            "impuestos",
            "retefuente",
            "reteica",
            "reteiva",
            "total",
            "total_a_pagar",
            "observaciones",
            "proveedor",
            "proveedor_nombre",
            "proveedor_nit",
            "proyecto",
            "proyecto_nombre",
            "documento_soporte",
            "documento_soporte_numero",
            "plantilla_nombre",
            "plantilla_uuid",
            "plantilla_snapshot",
            "sede_nombre",
            "area_nombre",
            "factura_uuid",
            "factura_numero",
            "factura_estado_pago",
            "factura_valor_pagado",
            "factura_saldo",
            "requisiciones_vinculadas",
            "cotizacion",
            "cotizacion_numero",
            "factura_venta",
            "factura_venta_numero",
            "tiene_cotizacion_proveedor",
            "costo_real_proveedor",
            "observacion_costo_proveedor",
            "diferencia_costo_proveedor",
            "nota_sobrecosto",
            "control_costos",
            "items",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class AsociarRequisicionesSerializer(serializers.Serializer):
    requisiciones = serializers.ListField(
        child=serializers.UUIDField(), allow_empty=False, max_length=50
    )


class CostoLineaSerializer(serializers.Serializer):
    item_uuid = serializers.UUIDField()
    costo_unitario = serializers.DecimalField(
        max_digits=15, decimal_places=2, min_value=Decimal("0"), allow_null=True
    )


class CotizacionProveedorSerializer(serializers.Serializer):
    """Cotizacion del proveedor (PDF) y costo real: datos de comparacion de una orden."""

    archivo = serializers.FileField(required=False)
    costo_real = serializers.DecimalField(
        max_digits=15, decimal_places=2, min_value=Decimal("0"), required=False, allow_null=True
    )
    observacion = serializers.CharField(required=False, allow_blank=True, max_length=2000)
    costos = CostoLineaSerializer(many=True, required=False)


class OrdenCompraCreateUpdateSerializer(serializers.ModelSerializer):
    """
    Serializer de escritura para la creacion y actualizacion de Ordenes de Compra.
    """

    plantilla = UUIDOrPKRelatedField(queryset=PlantillaOrdenCompra.objects.all(), required=True)
    proveedor = UUIDOrPKRelatedField(queryset=Proveedor.objects.all())
    proyecto = UUIDOrPKRelatedField(
        queryset=Proyecto.objects.all(), required=False, allow_null=True
    )
    documento_soporte = UUIDOrPKRelatedField(
        queryset=DocumentoSoporte.objects.all(), required=False, allow_null=True
    )
    # N:N (PLAN_CENTRO_APROBACIONES_DASHBOARD_COMPRAS.md #3), reemplaza el FK
    # unico + escape `es_excepcional` que existieron brevemente el
    # 2026-09-26: toda Orden de Compra nueva DEBE llevar >= 1 Solicitud de Compra,
    # sin excepcion posible ("no debe seguir funcionando para nuevas OC").
    # `allow_empty=False` refuerza a nivel de serializer lo que
    # OrdenCompraBusinessService.crear_orden_compra() ya valida (defensa en
    # profundidad, nunca la unica linea de defensa).
    requisiciones = UUIDOrPKRelatedField(
        queryset=RequisicionCompra.objects.all(),
        many=True,
        required=True,
        allow_empty=False,
    )
    # [OSF Fase F5] Hallazgo real: este campo faltaba por completo aqui -
    # OrdenCompraBusinessService.crear_orden_compra() ya tenia logica DSV
    # completa para 'area' (opcional), pero como el serializer nunca lo
    # declaraba, DRF lo descartaba de validated_data antes de llegar al
    # business service - Area era, en la practica, IMPOSIBLE de asignar via
    # la API pese a que el modelo/service la soportan.
    area = UUIDOrPKRelatedField(queryset=Area.objects.all(), required=False, allow_null=True)
    items = ItemOrdenCompraSerializer(many=True, required=True)
    cotizacion = UUIDOrPKRelatedField(
        queryset=Cotizacion.objects.all(), required=False, allow_null=True
    )
    factura_venta = UUIDOrPKRelatedField(
        queryset=Factura.objects.filter(naturaleza=Factura.Naturaleza.VENTA),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = OrdenCompra
        fields = (
            "nota_sobrecosto",
            "cotizacion",
            "factura_venta",
            "plantilla",
            "proveedor",
            "proyecto",
            "area",
            "documento_soporte",
            "requisiciones",
            "descuento",
            "fecha",
            "fecha_entrega",
            "estado",
            "observaciones",
            "items",
        )
        # BUG (2026-09-12, hallazgo CO-3): 'estado' era escribible tanto en
        # create como en update sin pasar por TRANSICIONES_VALIDAS -- un
        # POST/PATCH directo con estado="APROBADA" saltaba
        # _sincronizar_cuenta_por_pagar() (solo se dispara desde
        # cambiar_estado_orden_compra()), permitiendo una orden "aprobada"
        # sin Cuenta por Pagar generada. El modelo ya tiene
        # default='BORRADOR' (models.py:206), asi que marcarlo read-only no
        # cambia el comportamiento de creacion normal. Los cambios de estado
        # deben ir exclusivamente por POST .../cambiar-estado/.
        read_only_fields = ("estado",)

    def validate(self, attrs):
        fecha = attrs.get("fecha")
        fecha_entrega = attrs.get("fecha_entrega")
        if fecha and fecha_entrega and fecha_entrega < fecha:
            raise serializers.ValidationError(
                {
                    "fecha_entrega": "La fecha de entrega no puede ser anterior a la fecha de emision."
                }
            )
        return attrs

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError(
                "Debe proporcionar al menos un item para la orden de compra."
            )
        return value


class RecepcionCompraItemSerializer(serializers.ModelSerializer):
    """Linea de recepcion (F21) — referencia al ItemOrdenCompra que se esta recibiendo."""

    item_orden_compra = UUIDOrPKRelatedField(queryset=ItemOrdenCompra.objects.all())

    class Meta:
        model = RecepcionCompraItem
        fields = ("id", "uuid", "item_orden_compra", "cantidad_recibida", "observaciones")
        read_only_fields = ("id", "uuid")


class RecepcionCompraListSerializer(serializers.ModelSerializer):
    """Serializer aplanado para listado de Recepciones de Compra (F21)."""

    orden_compra_uuid = serializers.CharField(source="orden_compra.uuid", read_only=True)
    orden_compra_numero = serializers.CharField(
        source="orden_compra.numero_documento", read_only=True, default=""
    )
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, default="")
    area_nombre = serializers.CharField(source="area.nombre", read_only=True, default="")
    usuario_nombre = serializers.SerializerMethodField()

    def get_usuario_nombre(self, obj) -> str:
        return str(obj.usuario) if obj.usuario_id else ""

    class Meta:
        model = RecepcionCompra
        fields = (
            "id",
            "uuid",
            "fecha",
            "estado",
            "observaciones",
            "orden_compra_uuid",
            "orden_compra_numero",
            "sede_nombre",
            "area_nombre",
            "usuario_nombre",
            "created_at",
        )
        read_only_fields = fields


class RecepcionCompraDetailSerializer(RecepcionCompraListSerializer):
    """Serializer detallado que incluye las lineas de recepcion."""

    items = RecepcionCompraItemSerializer(many=True, read_only=True)

    class Meta(RecepcionCompraListSerializer.Meta):
        fields = RecepcionCompraListSerializer.Meta.fields + ("items", "updated_at")


class RecepcionCompraCreateSerializer(serializers.ModelSerializer):
    """Serializer de escritura para crear una Recepcion de Compra en BORRADOR."""

    orden_compra = UUIDOrPKRelatedField(queryset=OrdenCompra.objects.all())
    items = RecepcionCompraItemSerializer(many=True, required=True)

    class Meta:
        model = RecepcionCompra
        fields = ("orden_compra", "fecha", "observaciones", "items")

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError("Debe indicar al menos un item recibido.")
        return value
