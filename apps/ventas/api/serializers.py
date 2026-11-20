import datetime

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.ventas.models import ItemVenta, ResolucionFacturacion, Venta


class ResolucionFacturacionSerializer(serializers.ModelSerializer):
    numero_formado = serializers.SerializerMethodField()
    tipo_display = serializers.CharField(source="get_tipo_display", read_only=True)
    agotada = serializers.SerializerMethodField()

    class Meta:
        model = ResolucionFacturacion
        fields = (
            "id",
            "uuid",
            "numero_resolucion",
            "prefijo",
            "tipo",
            "tipo_display",
            "fecha_resolucion",
            "fecha_desde",
            "fecha_hasta",
            "rango_desde",
            "rango_hasta",
            "consecutivo_actual",
            "vigente",
            "numero_formado",
            "agotada",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "uuid",
            "consecutivo_actual",
            "numero_formado",
            "agotada",
            "tipo_display",
            "created_at",
            "updated_at",
        )

    def get_numero_formado(self, obj) -> str:
        return obj.formar_numero()

    def get_agotada(self, obj) -> bool:
        return not obj.esta_en_rango()


class ItemVentaSerializer(serializers.ModelSerializer):
    class Meta:
        model = ItemVenta
        fields = (
            "id",
            "descripcion",
            "cantidad",
            "precio_unitario",
            "porcentaje_iva",
            "subtotal",
            "producto_id",
            "servicio_id",
        )
        read_only_fields = ("id", "subtotal")


class VentaListSerializer(serializers.ModelSerializer):
    cliente_nombre = serializers.CharField(
        source="cliente.razon_social",
        read_only=True,
        default="",
    )
    cliente_documento = serializers.CharField(
        source="cliente.numero_documento",
        read_only=True,
        default="",
    )
    factura_numero = serializers.SerializerMethodField()
    factura_uuid = serializers.SerializerMethodField()
    estado_pago = serializers.SerializerMethodField()
    resolucion_prefijo = serializers.SerializerMethodField()
    total_retenciones = serializers.SerializerMethodField()
    total_a_cobrar = serializers.SerializerMethodField()

    def _retenido(self, obj):
        """Retenciones de la pagina completa en UNA consulta (sin N+1 por fila)."""
        from decimal import Decimal

        cache = self.root.__dict__.setdefault("_cache_retenido_listado", {})
        if obj.id not in cache:
            from apps.contabilidad.services.retenciones_service import RetencionesService

            padre = self.parent
            filas = list(padre.instance) if padre is not None and hasattr(padre, "child") else [obj]
            por_doc = RetencionesService.totales_retenciones_por_documentos(
                "ventas", "Venta", [f.id for f in filas]
            )
            for f in filas:
                cache[f.id] = sum(por_doc.get(f.id, {}).values(), Decimal("0.00"))
        return cache[obj.id]

    def get_total_retenciones(self, obj) -> str:
        return str(self._retenido(obj))

    def get_total_a_cobrar(self, obj) -> str:
        return str(obj.total_neto - self._retenido(obj))

    class Meta:
        model = Venta
        fields = (
            "id",
            "uuid",
            "fecha_emision",
            "fecha_vencimiento",
            "estado",
            "subtotal",
            "impuestos",
            "total_neto",
            "aplica_aiu",
            "porcentaje_aiu_admin",
            "porcentaje_aiu_imprevistos",
            "porcentaje_aiu_utilidad",
            "total_retenciones",
            "total_a_cobrar",
            "numero_factura",
            "cliente_id",
            "cliente_nombre",
            "cliente_documento",
            "proyecto_id",
            "resolucion_id",
            "resolucion_prefijo",
            "factura_asociada_id",
            "factura_numero",
            "factura_uuid",
            "estado_pago",
            "created_at",
        )
        read_only_fields = fields

    def get_factura_numero(self, obj) -> str | None:
        if obj.factura_asociada_id and obj.factura_asociada:
            return obj.factura_asociada.numero
        return obj.numero_factura

    def get_factura_uuid(self, obj) -> str | None:
        if obj.factura_asociada_id and obj.factura_asociada:
            return str(obj.factura_asociada.uuid)
        return None

    def get_estado_pago(self, obj) -> str | None:
        """Gestion Manual: SSoT es Factura.estado_pago -- Venta solo lee."""
        if obj.factura_asociada_id and obj.factura_asociada:
            return obj.factura_asociada.estado_pago
        return None

    def get_resolucion_prefijo(self, obj) -> str | None:
        if obj.resolucion_id and obj.resolucion:
            return obj.resolucion.prefijo or obj.resolucion.numero_resolucion
        return None


