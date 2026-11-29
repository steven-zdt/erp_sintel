"""
Serializers para la app contabilidad.

WARNING: v2.37: Alineado con LIST_FIELDS y DETAIL_FIELDS del service.
WARNING: NORMATIVA: Cumple con "Norma General de Exposición de Datos (Proyecto SINTEL)"
- Separación ListSerializer vs DetailSerializer
- Campos explícitos (NO __all__)
- Mínima exposición de datos

Referencia: https://www.django-rest-framework.org/api-guide/serializers/
"""

from decimal import Decimal

from rest_framework import serializers

from apps.contabilidad.models import (
    TIPO_TERCERO_CHOICES,
    AsientoContable,
    BitacoraPeriodo,
    CatalogoMaestroNIIF,
    ConfiguracionRetenciones,
    CuentaContable,
    LineaPlantilla,
    MovimientoContable,
    PeriodoContable,
    PlantillaContable,
    Retencion,
    TipoComprobante,
)
from apps.contabilidad.services.selectors import (
    ASIENTO_DETAIL_FIELDS,
    ASIENTO_LIST_FIELDS,
    CUENTA_DETAIL_FIELDS,
    CUENTA_LIST_FIELDS,
    PERIODO_DETAIL_FIELDS,
    PERIODO_LIST_FIELDS,
    PLANTILLA_DETAIL_FIELDS,
    PLANTILLA_LIST_FIELDS,
    descripcion_documento_origen,
)


class CuentaContableListSerializer(serializers.ModelSerializer):
    """
    Serializer mínimo para listado de cuentas contables.

    WARNING: v2.37: Alineado con CUENTA_LIST_FIELDS del service.
    """

    class Meta:
        model = CuentaContable
        fields = CUENTA_LIST_FIELDS
        read_only_fields = ["id", "created_at"]


class CuentaContableDetailSerializer(serializers.ModelSerializer):
    """
    Serializer completo para detalle de cuenta contable.

    WARNING: v2.37: Alineado con CUENTA_DETAIL_FIELDS del service.
    WARNING: v2.61: Incluye catalogo_referencia anidado para mostrar información del catálogo NIIF.
    """

    catalogo_referencia_detalle = serializers.SerializerMethodField()

    class Meta:
        model = CuentaContable
        fields = tuple(CUENTA_DETAIL_FIELDS) + (
            "catalogo_referencia",
            "catalogo_referencia_detalle",
        )
        read_only_fields = ["id", "created_at"]

    def validate_codigo(self, value):
        value = (value or "").strip()
        if not value or not value.isalnum():
            raise serializers.ValidationError(
                "El codigo solo admite letras y numeros, sin espacios."
            )
        return value

    def validate_nivel(self, value):
        if not 1 <= value <= 6:
            raise serializers.ValidationError("El nivel debe estar entre 1 y 6.")
        return value

    def get_catalogo_referencia_detalle(self, obj) -> dict | None:
        """Retorna información detallada del catálogo NIIF si existe referencia."""
        try:
            if obj.catalogo_referencia:
                return CatalogoMaestroNIIFNestedSerializer(obj.catalogo_referencia).data
        except Exception as e:
            # WARNING: Manejar errores silenciosamente para evitar 500 en detalle
            print(f"Error al serializar catalogo_referencia: {e}")
        return None


class MovimientoContableListSerializer(serializers.ModelSerializer):
    """
    Serializer mínimo para listado de movimientos contables.

    WARNING: NORMATIVA: Incluye campos básicos de terceros para trazabilidad.
    """

    # WARNING: BUGFIX: cuenta.nombre/cuenta.codigo via source= dejaba estos
    # campos ausentes del JSON (DRF SkipField silencioso) para todo movimiento
    # creado por Contabilizador -- solo llena cuenta_codigo (string), nunca el
    # FK legacy `cuenta`. SerializerMethodField con fallback explicito.
    cuenta_nombre = serializers.SerializerMethodField()
    cuenta_codigo = serializers.SerializerMethodField()
    tercero_nit = serializers.CharField(read_only=True)
    tercero_razon_social = serializers.CharField(read_only=True)

    def get_cuenta_nombre(self, obj) -> str | None:
        if obj.cuenta:
            return obj.cuenta.nombre
        return obj.descripcion or "Cuenta no especificada"

    def get_cuenta_codigo(self, obj) -> str | None:
        if obj.cuenta:
            return obj.cuenta.codigo
        return obj.cuenta_codigo or "SIN_CUENTA"

    class Meta:
        model = MovimientoContable
        fields = (
            "id",
            "asiento",
            "cuenta",
            "cuenta_nombre",
            "cuenta_codigo",
            "orden",
            "debe",
            "haber",
            "descripcion",
            "tipo_tercero",
            "tercero_nit",
            "tercero_razon_social",
        )
        read_only_fields = ["id"]


