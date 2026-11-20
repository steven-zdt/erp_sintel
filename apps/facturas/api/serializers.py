"""
Serializers para la app facturas.

# WARNING: v2.30: API-First (DRF JSON-only) - Contratos canónicos para consumo desde workspace.
# WARNING: v2.40: Alineado con XML reales en apps/facturas/xml/ - Solo campos extraídos del XML
"""

from decimal import Decimal

from drf_spectacular.utils import extend_schema_field, inline_serializer
from rest_framework import serializers

from apps.core.api.utils import UUIDOrPKRelatedField
from apps.core.ejercicios import pago_no_gestionado
from apps.core.templatetags.currency_filters import currency_cop
from apps.empresa.models import Sede
from apps.facturas.models import (
    DocumentProcessing,
    Factura,
    FacturaImportBatch,
    FacturaImportRow,
    FacturaImpuesto,
    ItemFactura,
    ItemNotaCredito,
    MailAttachmentRecord,
    MailIngestionCandidate,
    MailIngestionRun,
    NotaCredito,
)
from apps.facturas.services import DETAIL_FIELDS


class FacturaImpuestoSerializer(serializers.ModelSerializer):
    """Serializer para el desglose de impuestos de una factura (Fase 2)."""

    class Meta:
        model = FacturaImpuesto
        # Bug heredado: incluia "uuid", que FacturaImpuesto no tiene -> el detalle de
        # cualquier factura con impuestos desglosados respondia 500.
        fields = ("id", "tipo_impuesto", "porcentaje", "base_imponible", "valor_impuesto")
        read_only_fields = fields


class ItemFacturaSerializer(serializers.ModelSerializer):
    """
    Serializer para ItemFactura.
    v3.9.2: Permite lectura y escritura de campos item_inventario_* para vinculación.
    """

    item_inventario_info = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = ItemFactura
        fields = (
            "id",
            "uuid",
            "linea_id",
            "codigo",
            "descripcion",
            "cantidad",
            "unidad_medida",
            "valor_unitario",
            "porcentaje_iva",
            "valor_iva",
            "subtotal",
            "total",
            "es_servicio",
            "orden",
            "item_inventario_uuid",
            "item_inventario_tipo",
            "item_inventario_codigo",
            "item_inventario_info",
        )
        # Los montos y la descripcion vienen del XML UBL (documento fiscal inmutable): la
        # unica edicion permitida de un item es vincularlo al inventario (item_inventario_*).
        read_only_fields = (
            "id",
            "uuid",
            "linea_id",
            "codigo",
            "descripcion",
            "cantidad",
            "unidad_medida",
            "valor_unitario",
            "porcentaje_iva",
            "valor_iva",
            "subtotal",
            "total",
            "es_servicio",
            "orden",
            "item_inventario_info",
        )

    def get_item_inventario_info(self, obj) -> dict | None:
        if not obj.item_inventario_uuid or not obj.item_inventario_tipo:
            return None
        from apps.facturas.services.selectors import InventarioItemBridge

        return InventarioItemBridge.resolver_item(
            obj.item_inventario_uuid, obj.item_inventario_tipo
        )


