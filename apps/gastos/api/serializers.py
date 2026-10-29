"""
Serializers para la API de gastos.

v2.62: FLEXIBILIDAD OPERATIVA - Inmutabilidad deshabilitada.
- Alineado con LIST_FIELDS y DETAIL_FIELDS del service.
- Campos aplanados para Tabulator (v2.40): 'ds_consecutivo', etc.
- Edicion permitida en campos monetarios y legales segun requerimiento.
"""

from decimal import Decimal, InvalidOperation

from rest_framework import serializers

from apps.core.api.utils import UUIDOrPKRelatedField
from apps.empresa.models import Sede

from ..models import DocumentoSoporte, GastoImportBatch, GastoImportRow, ResolucionDIAN


class ResolucionDIANNestedSerializer(serializers.ModelSerializer):
    """
    Serializer anidado para ResolucionDIAN (v2.40).
    """

    fecha_resolucion = serializers.DateField(format="%Y-%m-%d", required=False, read_only=True)
    fecha_inicio = serializers.DateField(format="%Y-%m-%d", required=False, read_only=True)
    fecha_fin = serializers.DateField(format="%Y-%m-%d", required=False, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)

    class Meta:
        model = ResolucionDIAN
        fields = (
            "id",
            "uuid",
            "numero_resolucion",
            "prefijo",
            "rango_desde",
            "rango_hasta",
            "fecha_resolucion",
            "fecha_inicio",
            "fecha_fin",
            "clave_tecnica",
            "vigente",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class ResolucionDIANListSerializer(serializers.ModelSerializer):
    """
    Serializer optimizado para listado de resoluciones (Tabulator v2.40).
    """

    fecha_resolucion = serializers.DateField(format="%Y-%m-%d", read_only=True)
    fecha_inicio = serializers.DateField(format="%Y-%m-%d", read_only=True)
    fecha_fin = serializers.DateField(format="%Y-%m-%d", read_only=True)
    conteo_documentos = serializers.IntegerField(read_only=True)

    class Meta:
        model = ResolucionDIAN
        fields = (
            "id",
            "uuid",
            "numero_resolucion",
            "prefijo",
            "rango_desde",
            "rango_hasta",
            "fecha_resolucion",
            "fecha_inicio",
            "fecha_fin",
            "vigente",
            "conteo_documentos",
        )
        read_only_fields = fields


class ResolucionDIANCreateSerializer(serializers.ModelSerializer):
    """
    Serializer para crear resoluciones DIAN (v2.60).
    """

    fecha_resolucion = serializers.DateField(
        format="%Y-%m-%d", input_formats=["%Y-%m-%d", "%d-%m-%Y"]
    )
    fecha_inicio = serializers.DateField(
        format="%Y-%m-%d", input_formats=["%Y-%m-%d", "%d-%m-%Y"], required=False, allow_null=True
    )
    fecha_fin = serializers.DateField(format="%Y-%m-%d", input_formats=["%Y-%m-%d", "%d-%m-%Y"])
    vigente = serializers.BooleanField(required=False, default=True)

    class Meta:
        model = ResolucionDIAN
        fields = (
            "id",
            "uuid",
            "numero_resolucion",
            "prefijo",
            "rango_desde",
            "rango_hasta",
            "fecha_resolucion",
            "fecha_inicio",
            "fecha_fin",
            "clave_tecnica",
            "vigente",
        )
        read_only_fields = ("id", "uuid")

    def validate_vigente(self, value):
        if value is None or value == "":
            return False
        if isinstance(value, str):
            return value.lower() in ("on", "true", "1", "yes")
        return bool(value)

    def validate(self, attrs):
        fecha_resolucion = attrs.get("fecha_resolucion")
        fecha_fin = attrs.get("fecha_fin")
        rango_desde = attrs.get("rango_desde")
        rango_hasta = attrs.get("rango_hasta")

        if fecha_resolucion and fecha_fin and fecha_fin <= fecha_resolucion:
            raise serializers.ValidationError(
                {"fecha_fin": "La fecha de fin debe ser posterior a la fecha de emision."}
            )

        if rango_desde is not None and rango_hasta is not None and rango_hasta <= rango_desde:
            raise serializers.ValidationError(
                {"rango_hasta": "El numero final del rango debe ser mayor al inicial."}
            )
        return attrs


class ResolucionDIANDetailSerializer(serializers.ModelSerializer):
    """
    Serializer completo para detalle de resolucion (v2.40).
    """

    fecha_resolucion = serializers.DateField(format="%Y-%m-%d", read_only=True)
    fecha_inicio = serializers.DateField(format="%Y-%m-%d", read_only=True)
    fecha_fin = serializers.DateField(format="%Y-%m-%d", read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    conteo_documentos = serializers.SerializerMethodField()

    class Meta:
        model = ResolucionDIAN
        fields = (
            "id",
            "uuid",
            "numero_resolucion",
            "prefijo",
            "rango_desde",
            "rango_hasta",
            "fecha_resolucion",
            "fecha_inicio",
            "fecha_fin",
            "clave_tecnica",
            "vigente",
            "conteo_documentos",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_conteo_documentos(self, obj) -> int:
        return obj.documentos_soporte.count()

    def to_representation(self, instance):
        data = super().to_representation(instance)
        from datetime import date, datetime

        for fecha_field in ["fecha_resolucion", "fecha_inicio", "fecha_fin"]:
            if (
                fecha_field in data
                and data[fecha_field] is not None
                and isinstance(data[fecha_field], date)
                and not isinstance(data[fecha_field], datetime)
            ):
                data[fecha_field] = data[fecha_field].isoformat()
        return data


class DocumentoSoporteListSerializer(serializers.ModelSerializer):
    """
    Serializer optimizado para Tabulator (v2.40).
    Alineado con DocumentoSoporte tras unificacion.
    WARNING: v3.7.1 - Campo UUID opaco para integracion contable (?18 Pull Model).
    DT-SEDE-01: sede para KPIs por sede.
    """

    ds_consecutivo = serializers.IntegerField(source="consecutivo", read_only=True)
    ds_prefijo = serializers.SerializerMethodField()
    ds_numero_documento = serializers.SerializerMethodField()
    ds_vendedor = serializers.CharField(source="proveedor.razon_social", read_only=True)
    ds_fecha = serializers.DateField(source="fecha", format="%Y-%m-%d", read_only=True)
    ds_subtotal = serializers.DecimalField(
        source="subtotal", max_digits=12, decimal_places=2, read_only=True
    )
    ds_total = serializers.DecimalField(
        source="total", max_digits=15, decimal_places=2, read_only=True
    )
    ds_activo = serializers.BooleanField(source="activo", read_only=True)
    ds_anulado = serializers.BooleanField(source="anulado", read_only=True)
    ds_numero_documento_proveedor = serializers.CharField(
        source="numero_documento_proveedor", read_only=True
    )

    categoria_contable_display = serializers.CharField(
        source="get_categoria_contable_display", read_only=True
    )

    movimiento_inventario_uuid = serializers.UUIDField(required=False, allow_null=True)
    movimiento_referencia = serializers.DictField(read_only=True, allow_null=True)

    # GASTOS_PROYECTOS_01: proyecto asociado (opcional, Pull Model via UUID)
    proyecto_uuid = serializers.UUIDField(required=False, allow_null=True)
    proyecto_codigo = serializers.SerializerMethodField()

    # PLAN_PROYECTOS_FASE_3_EJECUCION_TIEMPOS_GASTOS_NO_FACTURABLES
    facturable = serializers.BooleanField(required=False)

    # DT-SEDE-01
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, allow_null=True)

    def get_proyecto_codigo(self, obj) -> str | None:
        return obj.proyecto_codigo

    def get_ds_prefijo(self, obj) -> str:
        try:
            return obj.resolucion_dian.prefijo
        except Exception:
            return ""

    def get_ds_numero_documento(self, obj) -> str:
        try:
            return obj.numero_documento
        except Exception:
            return str(obj.consecutivo)

    class Meta:
        model = DocumentoSoporte
        # Sin `empresa` en unique_ds_vendedor_documento DRF generaria un
        # UniqueTogetherValidator; la unicidad la valida el modelo/servicio.
        validators = []
        fields = (
            "id",
            "uuid",
            "categoria_contable",
            "categoria_contable_display",
            "descripcion",
            "ds_consecutivo",
            "ds_prefijo",
            "ds_numero_documento",
            "ds_vendedor",
            "ds_fecha",
            "ds_subtotal",
            "ds_total",
            "ds_activo",
            "ds_anulado",
            "ds_numero_documento_proveedor",
            "movimiento_inventario_uuid",
            "movimiento_referencia",
            "proyecto_uuid",  # GASTOS_PROYECTOS_01
            "proyecto_codigo",  # GASTOS_PROYECTOS_01
            "facturable",  # PLAN_PROYECTOS_FASE_3_EJECUCION_TIEMPOS_GASTOS_NO_FACTURABLES
            "sede_nombre",  # DT-SEDE-01
        )
        read_only_fields = fields


class DocumentoSoporteDetailSerializer(serializers.ModelSerializer):
    """
    Serializer completo para evidencia legal y clasificacion operativa (v2.40).
    WARNING: v3.7.1 - Campo UUID opaco para integracion contable (?18 Pull Model).
    DT-SEDE-01: sede para KPIs por sede.
    """

    resolucion_dian = ResolucionDIANNestedSerializer(read_only=True)
    numero_documento_full = serializers.CharField(source="numero_documento", read_only=True)
    fecha = serializers.DateField(format="%Y-%m-%d", required=False, read_only=True)
    fecha_anulacion = serializers.DateTimeField(
        format="%Y-%m-%dT%H:%M:%S", required=False, read_only=True
    )
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    prefijo = serializers.CharField(source="resolucion_dian.prefijo", read_only=True)

    categoria_contable_display = serializers.CharField(
        source="get_categoria_contable_display", read_only=True
    )

    movimiento_inventario_uuid = serializers.UUIDField(required=False, allow_null=True)
    movimiento_referencia = serializers.DictField(read_only=True, allow_null=True)

    # DT-SEDE-01: sede para KPIs
    sede = UUIDOrPKRelatedField(
        queryset=Sede.objects.only("id", "uuid", "nombre"),
        required=False,
        allow_null=True,
        help_text="UUID de la sede donde se origina el gasto (opcional)",
    )
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, allow_null=True)

    # GASTOS_PROYECTOS_01: proyecto asociado (opcional, Pull Model via UUID).
    # El PATCH de Gasto NO pasa por business_service (DRF UpdateModelMixin
    # directo) -- la DSV vive aqui (validate()).
    proyecto_uuid = serializers.UUIDField(required=False, allow_null=True)
    proyecto_codigo = serializers.SerializerMethodField()

    # PLAN_PROYECTOS_FASE_3_EJECUCION_TIEMPOS_GASTOS_NO_FACTURABLES
    facturable = serializers.BooleanField(required=False)

    def get_proyecto_codigo(self, obj) -> str | None:
        return obj.proyecto_codigo

    def validate(self, attrs):
        attrs = super().validate(attrs)

        # DSV: Proyecto (opcional). 'proyecto_uuid' in attrs distingue "no
        # se envio" (no tocar) de "se envio null" (desvincular).
        proyecto_uuid = attrs.get("proyecto_uuid") if "proyecto_uuid" in attrs else None
        if proyecto_uuid:
            from apps.proyectos.models import Proyecto

            if not Proyecto.objects.filter(uuid=proyecto_uuid).exists():
                raise serializers.ValidationError({"proyecto_uuid": "El proyecto no existe."})

        # DSV del movimiento de inventario (el alta ya lo valida en el servicio)
        movimiento_uuid = attrs.get("movimiento_inventario_uuid")
        if movimiento_uuid:
            from apps.inventario.models import MovimientoInventario

            if not MovimientoInventario.objects.filter(uuid=movimiento_uuid).exists():
                raise serializers.ValidationError(
                    {"movimiento_inventario_uuid": "El movimiento de inventario no existe."}
                )

        self._rechazar_cambios_en_campos_emitidos()
        return attrs

    # El documento soporte ya tiene numeracion DIAN, retenciones y total calculados con estos
    # datos: el formulario de edicion los reenvia, pero cambiarlos aqui no recalcula nada. En
    # vez de responder 200 y descartar el cambio en silencio, se rechaza con el motivo.
    CAMPOS_EMITIDOS = ("proveedor", "resolucion_dian", "fecha", "subtotal", "iva")

    def _rechazar_cambios_en_campos_emitidos(self) -> None:
        instancia = self.instance
        if instancia is None or not hasattr(self, "initial_data"):
            return
        enviado = self.initial_data
        actuales = {
            "proveedor": {str(instancia.proveedor_id), str(instancia.proveedor.uuid)},
            "resolucion_dian": {str(instancia.resolucion_dian_id)},
        }
        errores = {}
        for campo in self.CAMPOS_EMITIDOS:
            if campo not in enviado or enviado[campo] in (None, ""):
                continue
            valor = enviado[campo]
            if campo in actuales:
                cambio = str(valor) not in actuales[campo]
            elif campo == "fecha":
                cambio = str(valor)[:10] != str(instancia.fecha)
            else:  # subtotal / iva
                try:
                    cambio = Decimal(str(valor)) != getattr(instancia, campo)
                except InvalidOperation:
                    cambio = True
            if cambio:
                errores[campo] = (
                    "No se puede modificar en un documento soporte emitido: anulelo y cree uno nuevo."
                )
        if errores:
            raise serializers.ValidationError(errores)

    class Meta:
        model = DocumentoSoporte
        # Sin `empresa` en unique_ds_vendedor_documento DRF generaria un
        # UniqueTogetherValidator; la unicidad la valida el modelo/servicio.
        validators = []
        fields = (
            "id",
            "uuid",
            "resolucion_dian",
            "proveedor",
            "prefijo",
            "consecutivo",
            "numero_documento_full",
            "fecha",
            "vendedor_nit",
            "vendedor_nombre",
            "vendedor_direccion",
            "vendedor_telefono",
            "numero_documento_proveedor",
            "categoria_contable",
            "categoria_contable_display",
            "descripcion",
            "observaciones",
            "subtotal",
            "iva",
            "total_retefuente",
            "total_reteica",
            "total_reteiva",
            "total",
            "adjunto",
            "activo",
            "anulado",
            "fecha_anulacion",
            "movimiento_inventario_uuid",
            "movimiento_referencia",
            "proyecto_uuid",  # GASTOS_PROYECTOS_01 (writable)
            "proyecto_codigo",  # GASTOS_PROYECTOS_01 (read-only)
            "facturable",  # PLAN_PROYECTOS_FASE_3_EJECUCION_TIEMPOS_GASTOS_NO_FACTURABLES (writable)
            "sede",
            "sede_nombre",
            "plantilla_snapshot",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "uuid",
            "plantilla_snapshot",
            "resolucion_dian",
            "prefijo",
            "consecutivo",
            "vendedor_nit",
            "vendedor_nombre",
            "vendedor_direccion",
            "vendedor_telefono",
            "subtotal",
            "iva",
            "total_retefuente",
            "total_reteica",
            "total_reteiva",
            "total",
            "activo",
            "anulado",
            "fecha_anulacion",
            "proyecto_codigo",
            "sede_nombre",
            "created_at",
            "updated_at",
        )


# --- Alias para compatibilidad (v2.62.0) ---
GastoSerializer = DocumentoSoporteListSerializer
GastoListSerializer = DocumentoSoporteListSerializer
GastoDetailSerializer = DocumentoSoporteDetailSerializer


class GastoImportRowSerializer(serializers.ModelSerializer):
    """Fila de un lote de importación de gastos. Solo lectura -- las
    filas se crean/transicionan vía preview/validate/commit, nunca por
    POST directo a este serializer."""

    matched_documento_uuid = serializers.UUIDField(
        source="matched_documento.uuid", read_only=True, allow_null=True
    )
    matched_documento_consecutivo = serializers.IntegerField(
        source="matched_documento.consecutivo", read_only=True, allow_null=True
    )

    class Meta:
        model = GastoImportRow
        fields = (
            "uuid",
            "row_number",
            "raw_data",
            "normalized_data",
            "status",
            "matched_documento_uuid",
            "matched_documento_consecutivo",
            "error_code",
            "error_message",
            "created_at",
        )
        read_only_fields = fields


class GastoImportBatchSerializer(serializers.ModelSerializer):
    """Resumen de un lote de importación de gastos (estado + progreso)."""

    class Meta:
        model = GastoImportBatch
        fields = (
            "uuid",
            "filename",
            "format",
            "status",
            "rows_total",
            "rows_valid",
            "rows_invalid",
            "rows_created",
            "rows_duplicate",
            "created_at",
            "finished_at",
            "metadata",
        )
        read_only_fields = fields


class GastoEntradaSerializer(DocumentoSoporteDetailSerializer):
    """Solo esquema OpenAPI de POST /api/v1/gastos/: la vista pasa el payload crudo al
    servicio (procesar_gasto), que exige `resolucion_dian` y toma `subtotal`; ninguno de
    los dos es campo escribible del serializer de detalle y Swagger no los mostraba."""

    resolucion_dian = serializers.IntegerField(help_text="ID de la resolucion DIAN (obligatorio).")
    subtotal = serializers.DecimalField(max_digits=15, decimal_places=2)
    iva = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        required=False,
        min_value=0,
        help_text="IVA del documento (base de la ReteIVA). Por defecto 0.",
    )
    fecha = serializers.DateField(help_text="Fecha del documento del proveedor.")

    class Meta(DocumentoSoporteDetailSerializer.Meta):
        fields = (
            *DocumentoSoporteDetailSerializer.Meta.fields,
            "resolucion_dian",
            "subtotal",
            "iva",
            "fecha",
        )