class VentaDetailSerializer(serializers.ModelSerializer):
    cliente_nombre = serializers.CharField(
        source="cliente.razon_social",
        read_only=True,
        default="",
    )
    cliente_documento = serializers.CharField(
        source="cliente.numero_documento",
        read_only=True,
        default="",
    )
    proyecto_nombre = serializers.CharField(
        source="proyecto.nombre",
        read_only=True,
        default="",
    )
    resolucion_numero = serializers.SerializerMethodField()
    resolucion_prefijo = serializers.SerializerMethodField()
    factura_numero = serializers.SerializerMethodField()
    factura_uuid = serializers.SerializerMethodField()
    factura_estado = serializers.SerializerMethodField()
    factura_cufe = serializers.SerializerMethodField()
    estado_pago = serializers.SerializerMethodField()
    valor_pagado = serializers.SerializerMethodField()
    saldo = serializers.SerializerMethodField()
    forma_pago = serializers.SerializerMethodField()
    medio_pago_codigo = serializers.SerializerMethodField()
    payment_due_date = serializers.SerializerMethodField()
    fecha_pago = serializers.SerializerMethodField()
    retefuente = serializers.SerializerMethodField()
    reteica = serializers.SerializerMethodField()
    reteiva = serializers.SerializerMethodField()
    total_retenciones = serializers.SerializerMethodField()
    total_a_cobrar = serializers.SerializerMethodField()
    items = ItemVentaSerializer(many=True, read_only=True)
    plantilla = serializers.SerializerMethodField()

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_plantilla(self, obj):
        return (obj.plantilla_snapshot or {}).get("uuid")

    def _retenciones(self, obj) -> dict:
        """Montos retenidos segun la configuracion del cliente (una consulta por venta)."""
        from apps.ventas.services.retenciones import VentaRetencionesService

        cache = self.__dict__.setdefault("_cache_retenciones", {})
        if obj.pk not in cache:
            cache[obj.pk] = VentaRetencionesService.totales(obj)
        return cache[obj.pk]

    def get_retefuente(self, obj) -> str:
        return str(self._retenciones(obj)["retefuente"])

    def get_reteica(self, obj) -> str:
        return str(self._retenciones(obj)["reteica"])

    def get_reteiva(self, obj) -> str:
        return str(self._retenciones(obj)["reteiva"])

    def get_total_retenciones(self, obj) -> str:
        return str(self._retenciones(obj)["total_retenciones"])

    def get_total_a_cobrar(self, obj) -> str:
        return str(self._retenciones(obj)["total_a_cobrar"])

    class Meta:
        model = Venta
        fields = (
            "id",
            "uuid",
            "fecha_emision",
            "fecha_vencimiento",
            "estado",
            "subtotal",
            "impuestos",
            "total_neto",
            "aplica_aiu",
            "porcentaje_aiu_admin",
            "porcentaje_aiu_imprevistos",
            "porcentaje_aiu_utilidad",
            "retefuente",
            "reteica",
            "reteiva",
            "total_retenciones",
            "total_a_cobrar",
            "observaciones",
            "numero_factura",
            "cliente_id",
            "cliente_nombre",
            "cliente_documento",
            "proyecto_id",
            "proyecto_nombre",
            "resolucion_id",
            "resolucion_numero",
            "resolucion_prefijo",
            "factura_asociada_id",
            "factura_numero",
            "factura_uuid",
            "factura_estado",
            "factura_cufe",
            "estado_pago",
            "valor_pagado",
            "saldo",
            "forma_pago",
            "medio_pago_codigo",
            "payment_due_date",
            "fecha_pago",
            "plantilla",
            "plantilla_snapshot",
            "items",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_resolucion_numero(self, obj) -> str | None:
        if obj.resolucion_id and obj.resolucion:
            return obj.resolucion.numero_resolucion
        return None

    def get_resolucion_prefijo(self, obj) -> str | None:
        if obj.resolucion_id and obj.resolucion:
            return obj.resolucion.prefijo
        return None

    def get_factura_numero(self, obj) -> str | None:
        if obj.factura_asociada_id and obj.factura_asociada:
            return obj.factura_asociada.numero
        return obj.numero_factura

    def get_factura_uuid(self, obj) -> str | None:
        if obj.factura_asociada_id and obj.factura_asociada:
            return str(obj.factura_asociada.uuid)
        return None

    def get_factura_estado(self, obj) -> str | None:
        if obj.factura_asociada_id and obj.factura_asociada:
            return obj.factura_asociada.estado
        return None

    def get_factura_cufe(self, obj) -> str | None:
        if obj.factura_asociada_id and obj.factura_asociada:
            return obj.factura_asociada.cufe
        return None

    # --- Gestion Manual de Pago (SSoT = Factura, Venta solo lee/refleja) ---
    # Editable via PATCH /api/v1/ventas/{uuid}/gestion-pago/, que delega en
    # FacturaBusinessService.actualizar_factura_limitado() -- nunca se
    # escribe directamente sobre estos campos desde este serializer.

    def get_estado_pago(self, obj) -> str | None:
        if obj.factura_asociada_id and obj.factura_asociada:
            return obj.factura_asociada.estado_pago
        return None

    def get_valor_pagado(self, obj) -> str | None:
        """Auditoria 2026-11-01: Ventas muestra el abono real de la Factura vinculada
        (PagoFacturaService sigue siendo el unico escritor)."""
        if obj.factura_asociada_id and obj.factura_asociada:
            return str(obj.factura_asociada.valor_pagado)
        return None

    def get_saldo(self, obj) -> str | None:
        if obj.factura_asociada_id and obj.factura_asociada:
            return str(obj.factura_asociada.saldo)
        return None

    def get_forma_pago(self, obj) -> str | None:
        if obj.factura_asociada_id and obj.factura_asociada:
            return obj.factura_asociada.forma_pago
        return None

    def get_medio_pago_codigo(self, obj) -> str | None:
        if obj.factura_asociada_id and obj.factura_asociada:
            return obj.factura_asociada.medio_pago_codigo
        return None

    def get_payment_due_date(self, obj) -> datetime.date | None:
        if obj.factura_asociada_id and obj.factura_asociada:
            return obj.factura_asociada.payment_due_date
        return None

    def get_fecha_pago(self, obj) -> datetime.date | None:
        if obj.factura_asociada_id and obj.factura_asociada:
            return obj.factura_asociada.fecha_pago
        return None


# ---------------------------------------------------------------------------
# Contrato de entrada de POST/PATCH /api/v1/ventas/ (solo para el esquema OpenAPI):
# la vista pasa el payload al servicio (crear_venta_borrador / actualizar_venta_borrador),
# que valida; VentaDetailSerializer es todo read-only y Swagger mostraba un cuerpo vacio.
# ---------------------------------------------------------------------------


class ItemVentaEntradaSerializer(serializers.Serializer):
    descripcion = serializers.CharField()
    cantidad = serializers.DecimalField(
        max_digits=12, decimal_places=4, default="1", help_text="Mayor a cero."
    )
    precio_unitario = serializers.DecimalField(
        max_digits=15, decimal_places=2, help_text="Mayor a cero."
    )
    porcentaje_iva = serializers.DecimalField(
        max_digits=5, decimal_places=2, default="0", help_text="Entre 0 y 100."
    )
    producto_id = serializers.UUIDField(required=False, help_text="UUID del producto (opcional).")
    servicio_id = serializers.UUIDField(required=False, help_text="UUID del servicio (opcional).")


class VentaEntradaSerializer(serializers.Serializer):
    cliente = serializers.UUIDField(help_text="UUID del cliente.")
    fecha_emision = serializers.DateField()
    fecha_vencimiento = serializers.DateField(required=False, allow_null=True)
    observaciones = serializers.CharField(required=False, allow_blank=True)
    proyecto = serializers.UUIDField(required=False, allow_null=True, help_text="UUID (opcional).")
    plantilla_uuid = serializers.UUIDField(
        required=False,
        allow_null=True,
        help_text="Plantilla de gobernanza (opcional). Si no viene se usa la vigente del tipo de persona del cliente.",
    )
    items = ItemVentaEntradaSerializer(many=True, help_text="Al menos un item.")


class VentaActualizacionSerializer(serializers.Serializer):
    """PATCH de una venta BORRADOR: cliente y resolucion no son editables."""

    fecha_emision = serializers.DateField(required=False)
    fecha_vencimiento = serializers.DateField(required=False, allow_null=True)
    observaciones = serializers.CharField(required=False, allow_blank=True)
    proyecto = serializers.UUIDField(required=False, allow_null=True)
    items = ItemVentaEntradaSerializer(
        many=True, required=False, help_text="Si viene, reemplaza los items."
    )