class FacturaListSerializer(serializers.ModelSerializer):
    """
    Serializer optimizado para listado de facturas (Tabulator v2.60).

    # WARNING: CAPA DE API: Serialización (Serializers)
    # WARNING: v2.60: Campos aplanados para Tabulator Factory
    - cliente_nombre: Campo aplanado desde receptor_razon_social (snapshot)
    - total_formateado: Campo calculado formateado para visualización
    - Solo campos necesarios para la tabla (optimización)

    # WARNING: CAMPO NATURALEZA: Disponible para el frontend en el listado optimizado
    - El campo `naturaleza` está incluido en los campos serializados (VENTA/COMPRA)
    - Es un campo calculado automáticamente en el Service Layer antes de persistir
    - Está marcado como `read_only` porque se determina automáticamente

    # WARNING: OPTIMIZACIÓN ZERO WASTE:
    - El servicio qs_list() ya incluye el campo naturaleza dentro de LIST_FIELDS
    - Esto evita consultas innecesarias a la base de datos
    - Solo se cargan los campos definidos en LIST_FIELDS usando only()
    """

    # # WARNING: CRÍTICO: Formatear fecha para mejor visualización
    fecha_emision = serializers.DateTimeField(format="%Y-%m-%d %H:%M", read_only=True)

    # # WARNING: v2.60: Campos aplanados para Tabulator
    cliente_nombre = serializers.CharField(source="receptor_razon_social", read_only=True)
    total_formateado = serializers.SerializerMethodField()

    # Campo adicional para detectar Nota de Crédito asociada
    has_nc = serializers.SerializerMethodField()
    nota_credito_id = serializers.SerializerMethodField()
    nota_credito_numero = serializers.SerializerMethodField()

    # Campo para mostrar Cotización vinculada (v3.10.1)
    cotizacion_vinculada_info = serializers.SerializerMethodField()
    cliente_vinculado_info = serializers.SerializerMethodField()
    proveedor_vinculado_info = serializers.SerializerMethodField()

    # DT-SEDE-02: sede para KPIs por sede
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, allow_null=True)

    # Periodos historicos: el pago no se gestiona en el ERP (solo consulta).
    pago_no_gestionado = serializers.SerializerMethodField()

    # Retenciones read-only para backward compat (v3.7.1 Pull Model)
    retefuente = serializers.SerializerMethodField()
    reteica = serializers.SerializerMethodField()
    reteiva = serializers.SerializerMethodField()

    class Meta:
        model = Factura
        # # WARNING: v2.60: Campos optimizados para Tabulator con campos aplanados
        fields = (
            "id",
            "uuid",
            "numero",
            "naturaleza",
            "fecha_emision",
            "fecha_vencimiento",
            # NUEVAS COLUMNAS INDEPENDIENTES (Fase 1):
            "emisor_nit",
            "emisor_razon_social",
            "receptor_nit",
            "receptor_razon_social",
            "cliente_nombre",  # MANTENER por compatibilidad backward
            "moneda",
            "subtotal",
            "impuestos",
            "total",
            "total_formateado",
            "estado",
            "estado_pago",
            "dian_validation_desc",
            "forma_pago",
            "medio_pago_codigo",
            "payment_due_date",
            "cliente_uuid",
            "cliente_vinculado_info",
            "proveedor_uuid",
            "proveedor_vinculado_info",
            "cotizacion_uuid",
            "cotizacion_numero",
            "cotizacion_vinculada_info",
            "has_nc",
            "nota_credito_id",
            "nota_credito_numero",
            "sede_nombre",  # DT-SEDE-02
            "pago_no_gestionado",
            "modalidad_iva",  # IVA AIU (2026-11-18)
            "retefuente",
            "reteica",
            "reteiva",
        )
        read_only_fields = (
            "id",
            "uuid",
            "numero",
            "fecha_emision",
            "naturaleza",
            "cliente_nombre",
            "emisor_nit",
            "emisor_razon_social",
            "receptor_nit",
            "receptor_razon_social",
            "nota_credito_id",
            "nota_credito_numero",
            "has_nc",
            "subtotal",
            "impuestos",
            "total",
            "total_formateado",
            "cufe",
            "cotizacion_numero",
            "cliente_vinculado_info",
            "proveedor_vinculado_info",
            "retefuente",
            "reteica",
            "reteiva",
        )

    def get_pago_no_gestionado(self, obj) -> bool:
        return pago_no_gestionado(obj.fecha_emision)

    def get_has_nc(self, obj) -> bool:
        """Retorna True si la factura tiene una Nota de Crédito asociada."""
        try:
            return hasattr(obj, "nota_credito") and obj.nota_credito is not None
        except Exception:
            return False

    def get_total_formateado(self, obj) -> str:
        """Formatea el total como moneda colombiana.

        T-3 (docs/remediation/AUDIT_BASELINE_20260912.md): antes
        reimplementaba a mano lo que ya hace `currency_cop` (SSoT de
        formateo COP, core/templatetags/currency_filters.py) -- coincidian
        por casualidad, no por reuso.
        """
        return currency_cop(obj.total)

    def get_nota_credito_id(self, obj) -> int | None:
        """Retorna el ID de la Nota de Crédito asociada si existe."""
        try:
            nota_credito = obj.nota_credito
            return nota_credito.id if nota_credito else None
        except NotaCredito.DoesNotExist:
            return None

    def get_nota_credito_numero(self, obj) -> str | None:
        """Retorna el número de la Nota de Crédito asociada si existe."""
        try:
            nota_credito = obj.nota_credito
            return nota_credito.numero if nota_credito else None
        except NotaCredito.DoesNotExist:
            return None

    def get_cotizacion_vinculada_info(self, obj) -> dict | None:
        """Retorna info de cotización desde snapshot (v3.10.1 Zero Waste)."""
        if not obj.cotizacion_uuid:
            return None
        return {
            "uuid": str(obj.cotizacion_uuid),
            "label": obj.cotizacion_numero or str(obj.cotizacion_uuid)[:8],
            "numero_cotizacion": obj.cotizacion_numero,
        }

    def get_cliente_vinculado_info(self, obj) -> dict | None:
        """Retorna info de cliente resolviendo desde la app Clientes."""
        if not obj.cliente_uuid:
            return None
        from apps.facturas.services.selectors import ClienteBridge

        return ClienteBridge.obtener_cliente_por_uuid(obj.cliente_uuid)

    def get_proveedor_vinculado_info(self, obj) -> dict | None:
        """Retorna info de proveedor resolviendo desde la app Proveedores."""
        if not obj.proveedor_uuid:
            return None
        from apps.facturas.services.selectors import ProveedorBridge

        return ProveedorBridge.obtener_proveedor_por_uuid(obj.proveedor_uuid)

    def _retencion_de_mapa_o_property(self, obj, tipo: str, property_name: str):
        """
        [PERF-N1] Si el ViewSet ya construyo 'retenciones_map' (una query agrupada
        para toda la pagina, ver FacturaViewSet._build_retenciones_map), lo usa.
        Si no esta en el contexto (p.ej. serializer instanciado directamente fuera
        del listado paginado), cae al property per-row original -- sin cambio de
        comportamiento para esos casos, solo sin la optimizacion.
        """
        retenciones_map = self.context.get("retenciones_map")
        if retenciones_map is not None:
            from decimal import Decimal

            return retenciones_map.get(obj.id, {}).get(tipo, Decimal("0.00"))
        return getattr(obj, property_name)

    def get_retefuente(self, obj) -> Decimal:
        """Retorna la retención en la fuente calculada vía Pull Model."""
        return self._retencion_de_mapa_o_property(obj, "RETEFUENTE", "total_retencion_fuente")

    def get_reteica(self, obj) -> Decimal:
        """Retorna la retención de ICA calculada vía Pull Model."""
        return self._retencion_de_mapa_o_property(obj, "RETEICA", "total_reteica")

    def get_reteiva(self, obj) -> Decimal:
        """Retorna la retención de IVA calculada vía Pull Model."""
        return self._retencion_de_mapa_o_property(obj, "RETEIVA", "total_reteiva")