class MovimientoContableDetailSerializer(serializers.ModelSerializer):
    """
    Serializer completo para detalle de movimiento contable.

    WARNING: NORMATIVA: Incluye campos de terceros y tributarios según normativa colombiana.
    """

    cuenta_nombre = serializers.SerializerMethodField()
    cuenta_codigo = serializers.CharField(required=False, allow_null=True)

    # WARNING: NORMATIVA: Campos de terceros (opcionales inicialmente para compatibilidad)
    tipo_tercero = serializers.ChoiceField(
        choices=TIPO_TERCERO_CHOICES, required=False, allow_null=True, allow_blank=True
    )
    tercero_id = serializers.IntegerField(required=False, allow_null=True)
    tercero_nit = serializers.CharField(
        max_length=32, required=False, allow_null=True, allow_blank=True
    )
    tercero_razon_social = serializers.CharField(
        max_length=200, required=False, allow_null=True, allow_blank=True
    )

    # WARNING: NORMATIVA: Campos tributarios (read-only, se calculan automáticamente)
    base_iva = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    iva_generado = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    iva_descontable = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    retefuente = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    reteica = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    # Resumen legible de los valores tributarios no-cero del movimiento (para la tabla
    # de movimientos del editor/detalle: "que registre valores reales").
    impuestos_detalle = serializers.SerializerMethodField()

    def get_cuenta_nombre(self, obj) -> str | None:
        # WARNING: BUGFIX: devolver cuenta_codigo (un codigo PUC) como si fuera
        # el nombre confundia al usuario -- fallback correcto es descripcion.
        if obj.cuenta:
            return obj.cuenta.nombre
        return obj.descripcion or "Cuenta no especificada"

    def get_impuestos_detalle(self, obj) -> str:
        partes = []
        if obj.iva_generado:
            partes.append(f"IVA gen. ${obj.iva_generado:,.0f}")
        if obj.iva_descontable:
            partes.append(f"IVA desc. ${obj.iva_descontable:,.0f}")
        if obj.retefuente:
            partes.append(f"ReteFuente ${obj.retefuente:,.0f}")
        if obj.reteica:
            partes.append(f"ReteICA ${obj.reteica:,.0f}")
        if obj.base_iva:
            partes.append(f"base ${obj.base_iva:,.0f}")
        return " · ".join(partes)

    class Meta:
        model = MovimientoContable
        fields = (
            "id",
            "asiento",
            "cuenta",
            "cuenta_nombre",
            "cuenta_codigo",
            "orden",
            "debe",
            "haber",
            "descripcion",
            # Campos nuevos de normativa
            "tipo_tercero",
            "tercero_id",
            "tercero_nit",
            "tercero_razon_social",
            "base_iva",
            "iva_generado",
            "iva_descontable",
            "retefuente",
            "reteica",
            "impuestos_detalle",
        )
        read_only_fields = [
            "id",
            "base_iva",
            "iva_generado",
            "iva_descontable",
            "retefuente",
            "reteica",
            "impuestos_detalle",
        ]


class CuentaContableListDTSerializer(serializers.ModelSerializer):
    """
    Serializer mínimo para DataTables server-side de cuentas contables.

    WARNING: v2.37: Alineado con CUENTA_LIST_FIELDS del service.
    WARNING: ELIMINADO v2.61: DataTables fue migrado a Tabulator. Este serializer se mantiene solo para compatibilidad histórica.
    """

    class Meta:
        model = CuentaContable
        fields = CUENTA_LIST_FIELDS
        read_only_fields = ("id", "created_at")


class AsientoContableListSerializer(serializers.ModelSerializer):
    """
    Serializer mínimo para listado de asientos contables (Tabulator v2.40).

    WARNING: v2.60: Alineado con ASIENTO_LIST_FIELDS del service.
    WARNING: OPTIMIZACIÓN: Solo campos necesarios para la tabla.
    WARNING: Zero Waste: Incluye campo aplanado movimientos_count para evitar N+1.
    """

    movimientos_count = serializers.SerializerMethodField()
    cuadratura = serializers.SerializerMethodField()

    class Meta:
        model = AsientoContable
        fields = tuple(ASIENTO_LIST_FIELDS) + ("movimientos_count", "cuadratura")
        read_only_fields = [
            "id",
            "total_debe",
            "total_haber",
            "created_at",
            "movimientos_count",
            "cuadratura",
        ]

    def get_movimientos_count(self, obj) -> int:
        """Conteo de movimientos usando prefetch_related para evitar N+1."""
        if hasattr(obj, "movimientos"):
            # Si ya está prefetch_related, usar len()
            return (
                obj.movimientos.count()
                if hasattr(obj.movimientos, "count")
                else len(obj.movimientos)
            )
        # Fallback: consulta directa (no debería ocurrir si qs_asiento_list usa prefetch_related)
        return obj.movimientos.count()

    def get_cuadratura(self, obj) -> bool:
        """Indica si el asiento está cuadrado (debe == haber)."""
        diferencia = abs(float(obj.total_debe) - float(obj.total_haber))
        return diferencia < 0.01  # Tolerancia para errores de punto flotante


class AsientoContableListDTSerializer(serializers.ModelSerializer):
    """
    Serializer mínimo para DataTables server-side de asientos contables.

    WARNING: v2.37: Alineado con ASIENTO_LIST_FIELDS del service.
    WARNING: ELIMINADO v2.61: DataTables fue migrado a Tabulator. Este serializer se mantiene solo para compatibilidad histórica.
    """

    class Meta:
        model = AsientoContable
        fields = ASIENTO_LIST_FIELDS
        read_only_fields = ["id", "total_debe", "total_haber", "created_at"]


# ═══════════════════════════════════════════════════════════════
# TIPOS DE COMPROBANTE - Serializers (v3.5)
# ═══════════════════════════════════════════════════════════════


class TipoComprobanteListSerializer(serializers.ModelSerializer):
    """Serializer mínimo para listado de tipos de comprobante."""

    class Meta:
        model = TipoComprobante
        fields = ("id", "uuid", "codigo", "nombre", "prefijo", "activa")
        read_only_fields = ("id", "uuid")


class TipoComprobanteDetailSerializer(serializers.ModelSerializer):
    """Serializer completo para detalle de tipo de comprobante."""

    class Meta:
        model = TipoComprobante
        fields = (
            "id",
            "uuid",
            "codigo",
            "nombre",
            "prefijo",
            "consecutivo_actual",
            "activa",
            "created_at",
        )
        read_only_fields = ("id", "uuid", "created_at")