class FacturaDetailSerializer(serializers.ModelSerializer):
    """
    Serializer de detalle para factura (uno a uno).

    # WARNING: v2.37: Alineado con DETAIL_FIELDS del service.
    [OK] Solo cuando el usuario abre detalle
    [OK] Acceso controlado y singular
    [OK] Incluye metadatos de anexos (no el contenido XML)
    [OK] NO incluye items (usar endpoint /items/ si es necesario)
    DT-SEDE-02: sede con DSV para KPIs por sede.
    """

    has_ubl_xml = serializers.SerializerMethodField()
    has_application_response_xml = serializers.SerializerMethodField()
    has_pdf_file = serializers.SerializerMethodField()
    anexos_meta = serializers.SerializerMethodField()
    cliente_vinculado_info = serializers.SerializerMethodField()
    proveedor_vinculado_info = serializers.SerializerMethodField()
    orden_compra_vinculada_info = serializers.SerializerMethodField()
    impuestos_desglosados = FacturaImpuestoSerializer(many=True, read_only=True)
    valor_en_letras = serializers.SerializerMethodField()
    nota_credito_info = serializers.SerializerMethodField()
    iva_aiu = serializers.SerializerMethodField(
        help_text="Factura con AIU: el IVA va solo sobre la utilidad (base_gravable < subtotal)."
    )

    @extend_schema_field(
        inline_serializer(
            "FacturaIvaAiu",
            {
                "es_aiu": serializers.BooleanField(),
                "tarifa": serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True),
                "base_gravable": serializers.DecimalField(
                    max_digits=16, decimal_places=2, allow_null=True
                ),
                "porcentaje_gravado": serializers.DecimalField(
                    max_digits=7, decimal_places=2, allow_null=True
                ),
            },
        )
    )
    def get_iva_aiu(self, obj):
        """La modalidad guardada (con evidencia del XML) manda; tarifa y proporcion son informativas."""
        from apps.facturas.services.aiu import analisis_iva

        datos = analisis_iva(obj)
        datos["es_aiu"] = obj.modalidad_iva == Factura.ModalidadIva.AIU
        if obj.aiu_base_gravable is not None:
            datos["base_gravable"] = obj.aiu_base_gravable
        return {
            k: (str(v) if v is not None and not isinstance(v, bool) else v)
            for k, v in datos.items()
        }

    modalidad_iva_info = serializers.SerializerMethodField(
        help_text="Modalidad del IVA (NORMAL/AIU/REVISAR): motivo, evidencia del XML e historial."
    )

    @extend_schema_field(
        inline_serializer(
            "FacturaModalidadIva",
            {
                "modalidad": serializers.CharField(),
                "es_aiu": serializers.BooleanField(),
                "base_gravable": serializers.CharField(allow_null=True),
                "motivo": serializers.CharField(),
                "origen": serializers.CharField(),
                "evidencias": serializers.DictField(allow_null=True),
                "historial": serializers.ListField(child=serializers.DictField()),
            },
        )
    )
    def get_modalidad_iva_info(self, obj):
        from apps.facturas.services.modalidad_iva_service import resumen_modalidad

        return resumen_modalidad(obj)

    # DT-SEDE-02: sede para KPIs por sede
    sede = UUIDOrPKRelatedField(
        queryset=Sede.objects.only("id", "uuid", "nombre"),
        required=False,
        allow_null=True,
        help_text="UUID de la sede donde se origina/recibe la factura (opcional)",
    )
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, allow_null=True)
    plantilla = serializers.SerializerMethodField()

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_plantilla(self, obj):
        return (obj.plantilla_snapshot or {}).get("uuid")

    class Meta:
        model = Factura
        fields = (
            tuple(DETAIL_FIELDS)
            + (
                "plantilla",
                "has_ubl_xml",
                "has_application_response_xml",
                "has_pdf_file",
                "anexos_meta",
                "nota_credito_info",
                "cliente_vinculado_info",
                "proveedor_vinculado_info",
                "orden_compra_vinculada_info",
                "cotizacion_uuid",
                "sede",
                "sede_nombre",
                "impuestos_desglosados",
                "valor_en_letras",
                "saldo",  # PLAN_SSOT_PAGOS_FACTURACION.md Fase 3: property derivada (total - valor_pagado)
                "iva_aiu",
                "modalidad_iva",
                "aiu_base_gravable",
                "modalidad_iva_info",
                "municipio_prestacion",
            )
        )
        read_only_fields = (
            "id",
            "uuid",
            "modalidad_iva",
            "aiu_base_gravable",
            "plantilla_snapshot",
            "created_at",
            "updated_at",
            "cufe",
            "qr_url",
            "qr_code",
            "autorizacion_numero",
            "autorizacion_prefijo",
            "autorizacion_rango_desde",
            "autorizacion_rango_hasta",
            "autorizacion_vigencia_inicio",
            "autorizacion_vigencia_fin",
            "has_ubl_xml",
            "has_application_response_xml",
            "has_pdf_file",
            "anexos_meta",
            "cliente_uuid",
            "cliente_vinculado_info",
            "proveedor_uuid",
            "proveedor_vinculado_info",
            "orden_compra_vinculada_info",
            "cotizacion_uuid",
            "cotizacion_numero",
            "sede_nombre",
            "impuestos_desglosados",
            "valor_en_letras",
        )

    def get_valor_en_letras(self, obj) -> str:
        """
        FST-375 secc. 7/27: la fuente definitiva del valor en letras es
        SIEMPRE `obj.total` (Decimal ya validado por backend) -- nunca un
        calculo hecho en el frontend.
        """
        from apps.core.services.numero_a_letras import monto_a_letras

        if obj.total is None:
            return None
        return monto_a_letras(obj.total, obj.moneda or "COP")

    def get_cliente_vinculado_info(self, obj) -> dict | None:
        """Retorna info de cliente resolviendo desde la app Clientes."""
        if not obj.cliente_uuid:
            return None
        from apps.facturas.services.selectors import ClienteBridge

        return ClienteBridge.obtener_cliente_por_uuid(obj.cliente_uuid)

    def get_proveedor_vinculado_info(self, obj) -> dict | None:
        """Retorna info de proveedor resolviendo desde la app Proveedores."""
        if not obj.proveedor_uuid:
            return None
        from apps.facturas.services.selectors import ProveedorBridge

        return ProveedorBridge.obtener_proveedor_por_uuid(obj.proveedor_uuid)

    def get_orden_compra_vinculada_info(self, obj) -> dict | None:
        """
        Reverse de OrdenCompra.factura_asociada (related_name=
        "orden_compra_origen") -- misma logica que compras/services/
        business_service.py: solo lectura, el vinculo se crea/quita desde
        Compras, nunca desde aqui.
        """
        orden = getattr(obj, "orden_compra_origen", None)
        if not orden:
            return None
        return {
            "uuid": str(orden.uuid),
            "consecutivo": orden.consecutivo,
        }

    def get_nota_credito_info(self, obj) -> dict | None:
        """Nota credito de la factura (1:1): numero, fecha, valor, motivo y si la anula por completo."""
        try:
            nota = obj.nota_credito
        except NotaCredito.DoesNotExist:
            return None
        return {
            "uuid": str(nota.uuid),
            "numero": nota.numero,
            "fecha_emision": nota.fecha_emision,
            "total": str(nota.total),
            "motivo": nota.motivo,
            "anula_factura": nota.cubre_total(nota.total, obj.total),
        }

    def get_has_ubl_xml(self, obj) -> bool:
        """Indica si existe UBL XML en anexos."""
        anexos = getattr(obj, "anexos", None)
        if not anexos:
            return False
        return bool(getattr(anexos, "ubl_xml", None))

    def get_has_application_response_xml(self, obj) -> bool:
        """Indica si existe ApplicationResponse XML en anexos."""
        anexos = getattr(obj, "anexos", None)
        if not anexos:
            return False
        return bool(getattr(anexos, "application_response_xml", None))

    def get_has_pdf_file(self, obj) -> bool:
        """Indica si existe archivo PDF en anexos."""
        anexos = getattr(obj, "anexos", None)
        if not anexos:
            return False
        return bool(getattr(anexos, "pdf_file", None))

    def get_anexos_meta(self, obj) -> dict | None:
        """Retorna metadatos de anexos (tamaños, timestamps) sin el contenido."""
        anexos = getattr(obj, "anexos", None)
        if not anexos:
            return {}

        ubl_xml = getattr(anexos, "ubl_xml", None)
        app_response_xml = getattr(anexos, "application_response_xml", None)
        pdf_file = getattr(anexos, "pdf_file", None)

        # Construir URL del PDF si existe
        pdf_url = None
        pdf_size = 0
        if pdf_file:
            request = self.context.get("request")
            if request:
                pdf_url = request.build_absolute_uri(pdf_file.url)
            pdf_size = pdf_file.size if hasattr(pdf_file, "size") else 0

        return {
            "ubl_size": len(ubl_xml.encode("utf-8")) if ubl_xml else 0,
            "app_response_size": len(app_response_xml.encode("utf-8")) if app_response_xml else 0,
            "pdf_size": pdf_size,
            "pdf_url": pdf_url,
            "updated_at": getattr(anexos, "updated_at", None),
        }


class ConfirmarModalidadIvaSerializer(serializers.Serializer):
    """Confirmacion soportada de la modalidad del IVA (sale de la bandeja «Revisar IVA AIU»)."""

    modalidad = serializers.ChoiceField(
        choices=[(Factura.ModalidadIva.NORMAL, "IVA normal"), (Factura.ModalidadIva.AIU, "IVA AIU")]
    )
    fuente = serializers.CharField(
        max_length=120, help_text="De donde sale: contrato, XML, contador..."
    )
    referencia = serializers.CharField(help_text="Referencia verificable del soporte.")
    motivo = serializers.CharField()
    base_gravable = serializers.DecimalField(
        max_digits=15,
        decimal_places=2,
        required=False,
        allow_null=True,
        help_text="Solo AIU: base gravable del IVA (la utilidad) si se corrige.",
    )


class FacturaWriteSerializer(serializers.ModelSerializer):
    """
    Serializer de escritura: Permite ingresar datos manuales que no vinieron en XML.

    # WARNING: IMPORTANTE: Los campos emisor_* se poblan automáticamente desde Empresa (SSoT)
    mediante el servicio crear_factura() / actualizar_factura().
    # RETENCIONES Y FORMAS DE PAGO: Opcionales (si vienen del XML, se usan; si no, usuario ingresa manualmente).
    # ESTADO DE PAGO: Campo editable por usuario para rastrear pagos (NO_PAGADA, PAGO_PARCIAL, PAGADA).

    [OSF Fase F11] `sede_nombre` (solo lectura) agregado para que la
    respuesta de PATCH refleje el resultado de editar `sede` (MANUAL_EDITABLE_FIELDS,
    business_service.py) - la escritura real bypasea este serializer (usa
    request.data directo, ver FacturaViewSet.partial_update()), este campo
    es unicamente para el payload de salida.
    """

    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, allow_null=True)

    class Meta:
        model = Factura
        fields = (
            "numero",
            "prefijo",
            "consecutivo",
            "tipo",
            "estado",
            "estado_pago",
            "categoria",
            "fecha_emision",
            "fecha_vencimiento",
            "receptor_nit",
            "receptor_razon_social",
            "receptor_direccion",
            "receptor_email",
            "receptor_telefono",
            "moneda",
            "subtotal",
            "impuestos",
            "total",
            "forma_pago",
            "medio_pago_codigo",
            "payment_due_date",
            "cotizacion_uuid",
            "sede_nombre",
            "municipio_prestacion",
        )
        read_only_fields = ("subtotal", "impuestos", "total")

    def validate_cotizacion_uuid(self, value):
        """
        Sanitización de cotizacion_uuid.
        Convierte "" a None para evitar errores de tipo en la base de datos.
        """
        if value == "":
            return None
        return value