class AsientoContableDetailSerializer(serializers.ModelSerializer):
    """
    Serializer completo para detalle de asiento contable.

    WARNING: v2.37: Alineado con ASIENTO_DETAIL_FIELDS del service.
    WARNING: NORMATIVA: Incluye campos de comprobante para trazabilidad.
    """

    tipo_comprobante_ref_detalle = TipoComprobanteListSerializer(
        source="tipo_comprobante_ref", read_only=True
    )
    movimientos = MovimientoContableDetailSerializer(many=True, read_only=True)
    aprobado_por_nombre = serializers.SerializerMethodField()
    creado_por_nombre = serializers.SerializerMethodField()
    tiene_documento = serializers.SerializerMethodField()
    documento_origen = serializers.SerializerMethodField()

    class Meta:
        model = AsientoContable
        fields = tuple(ASIENTO_DETAIL_FIELDS) + (
            "documento_origen",
            "aprobado_por_nombre",
            "movimientos",
            "tipo_comprobante_ref",
            "tipo_comprobante_ref_detalle",
            "creado_por",
            "creado_por_nombre",
            "tiene_documento",
        )
        read_only_fields = [
            "numero_comprobante",
            "creado_por",
            "id",
            "total_debe",
            "total_haber",
            "aprobado_por",
            "fecha_aprobacion",
            "created_at",
            "updated_at",
        ]

    def get_aprobado_por_nombre(self, obj) -> str | None:
        """Quien aprobo el asiento (None si se aprobo antes del rastro o no esta aprobado)."""
        return self._nombre(obj.aprobado_por)

    def get_creado_por_nombre(self, obj) -> str | None:
        """Quien lo creo (None en los de la integracion automatica y en el historico)."""
        return self._nombre(obj.creado_por)

    def get_tiene_documento(self, obj) -> bool:
        """Si viene de un documento se puede generar de nuevo."""
        return obj.documento_origen_id is not None

    def get_documento_origen(self, obj) -> str | None:
        """Que documento origino el asiento (None si no tiene)."""
        return descripcion_documento_origen(obj)

    @staticmethod
    def _nombre(perfil) -> str | None:
        if perfil is None:
            return None
        usuario = perfil.user
        return usuario.get_full_name() or usuario.email

    def validate(self, data):
        """
        Validación básica del serializer.

        WARNING: v2.60: Service Layer Pattern - Validaciones complejas (cuadratura, periodos cerrados)
        se realizan en el servicio (create_asiento, update_asiento).
        El serializer solo valida estructura básica de datos.
        """
        # La validación de cuadratura y periodos cerrados se hace en el servicio
        return data


# ═══════════════════════════════════════════════════════════════
# PERIODOS CONTABLES - Serializers (v2.61)
# ═══════════════════════════════════════════════════════════════


class PeriodoContableListSerializer(serializers.ModelSerializer):
    """
    Serializer mínimo para listado de periodos contables.

    WARNING: v2.61: Alineado con PERIODO_LIST_FIELDS del service.
    """

    estado_display = serializers.CharField(source="get_estado_display", read_only=True)

    class Meta:
        model = PeriodoContable
        fields = list(PERIODO_LIST_FIELDS) + ["estado_display"]
        read_only_fields = ["id", "uuid", "created_at"]


class BitacoraPeriodoSerializer(serializers.ModelSerializer):
    accion_display = serializers.CharField(source="get_accion_display", read_only=True)
    usuario_nombre = serializers.SerializerMethodField()

    class Meta:
        model = BitacoraPeriodo
        fields = ["accion", "accion_display", "motivo", "detalle", "usuario_nombre", "created_at"]
        read_only_fields = fields

    def get_usuario_nombre(self, obj) -> str | None:
        return _nombre_perfil(obj.usuario)


def _nombre_perfil(perfil) -> str | None:
    if not perfil:
        return None
    user = perfil.user
    return f"{user.first_name} {user.last_name}".strip() or user.email


class ReaperturaPeriodoSerializer(serializers.Serializer):
    """Entrada de la reapertura formal de un periodo cerrado."""

    motivo = serializers.CharField(min_length=10)


class AprobacionInformeSerializer(serializers.Serializer):
    """Entrada de la aprobacion del informe de un periodo cerrado."""

    preparado_por = serializers.CharField(min_length=3, max_length=180)
    certificado_por = serializers.CharField(required=False, allow_blank=True, max_length=180)
    tarjeta_profesional = serializers.CharField(required=False, allow_blank=True, max_length=40)
    observaciones = serializers.CharField(required=False, allow_blank=True, max_length=500)


class AnulacionInformeSerializer(serializers.Serializer):
    """Entrada de la anulacion de una aprobacion."""

    motivo = serializers.CharField(min_length=10)


class CierreAnualSerializer(serializers.Serializer):
    """Entrada del cierre anual."""

    anio = serializers.IntegerField(min_value=2000, max_value=2100)
    excepcion_conciliacion = serializers.CharField(required=False, allow_blank=True)


class PeriodoContableDetailSerializer(serializers.ModelSerializer):
    """
    Serializer completo para detalle de periodo contable.

    WARNING: v2.61: Alineado con PERIODO_DETAIL_FIELDS del service.
    """

    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    cerrado_por_nombre = serializers.SerializerMethodField()
    bitacora = BitacoraPeriodoSerializer(many=True, read_only=True)

    class Meta:
        model = PeriodoContable
        fields = list(PERIODO_DETAIL_FIELDS) + [
            "estado_display",
            "cerrado_por_nombre",
            "bitacora",
        ]
        read_only_fields = ["id", "uuid", "created_at", "updated_at"]

    def get_cerrado_por_nombre(self, obj) -> str | None:
        """Retorna el nombre del usuario que cerró el periodo."""
        return _nombre_perfil(obj.cerrado_por)


# ═══════════════════════════════════════════════════════════════
# CATÁLOGO MAESTRO NIIF - Serializers
# ═══════════════════════════════════════════════════════════════


class CatalogoMaestroNIIFListSerializer(serializers.ModelSerializer):
    """
    Serializer mínimo para listado del Catálogo Maestro NIIF.

    WARNING: v2.61: Catálogo oficial NIIF Colombia (SSoT).
    WARNING: POLÍTICA: Solo lectura - Los datos se auto-setean desde choices.py.
    """

    tipo_cuenta = serializers.SerializerMethodField()

    class Meta:
        model = CatalogoMaestroNIIF
        fields = ("id", "codigo", "nombre", "nivel", "naturaleza", "tipo_cuenta", "activa")
        read_only_fields = ("id", "nombre", "nivel", "naturaleza", "tipo_cuenta", "created_at")

    def get_tipo_cuenta(self, obj) -> str:
        """Retorna el tipo de cuenta basado en el primer dígito del código."""
        return obj.get_tipo_cuenta()


class CatalogoMaestroNIIFDetailSerializer(serializers.ModelSerializer):
    """
    Serializer completo para detalle del Catálogo Maestro NIIF.

    WARNING: v2.61: Catálogo oficial NIIF Colombia (SSoT).
    WARNING: POLÍTICA: Solo lectura - Los datos se auto-setean desde choices.py.
    """

    tipo_cuenta = serializers.SerializerMethodField()
    cuentas_vinculadas_count = serializers.SerializerMethodField()

    class Meta:
        model = CatalogoMaestroNIIF
        fields = (
            "id",
            "codigo",
            "nombre",
            "nivel",
            "naturaleza",
            "tipo_cuenta",
            "activa",
            "created_at",
            "cuentas_vinculadas_count",
        )
        read_only_fields = ("id", "nombre", "nivel", "naturaleza", "tipo_cuenta", "created_at")

    def get_tipo_cuenta(self, obj) -> str:
        """Retorna el tipo de cuenta basado en el primer dígito del código."""
        return obj.get_tipo_cuenta()

    def get_cuentas_vinculadas_count(self, obj) -> int:
        """Retorna el número de cuentas vinculadas a esta cuenta del catálogo."""
        return obj.cuentas_vinculadas.count()


class CatalogoMaestroNIIFNestedSerializer(serializers.ModelSerializer):
    """
    Serializer anidado para mostrar información del catálogo en CuentaContable.

    WARNING: v2.61: Usado en CuentaContableDetailSerializer para mostrar la referencia NIIF.
    """

    tipo_cuenta = serializers.SerializerMethodField()

    class Meta:
        model = CatalogoMaestroNIIF
        fields = ("id", "codigo", "nombre", "nivel", "naturaleza", "tipo_cuenta")
        read_only_fields = fields

    def get_tipo_cuenta(self, obj) -> str:
        """Retorna el tipo de cuenta basado en el primer dígito del código."""
        return obj.get_tipo_cuenta()


# ============================================================================
# SERIALIZERS FLUJO MANUAL ON-DEMAND
# ============================================================================


class DocumentoPendienteSerializer(serializers.Serializer):
    """Representacion unificada de Factura o DocumentoSoporte pendiente de contabilizar."""

    tipo_doc = serializers.CharField()
    app_label = serializers.CharField()
    modelo = serializers.CharField()
    documento_id = serializers.IntegerField()
    numero = serializers.CharField()
    fecha = serializers.DateField()
    tercero_nit = serializers.CharField()
    tercero_nombre = serializers.CharField()
    subtotal = serializers.DecimalField(max_digits=15, decimal_places=2)
    impuestos = serializers.DecimalField(max_digits=15, decimal_places=2)
    total = serializers.DecimalField(max_digits=15, decimal_places=2)
    estado = serializers.CharField()
    modalidad_iva = serializers.CharField(required=False, allow_blank=True)
    bloqueo = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text="Por que no se contabiliza todavia (p. ej. modalidad del IVA AIU por confirmar).",
    )


class LineaManualInputSerializer(serializers.Serializer):
    """Una linea del asiento manual: cuenta PUC + montos DEBE/HABER."""

    cuenta_codigo = serializers.CharField(max_length=20)
    debe = serializers.DecimalField(
        max_digits=15, decimal_places=2, default=Decimal("0"), min_value=Decimal("0")
    )
    haber = serializers.DecimalField(
        max_digits=15, decimal_places=2, default=Decimal("0"), min_value=Decimal("0")
    )
    descripcion = serializers.CharField(
        max_length=255, allow_blank=True, required=False, default=""
    )
    tercero_nit = serializers.CharField(max_length=32, allow_blank=True, required=False, default="")
    tercero_razon_social = serializers.CharField(
        max_length=200, allow_blank=True, required=False, default=""
    )

    def validate(self, data):
        if data.get("debe", Decimal("0")) == Decimal("0") and data.get(
            "haber", Decimal("0")
        ) == Decimal("0"):
            raise serializers.ValidationError("Cada linea debe tener debe > 0 o haber > 0.")
        if data.get("debe", Decimal("0")) > Decimal("0") and data.get(
            "haber", Decimal("0")
        ) > Decimal("0"):
            raise serializers.ValidationError(
                "Una linea no puede tener debe Y haber simultaneamente."
            )
        return data