class FacturaReadDTOSerializer(serializers.Serializer):
    """
    Serializer para DTO de preview (sin persistir).

    # WARNING: MINIMAL: Solo campos esenciales para mostrar en preview.
    """

    numero = serializers.CharField(allow_blank=True, required=False)
    prefijo = serializers.CharField(allow_blank=True, required=False)
    consecutivo = serializers.IntegerField(required=False, allow_null=True)
    fecha_emision = serializers.DateTimeField(required=False, allow_null=True)
    moneda = serializers.CharField(allow_blank=True, required=False)
    subtotal = serializers.DecimalField(max_digits=15, decimal_places=2, required=False)
    impuestos = serializers.DecimalField(max_digits=15, decimal_places=2, required=False)
    total = serializers.DecimalField(max_digits=15, decimal_places=2, required=False)
    emisor_nit = serializers.CharField(allow_blank=True, required=False)
    emisor_razon_social = serializers.CharField(allow_blank=True, required=False)
    receptor_nit = serializers.CharField(allow_blank=True, required=False)
    receptor_razon_social = serializers.CharField(allow_blank=True, required=False)
    cufe = serializers.CharField(allow_blank=True, required=False)
    qr_url = serializers.URLField(allow_blank=True, required=False)
    naturaleza = serializers.CharField(allow_blank=True, required=False)