class ContabilizarManualInputSerializer(serializers.Serializer):
    """Payload del POST /contabilizar-manual/."""

    app_label = serializers.ChoiceField(choices=["facturas", "gastos", "empleados", "inventario"])
    modelo = serializers.ChoiceField(
        choices=[
            "Factura",
            "DocumentoSoporte",
            "Devengo",
            "MovimientoInventario",
            "HistorialServicio",
        ]
    )
    documento_id = serializers.IntegerField(min_value=1)
    documento_numero = serializers.CharField(max_length=50)
    tipo_comprobante_id = serializers.IntegerField(required=True)
    periodo_uuid = serializers.UUIDField(required=True)
    fecha = serializers.DateField()
    descripcion = serializers.CharField(max_length=500)
    lineas = LineaManualInputSerializer(many=True)

    def validate_lineas(self, value):
        if len(value) < 2:
            raise serializers.ValidationError("El asiento debe tener al menos 2 lineas.")
        return value


# ============================================================================
# REPORTES
# ============================================================================


class SituacionFinancieraInputSerializer(serializers.Serializer):
    """Estado de Situacion Financiera: fecha de corte y, opcionalmente, la del comparativo."""

    corte = serializers.DateField()
    comparar_con = serializers.DateField(
        required=False, help_text="Por defecto, el mismo dia del año anterior."
    )
    sin_comparativo = serializers.BooleanField(required=False, default=False)
    detalle = serializers.BooleanField(
        required=False, default=False, help_text="Incluye las cuentas del PUC de cada rubro."
    )


class ConciliacionesInputSerializer(serializers.Serializer):
    """Conciliaciones internas a una fecha de corte."""

    corte = serializers.DateField()


class AprobarAsientosMesInputSerializer(serializers.Serializer):
    """Aprobacion masiva de los asientos en BORRADOR de un mes. Sin `confirmar` solo muestra lo que se aprobaria."""

    periodo = serializers.RegexField(r"^\d{4}-(0[1-9]|1[0-2])$", help_text="Mes, formato AAAA-MM.")
    confirmar = serializers.BooleanField(required=False, default=False)


class EstadosFinancierosExportInputSerializer(serializers.Serializer):
    """Descarga del paquete de estados financieros (Excel o PDF) del año que termina en `corte`."""

    corte = serializers.DateField()
    formato = serializers.ChoiceField(choices=["xlsx", "pdf"], default="xlsx")
    sin_comparativo = serializers.BooleanField(required=False, default=False)


class EstadoResultadosNiifInputSerializer(serializers.Serializer):
    """Estado de Resultados NIIF: periodo y, opcionalmente, el periodo del comparativo."""

    fecha_inicio = serializers.DateField()
    fecha_fin = serializers.DateField()
    comparar_inicio = serializers.DateField(required=False)
    comparar_fin = serializers.DateField(required=False)
    sin_comparativo = serializers.BooleanField(required=False, default=False)
    detalle = serializers.BooleanField(required=False, default=False)

    def validate(self, data):
        if data["fecha_inicio"] > data["fecha_fin"]:
            raise serializers.ValidationError("fecha_inicio no puede ser posterior a fecha_fin.")
        desde, hasta = data.get("comparar_inicio"), data.get("comparar_fin")
        if bool(desde) != bool(hasta):
            raise serializers.ValidationError(
                "El comparativo necesita comparar_inicio y comparar_fin juntos."
            )
        if desde and desde > hasta:
            raise serializers.ValidationError(
                "comparar_inicio no puede ser posterior a comparar_fin."
            )
        return data


class ReporteFinancieroInputSerializer(serializers.Serializer):
    """Parámetros para generar reportes (Balance, P&G)."""

    fecha_inicio = serializers.DateField(required=False)
    fecha_fin = serializers.DateField(required=False)
    periodo = serializers.RegexField(
        r"^\d{4}-(0[1-9]|1[0-2])$",
        required=False,
        error_messages={"invalid": "Formato de periodo invalido. Use YYYY-MM."},
    )

    def validate(self, data):
        import calendar
        from datetime import date

        periodo = data.pop("periodo", None)
        if periodo:
            anio, mes = (int(x) for x in periodo.split("-"))
            data["fecha_inicio"] = date(anio, mes, 1)
            data["fecha_fin"] = date(anio, mes, calendar.monthrange(anio, mes)[1])
        if "fecha_inicio" not in data and "fecha_fin" not in data:
            # Sin rango explicito: el ejercicio (periodo de trabajo) de la peticion.
            from apps.core.ejercicios import rango_ejercicio_activo

            rango = rango_ejercicio_activo()
            if rango:
                data["fecha_inicio"], data["fecha_fin"] = rango
        if "fecha_inicio" not in data or "fecha_fin" not in data:
            raise serializers.ValidationError(
                "Indique `periodo` (YYYY-MM) o `fecha_inicio` y `fecha_fin`."
            )
        if data["fecha_inicio"] > data["fecha_fin"]:
            raise serializers.ValidationError(
                "La fecha de inicio no puede ser mayor a la fecha fin."
            )
        return data


class LibroAuxiliarInputSerializer(ReporteFinancieroInputSerializer):
    """Cuentas (y opcionalmente un tercero) del libro auxiliar; el rango, como en los demas reportes."""

    cuentas = serializers.RegexField(
        r"^\d{1,10}(\s*,\s*\d{1,10}){0,59}$",
        help_text="Codigos o prefijos de cuenta separados por coma, p. ej. 22,2335.",
        error_messages={"invalid": "Escriba codigos de cuenta separados por coma."},
    )
    tercero = serializers.RegexField(
        r"^(-|[A-Za-z0-9][A-Za-z0-9. -]{0,29})$",
        required=False,
        help_text='Documento del tercero, o "-" para los movimientos sin tercero.',
        error_messages={"invalid": 'Escriba el documento del tercero, o "-".'},
    )

    def validate_cuentas(self, valor):
        return [c.strip() for c in valor.split(",")]

    def validate(self, data):
        data = super().validate(data)
        if data["fecha_inicio"] > data["fecha_fin"]:
            raise serializers.ValidationError(
                {"fecha_fin": "La fecha final es anterior a la inicial."}
            )
        return data


class BalancePruebaOutputSerializer(serializers.Serializer):
    """Estructura de una fila del Balance de Prueba."""

    codigo = serializers.CharField()
    nombre = serializers.CharField()
    nivel = serializers.IntegerField()
    saldo_anterior = serializers.DecimalField(max_digits=15, decimal_places=2)
    debito = serializers.DecimalField(max_digits=15, decimal_places=2)
    credito = serializers.DecimalField(max_digits=15, decimal_places=2)
    nuevo_saldo = serializers.DecimalField(max_digits=15, decimal_places=2)


class RetencionTarifaSerializer(serializers.Serializer):
    """Una tarifa de retencion dentro de un tipo (la tarifa identifica el concepto del formulario)."""

    porcentaje = serializers.DecimalField(max_digits=6, decimal_places=3)
    documentos = serializers.IntegerField()
    base = serializers.DecimalField(max_digits=18, decimal_places=2)
    monto = serializers.DecimalField(max_digits=18, decimal_places=2)


class RetencionConceptoSerializer(serializers.Serializer):
    concepto = serializers.CharField()
    documentos = serializers.IntegerField()
    base = serializers.DecimalField(max_digits=18, decimal_places=2)
    monto = serializers.DecimalField(max_digits=18, decimal_places=2)


class RetencionTipoSerializer(serializers.Serializer):
    base = serializers.DecimalField(max_digits=18, decimal_places=2)
    monto = serializers.DecimalField(max_digits=18, decimal_places=2)
    por_tarifa = RetencionTarifaSerializer(many=True)
    por_concepto = RetencionConceptoSerializer(many=True)
    sin_clasificar = serializers.IntegerField()


class RetencionCuadreSerializer(serializers.Serializer):
    tipo = serializers.CharField()
    cuenta = serializers.CharField()
    total_retenciones = serializers.DecimalField(max_digits=18, decimal_places=2)
    saldo_cuenta = serializers.DecimalField(max_digits=18, decimal_places=2)
    diferencia = serializers.DecimalField(max_digits=18, decimal_places=2)


class ClasificarRetencionesInputSerializer(serializers.Serializer):
    """Entrada de `retenciones/clasificar/`: el lote se elige por `uuids` o por tarifa."""

    concepto = serializers.ChoiceField(
        choices=Retencion.CONCEPTO_RETENCION_CHOICES,
        allow_blank=True,
        help_text="Concepto a asignar; vacío para quitarlo.",
    )
    uuids = serializers.ListField(child=serializers.UUIDField(), required=False, allow_empty=False)
    porcentaje = serializers.DecimalField(
        max_digits=6, decimal_places=3, required=False, min_value=0, max_value=100
    )
    naturaleza = serializers.ChoiceField(choices=["COMPRA", "VENTA"], default="COMPRA")
    fecha_inicio = serializers.DateField(required=False)
    fecha_fin = serializers.DateField(required=False)
    solo_sin_clasificar = serializers.BooleanField(default=True)

    def validate(self, data):
        if not data.get("uuids") and data.get("porcentaje") is None:
            raise serializers.ValidationError("Indique `uuids` o `porcentaje`.")
        if bool(data.get("fecha_inicio")) != bool(data.get("fecha_fin")):
            raise serializers.ValidationError("Indique `fecha_inicio` y `fecha_fin` juntas.")
        return data


class ClasificarRetencionesOutputSerializer(serializers.Serializer):
    actualizadas = serializers.IntegerField()


class RetencionesDeclaracionOutputSerializer(serializers.Serializer):
    """Retenciones del periodo para el F-350 y su cuadre con el PUC."""

    fecha_inicio = serializers.DateField()
    fecha_fin = serializers.DateField()
    practicadas = serializers.DictField(child=RetencionTipoSerializer())
    sufridas = serializers.DictField(child=RetencionTipoSerializer())
    cuadre = RetencionCuadreSerializer(many=True)


class LibroAuxiliarMovimientoSerializer(serializers.Serializer):
    fecha = serializers.DateField()
    asiento_uuid = serializers.UUIDField()
    asiento = serializers.CharField()
    comprobante = serializers.CharField(allow_blank=True)
    cuenta = serializers.CharField()
    cuenta_nombre = serializers.CharField(allow_blank=True)
    tercero_nit = serializers.CharField(allow_blank=True)
    tercero = serializers.CharField(allow_blank=True)
    descripcion = serializers.CharField(allow_blank=True)
    documento = serializers.CharField(allow_blank=True)
    debe = serializers.DecimalField(max_digits=18, decimal_places=2)
    haber = serializers.DecimalField(max_digits=18, decimal_places=2)
    saldo = serializers.DecimalField(max_digits=18, decimal_places=2)


class LibroAuxiliarOutputSerializer(serializers.Serializer):
    """Libro auxiliar de una o varias cuentas, con saldo corrido."""

    fecha_inicio = serializers.DateField()
    fecha_fin = serializers.DateField()
    cuentas = serializers.CharField()
    tercero = serializers.CharField(allow_blank=True)
    naturaleza = serializers.CharField()
    saldo_anterior = serializers.DecimalField(max_digits=18, decimal_places=2)
    movimientos = LibroAuxiliarMovimientoSerializer(many=True)
    total_debe = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_haber = serializers.DecimalField(max_digits=18, decimal_places=2)
    saldo_final = serializers.DecimalField(max_digits=18, decimal_places=2)