class UploadUBLFileSerializer(serializers.Serializer):
    """Serializer para subir archivo XML UBL 2.1."""

    file = serializers.FileField(allow_empty_file=False, help_text="Archivo XML UBL 2.1")


# --- Serializers para ingesta por correo (Fase 6) ---
# Buzon, runs y candidatos se identifican por uuid (el CRM exponia PK enteros).


class _RangoFechasMixin:
    def validate(self, attrs):
        date_from, date_to = attrs.get("date_from"), attrs.get("date_to")
        if date_from and date_to and date_from > date_to:
            raise serializers.ValidationError(
                {"date_to": "La fecha final debe ser igual o posterior a la fecha inicial."}
            )
        return attrs


class MailIngestionRunCreateSerializer(_RangoFechasMixin, serializers.Serializer):
    """ "Procesar Bandeja Completa". Sin fechas: cursor incremental; con fechas: rango."""

    config_uuid = serializers.UUIDField(help_text="uuid de MailInboxConfig (activa)")
    limit_messages = serializers.IntegerField(
        required=False, min_value=1, max_value=500, default=50, help_text="Mensajes por lote"
    )
    date_from = serializers.DateField(required=False, default=None, allow_null=True)
    date_to = serializers.DateField(required=False, default=None, allow_null=True)


_FILTRO_REMITENTE = serializers.RegexField(
    r"^[A-Za-z0-9@._ -]{1,100}$",
    required=False,
    allow_null=True,
    allow_blank=True,
    default=None,
    help_text=(
        'Solo correos cuyo remitente o asunto mencionan este texto (p. ej. "siigo"). '
        "Vacio = el filtro por defecto del sistema (MAILDIGESTER_SENDER_FILTER)."
    ),
)


class MailIngestionSearchCreateSerializer(_RangoFechasMixin, serializers.Serializer):
    """Busqueda por rango de fechas con staging: las fechas son obligatorias."""

    config_uuid = serializers.UUIDField(help_text="uuid de MailInboxConfig (activa)")
    sender_filter = _FILTRO_REMITENTE
    rescan = serializers.BooleanField(
        required=False,
        default=False,
        help_text="Volver a descargar correos que la memoria de escaneo ya tiene completos.",
    )
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    limit_messages = serializers.IntegerField(
        required=False,
        min_value=1,
        max_value=500,
        default=50,
        help_text="Compatibilidad: el tope real es de ARCHIVOS por lote (MAILDIGESTER_MAX_FILES_PER_BATCH, 20).",
    )
    after_uid = serializers.IntegerField(
        required=False,
        min_value=0,
        default=None,
        allow_null=True,
        help_text="Continuar un rango despues de este UID (summary.resume_after_uid del lote anterior).",
    )


class MailIngestionReprocessCreateSerializer(serializers.Serializer):
    """Reprocesar desde los archivos exportados a disco (sin conectarse al correo)."""

    config_uuid = serializers.UUIDField(help_text="uuid de MailInboxConfig (activa)")


class MailIngestionScanCreateSerializer(_RangoFechasMixin, serializers.Serializer):
    """Escaneo completo por periodos: el motor parte el rango en meses y encadena los lotes."""

    config_uuid = serializers.UUIDField(help_text="uuid de MailInboxConfig (activa)")
    sender_filter = _FILTRO_REMITENTE
    rescan = serializers.BooleanField(
        required=False,
        default=False,
        help_text="Volver a descargar correos que la memoria de escaneo ya tiene completos.",
    )
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    tipo = serializers.ChoiceField(choices=["mes", "semana"], required=False, default="mes")


class MailAttachmentRecordSerializer(serializers.ModelSerializer):
    """Inventario por archivo de la ingesta por correo. Nunca expone la ruta en disco, solo si esta exportado."""

    buzon_uuid = serializers.UUIDField(source="mailbox_config.uuid", read_only=True)
    candidato_uuid = serializers.UUIDField(source="candidate.uuid", read_only=True, default=None)
    exportado = serializers.SerializerMethodField()

    class Meta:
        model = MailAttachmentRecord
        fields = (
            "uuid",
            "buzon_uuid",
            "candidato_uuid",
            "message_uid",
            "message_id_header",
            "received_at",
            "asunto",
            "remitente",
            "attachment_index",
            "member_path",
            "filename",
            "content_type",
            "size_bytes",
            "sha256",
            "outcome",
            "reason",
            "documents_found",
            "detected_type",
            "detected_number",
            "detected_cufe",
            "exportado",
            "times_seen",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_exportado(self, obj) -> bool:
        return bool(obj.stored_path)


class MailIngestionRunListSerializer(serializers.ModelSerializer):
    class Meta:
        model = MailIngestionRun
        fields = ("uuid", "started_at", "finished_at", "status", "naturaleza", "counts")
        read_only_fields = fields


class MailIngestionRunDetailSerializer(serializers.ModelSerializer):
    """Polling de progreso: status/counts/summary/search_criteria."""

    class Meta:
        model = MailIngestionRun
        fields = (
            "uuid",
            "started_at",
            "finished_at",
            "status",
            "naturaleza",
            "counts",
            "summary",
            "search_criteria",
        )
        read_only_fields = fields


class DocumentProcessingSerializer(serializers.ModelSerializer):
    """Detalle por documento de un run; sin contenido del documento."""

    class Meta:
        model = DocumentProcessing
        fields = (
            "filename",
            "document_type",
            "handler",
            "domain",
            "status",
            "numero",
            "error_message",
            "created_at",
        )
        read_only_fields = fields


class MailIngestionCandidateSerializer(serializers.ModelSerializer):
    """Archivo registrado (bandeja o historial). Nunca expone xml_text ni dto (el XML tiene endpoint propio)."""

    cargable = serializers.SerializerMethodField(
        help_text="Se puede seleccionar y cargar a Facturas"
    )
    motivo_no_cargable = serializers.SerializerMethodField()
    factura_uuid = serializers.SerializerMethodField()

    aviso = serializers.SerializerMethodField(
        help_text="Advertencia para el usuario (no impide cargar): p. ej. documento de un tercero"
    )

    def get_aviso(self, obj) -> str | None:
        if obj.status == MailIngestionCandidate.Status.REQUIRES_REVIEW:
            return (
                "No se pudo confirmar que sea de la empresa (tercero o NIT ambiguo). "
                "Usted decide: si lo carga queda sin naturaleza (Revisar); si no, retírelo."
            )
        return None

    def get_cargable(self, obj) -> bool:
        return obj.status in MailIngestionCandidate.CARGABLES

    def get_motivo_no_cargable(self, obj) -> str | None:
        if obj.status in MailIngestionCandidate.CARGABLES:
            return None
        return f"No se puede cargar un documento en estado {obj.status}."

    def get_factura_uuid(self, obj) -> str | None:
        return str(obj.factura.uuid) if obj.factura_id else None

    class Meta:
        model = MailIngestionCandidate
        fields = (
            "uuid",
            "aviso",
            "message_uid",
            "message_id_header",
            "attachment_index",
            "size_bytes",
            "last_seen_at",
            "acted_at",
            "cargable",
            "motivo_no_cargable",
            "factura_uuid",
            "received_at",
            "asunto",
            "remitente",
            "source_filename",
            "internal_filename",
            "numero",
            "fecha_emision",
            "emisor_nit",
            "emisor_razon_social",
            "receptor_nit",
            "receptor_razon_social",
            "total",
            "moneda",
            "cufe",
            "belongs_to_tenant",
            "validation_message",
            "status",
        )
        read_only_fields = fields


class ImportSelectedCandidatesSerializer(serializers.Serializer):
    """Solo uuids: el servidor re-valida y re-parsea cada candidato."""

    candidate_uuids = serializers.ListField(child=serializers.UUIDField(), min_length=1)


class NotaCreditoListSerializer(serializers.ModelSerializer):
    """
    Serializer mínimo para listado de notas crédito.

    # WARNING: OPTIMIZACIÓN: Sin xml_content (artefacto pesado).
    [OK] Solo campos esenciales para tabla.
    """

    factura_numero = serializers.CharField(source="factura.numero", read_only=True)
    factura_cufe = serializers.CharField(source="factura.cufe", read_only=True)

    class Meta:
        model = NotaCredito
        fields = (
            "id",
            "numero",
            "cude",
            "fecha_emision",
            "moneda",
            "subtotal",
            "impuestos",
            "total",
            "motivo",
            "ref_factura_numero",
            "ref_factura_cufe",
            "factura_numero",
            "factura_cufe",
            "created_at",
        )
        read_only_fields = fields


class ItemNotaCreditoSerializer(serializers.ModelSerializer):
    """
    Serializer de solo lectura para ItemNotaCredito (v3.27). Las NC se crean
    unicamente via importacion XML (mismo criterio que ItemFactura/NotaCredito),
    por lo que no expone escritura -- ver NotaCreditoViewSet (POST/PUT/PATCH
    bloqueados).
    """

    class Meta:
        model = ItemNotaCredito
        fields = (
            "id",
            "uuid",
            "linea_id",
            "codigo",
            "descripcion",
            "cantidad",
            "unidad_medida",
            "valor_unitario",
            "porcentaje_iva",
            "valor_iva",
            "subtotal",
            "total",
            "es_servicio",
            "orden",
            "item_inventario_uuid",
            "item_inventario_tipo",
            "item_inventario_codigo",
        )
        read_only_fields = fields


class NotaCreditoDetailSerializer(serializers.ModelSerializer):
    """
    Serializer de detalle para nota crédito.

    # WARNING: OPTIMIZACIÓN: NO incluye xml_content (artefacto pesado).
    [OK] El XML se expone en endpoint dedicado /xml/
    """

    factura_numero = serializers.CharField(source="factura.numero", read_only=True)
    factura_cufe = serializers.CharField(source="factura.cufe", read_only=True)
    factura_id = serializers.IntegerField(source="factura.id", read_only=True)
    items = ItemNotaCreditoSerializer(many=True, read_only=True)

    class Meta:
        model = NotaCredito
        fields = (
            "id",
            "numero",
            "cude",
            "fecha_emision",
            "moneda",
            "subtotal",
            "impuestos",
            "total",
            "motivo",
            "ref_factura_numero",
            "ref_factura_cufe",
            "factura_id",
            "factura_numero",
            "factura_cufe",
            "items",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class FacturaImportRowSerializer(serializers.ModelSerializer):
    """
    Fila de un lote de importacion de listado DIAN (PLAN_FACTURAS_IMPORTACION_
    LISTADOS_DIAN_CSV_XLS_XLSX_LOOP.md LOOP 4). Solo lectura -- las filas se
    crean/transicionan via el flujo preview/validate/commit, nunca por POST
    directo a este serializer.
    """

    matched_factura_uuid = serializers.UUIDField(
        source="matched_factura.uuid", read_only=True, allow_null=True
    )
    matched_factura_numero = serializers.CharField(
        source="matched_factura.numero", read_only=True, allow_null=True
    )

    class Meta:
        model = FacturaImportRow
        fields = (
            "uuid",
            "row_number",
            "normalized_data",
            "status",
            "match_type",
            "matched_factura_uuid",
            "matched_factura_numero",
            "error_code",
            "error_message",
            "created_at",
        )
        read_only_fields = fields


class FacturaImportBatchSerializer(serializers.ModelSerializer):
    """Resumen de un lote de importacion de listado DIAN (LOOP 4/9: estado + progreso)."""

    class Meta:
        model = FacturaImportBatch
        fields = (
            "uuid",
            "filename",
            "format",
            "source",
            "status",
            "rows_total",
            "rows_valid",
            "rows_invalid",
            "rows_created",
            "rows_matched",
            "rows_duplicate",
            "created_at",
            "finished_at",
            "metadata",
        )
        read_only_fields = fields


class CatalogoItemInventarioSerializer(serializers.Serializer):
    """
    Serializer de salida para items del catalogo unificado de inventario.
    """

    uuid = serializers.UUIDField(read_only=True)
    codigo = serializers.CharField(read_only=True)
    nombre = serializers.CharField(read_only=True)
    precio_venta = serializers.FloatField(read_only=True)
    tipo = serializers.CharField(read_only=True)