class AuxiliarTotalesSerializer(serializers.Serializer):
    ingresos = serializers.DecimalField(max_digits=18, decimal_places=2)
    costos_gastos = serializers.DecimalField(max_digits=18, decimal_places=2)
    retenciones_practicadas = serializers.DecimalField(max_digits=18, decimal_places=2)
    retenciones_sufridas = serializers.DecimalField(max_digits=18, decimal_places=2)
    saldo_cxc = serializers.DecimalField(max_digits=18, decimal_places=2)
    saldo_cxp = serializers.DecimalField(max_digits=18, decimal_places=2)


class AuxiliarTerceroSerializer(AuxiliarTotalesSerializer):
    nit = serializers.CharField()
    razon_social = serializers.CharField(allow_blank=True)


class AuxiliarTercerosOutputSerializer(serializers.Serializer):
    """Auxiliar por tercero para preparar la informacion exogena."""

    fecha_inicio = serializers.DateField()
    fecha_fin = serializers.DateField()
    terceros = AuxiliarTerceroSerializer(many=True)
    totales = AuxiliarTotalesSerializer()
    sin_tercero = AuxiliarTotalesSerializer()


class EstadoResultadosDetalleSerializer(serializers.Serializer):
    """Fila de detalle para ingresos, gastos o costos."""

    codigo = serializers.CharField()
    nombre = serializers.CharField()
    valor = serializers.DecimalField(max_digits=15, decimal_places=2)


class EstadoResultadosOutputSerializer(serializers.Serializer):
    """Estructura completa del Estado de Resultados."""

    ingresos = EstadoResultadosDetalleSerializer(many=True)
    gastos = EstadoResultadosDetalleSerializer(many=True)
    costos = EstadoResultadosDetalleSerializer(many=True)
    totales = serializers.DictField()


# ============================================================================
# RETENCIONES (v3.7.1)
# ============================================================================


class ConfiguracionRetencionesListSerializer(serializers.ModelSerializer):
    """
    Serializer mínimo para listado de configuraciones de retenciones.
    """

    clase_meta = None

    class Meta:
        model = ConfiguracionRetenciones
        fields = [
            "id",
            "uuid",
            "tipo_tercero",
            "nit_tercero",
            "tipo_retencion",
            "porcentaje_por_defecto",
            "activa",
            "naturaleza",
            "created_at",
        ]
        read_only_fields = ["id", "uuid", "created_at"]

    def validate_porcentaje_por_defecto(self, value):
        if value < 0 or value > 100:
            raise serializers.ValidationError("El porcentaje debe estar entre 0 y 100.")
        return value


class ConfiguracionRetencionesDetailSerializer(serializers.ModelSerializer):
    """
    Serializer completo para detalle de configuración de retenciones.
    """

    cuenta_retencion_data = serializers.SerializerMethodField()

    class Meta:
        model = ConfiguracionRetenciones
        fields = [
            "id",
            "uuid",
            "tipo_tercero",
            "nit_tercero",
            "tipo_retencion",
            "porcentaje_por_defecto",
            "cuenta_retencion",
            "cuenta_retencion_data",
            "activa",
            "naturaleza",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "uuid", "created_at", "updated_at"]

    def get_cuenta_retencion_data(self, obj) -> dict | None:
        """Retorna datos de cuenta contable asociada."""
        if obj.cuenta_retencion:
            return {
                "uuid": str(obj.cuenta_retencion.uuid),
                "codigo": obj.cuenta_retencion.codigo,
                "nombre": obj.cuenta_retencion.nombre,
            }
        return None


class RetencionListSerializer(serializers.ModelSerializer):
    """
    Serializer mínimo para listado de retenciones.
    """

    class Meta:
        model = Retencion
        fields = [
            "uuid",
            "tipo",
            "concepto",
            "porcentaje",
            "monto",
            "naturaleza",
            "documento_origen_app",
            "documento_origen_modelo",
            "documento_origen_id",
            "reversada",
            "created_at",
        ]
        read_only_fields = ["uuid", "created_at"]

    def validate_porcentaje(self, value):
        if value < 0 or value > 100:
            raise serializers.ValidationError("El porcentaje debe estar entre 0 y 100.")
        return value


class RetencionDetailSerializer(serializers.ModelSerializer):
    """
    Serializer completo para detalle de retención.
    """

    configuracion_data = serializers.SerializerMethodField()
    asiento_data = serializers.SerializerMethodField()

    class Meta:
        model = Retencion
        fields = [
            "uuid",
            "tipo",
            "concepto",
            "porcentaje",
            "base",
            "monto",
            "naturaleza",
            "documento_origen_app",
            "documento_origen_modelo",
            "documento_origen_id",
            "asiento_contable",
            "asiento_data",
            "configuracion",
            "configuracion_data",
            "reversada",
            "retencion_reversada_por",
            "notas",
            "created_at",
        ]
        read_only_fields = ["uuid", "created_at"]

    def get_configuracion_data(self, obj) -> dict | None:
        """Retorna datos de configuración asociada."""
        if obj.configuracion:
            return {
                "id": obj.configuracion.id,
                "tipo_tercero": obj.configuracion.tipo_tercero,
                "nit_tercero": obj.configuracion.nit_tercero,
                "porcentaje": str(obj.configuracion.porcentaje_por_defecto),
            }
        return None

    def get_asiento_data(self, obj) -> dict | None:
        """Retorna datos de asiento contable asociado."""
        if obj.asiento_contable:
            return {
                "uuid": str(obj.asiento_contable.uuid),
                "numero_asiento": obj.asiento_contable.numero,
                "fecha": obj.asiento_contable.fecha.isoformat(),
            }
        return None


# ============================================================================
# LIBRO DIARIO UNIFICADO (v3.7.1)
# ============================================================================


class CuentaAsignadaSerializer(serializers.Serializer):
    """Cuenta PUC ya asignada en el documento de origen (antes de contabilizar)."""

    concepto = serializers.CharField(read_only=True)
    uuid = serializers.CharField(read_only=True)
    codigo_puc = serializers.CharField(read_only=True)
    nombre = serializers.CharField(read_only=True)
    monto = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)


class MovimientoResumenSerializer(serializers.Serializer):
    """Resumen de un movimiento contable real (materializado en el asiento)."""

    cuenta_codigo = serializers.CharField(read_only=True)
    cuenta_nombre = serializers.CharField(read_only=True)
    debe = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    haber = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)


class DocumentoEnriquecidoSerializer(serializers.Serializer):
    """Serializer para un documento individual en el Libro Diario."""

    fecha = serializers.DateField(read_only=True)
    tipo_comprobante = serializers.CharField(read_only=True)
    tipo_comprobante_display = serializers.CharField(read_only=True)
    numero = serializers.CharField(read_only=True)
    tercero_nit = serializers.CharField(read_only=True)
    tercero_nombre = serializers.CharField(read_only=True)
    subtotal = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    impuestos = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    total = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    estado_contable = serializers.CharField(read_only=True)
    cuadra = serializers.BooleanField(read_only=True)
    asiento_uuid = serializers.CharField(read_only=True, allow_null=True)
    asiento_numero = serializers.CharField(read_only=True, allow_null=True)
    app_label = serializers.CharField(read_only=True)
    app_display = serializers.CharField(read_only=True)
    modelo = serializers.CharField(read_only=True)
    documento_id = serializers.IntegerField(read_only=True)
    cuentas_asignadas = CuentaAsignadaSerializer(many=True, read_only=True)
    movimientos = MovimientoResumenSerializer(many=True, read_only=True)


class ResumenLibroDiarioSerializer(serializers.Serializer):
    """Resumen de totales y clasificación del período."""

    total_documentos = serializers.IntegerField(read_only=True)
    contabilizados = serializers.IntegerField(read_only=True)
    pendientes = serializers.IntegerField(read_only=True)
    anteriores_al_corte = serializers.IntegerField(read_only=True)
    total_debe = serializers.CharField(read_only=True)
    total_haber = serializers.CharField(read_only=True)
    diferencia = serializers.CharField(read_only=True)
    cuadra = serializers.BooleanField(read_only=True)
    por_tipo_comprobante = serializers.DictField(read_only=True)


class LibroDiarioSerializer(serializers.Serializer):
    """
    Serializer para la respuesta completa del Libro Diario.
    Código de Comercio Art. 48: registro cronológico de transacciones.
    Incluye documentos pendientes + contabilizados con cuentas PUC resueltas y resumen del período.
    """

    periodo = serializers.CharField(read_only=True)
    fecha_inicio = serializers.CharField(read_only=True)
    fecha_fin = serializers.CharField(read_only=True)
    documentos = DocumentoEnriquecidoSerializer(many=True, read_only=True)
    resumen = ResumenLibroDiarioSerializer(read_only=True)


# ============================================================================
# PLANTILLAS CONTABLES - Motor Fase 3 (v3.16.2)
# ============================================================================


class LineaPlantillaSerializer(serializers.ModelSerializer):
    """Linea de partida doble de una PlantillaContable."""

    cuenta_codigo = serializers.SerializerMethodField()
    cuenta_nombre = serializers.SerializerMethodField()

    class Meta:
        model = LineaPlantilla
        fields = [
            "id",
            "orden",
            "naturaleza",
            "origen_valor",
            "cuenta_contable",
            "cuenta_codigo",
            "cuenta_nombre",
            "porcentaje_aplicar",
            "descripcion",
        ]
        read_only_fields = ["id"]

    def get_cuenta_codigo(self, obj) -> str | None:
        try:
            return obj.cuenta_contable.codigo
        except Exception:
            return None

    def get_cuenta_nombre(self, obj) -> str | None:
        try:
            return obj.cuenta_contable.nombre
        except Exception:
            return None


class PlantillaContableListSerializer(serializers.ModelSerializer):
    """Serializer minimo para listado de PlantillaContable."""

    lineas_count = serializers.SerializerMethodField()
    modo = serializers.SerializerMethodField()

    class Meta:
        model = PlantillaContable
        fields = list(PLANTILLA_LIST_FIELDS) + ["lineas_count", "modo"]
        read_only_fields = ["id", "uuid", "created_at"]

    def get_lineas_count(self, obj) -> int:
        try:
            return obj.lineas.count()
        except Exception:
            return 0

    def get_modo(self, obj) -> str:
        if obj.tipo_transaccion:
            return "MOTOR"
        return "RESOLVER"


class PlantillaContableDetailSerializer(serializers.ModelSerializer):
    """Serializer completo con lineas anidadas para detalle/edicion."""

    lineas = LineaPlantillaSerializer(many=True, read_only=True)
    lineas_count = serializers.SerializerMethodField()
    modo = serializers.SerializerMethodField()

    class Meta:
        model = PlantillaContable
        fields = list(PLANTILLA_DETAIL_FIELDS) + ["lineas", "lineas_count", "modo"]
        read_only_fields = ["id", "uuid", "created_at", "updated_at"]

    def get_lineas_count(self, obj) -> int:
        try:
            return len(obj.lineas.all())
        except Exception:
            return 0

    def get_modo(self, obj) -> str:
        if obj.tipo_transaccion:
            return "MOTOR"
        return "RESOLVER"
