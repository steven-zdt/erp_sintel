"""
Serializers para la API de proveedores v3.5.

SINTEL v3.5: Sincronización Arquitectónica
- NormalizationMixin: Todos los serializadores heredan de este Mixin para sanitizar strings y validar tipos
- Validación Estricta: validate_<field> para asegurar que las ForeignKeys existan
- Separación List/Detail: ListSerializer para tablas, DetailSerializer para formularios
- Campos Explícitos: PROHIBIDO __all__, usar campos explícitos alineados con LIST_FIELDS y DETAIL_FIELDS (SSoT)
"""

from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import EmailValidator
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.core.api.utils import NormalizationMixin
from apps.core.api.validadores_rut import CamposRutValidacionMixin, DvDelNitMixin
from apps.core.ejercicios import pago_no_gestionado

from ..models import (
    CuentasPagar,
    PagoProveedor,
    Proveedor,
    ProveedorImportBatch,
    ProveedorImportRow,
    Representante,
    SolicitudPagoProveedor,
    SoportePagoProveedor,
)
from ..services import (
    DETAIL_FIELDS,
    DETAIL_FIELDS_REPRESENTANTE,
    LIST_FIELDS,
    LIST_FIELDS_REPRESENTANTE,
)


# ==============================================================================
# EXTENDED NORMALIZATION MIXIN (Module-specific enhancements)
# ==============================================================================
class ProveedorNormalizationMixin(NormalizationMixin):
    """
    Extiende NormalizationMixin canónico con métodos específicos de Proveedores.
    """


class ProveedorListSerializer(serializers.ModelSerializer):
    """
    Serializer optimizado para listados (Tabulator) con campos requeridos.

    Campos para Tabulator:
    - razon_social: Nombre legal del proveedor
    - nit: Número de documento completo (con DV si aplica)
    - contacto_principal: Email o teléfono de contacto
    - estado: Estado activo/inactivo (basado en campo activo)
    """

    tipo_persona_display = serializers.CharField(source="get_tipo_persona_display", read_only=True)
    tipo_documento_display = serializers.CharField(
        source="get_tipo_documento_display", read_only=True
    )
    regimen_tributario_display = serializers.CharField(
        source="get_regimen_tributario_display", read_only=True
    )

    # Campos requeridos para Tabulator v2.60
    nit = serializers.SerializerMethodField()
    contacto_principal = serializers.SerializerMethodField()
    estado = serializers.SerializerMethodField()
    cuentas_pagar_resumen = serializers.SerializerMethodField()

    class Meta:
        model = Proveedor
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes y codigos (409).
        validators = []
        fields = tuple(LIST_FIELDS) + (
            "tipo_persona_display",
            "tipo_documento_display",
            "regimen_tributario_display",
            "nit",
            "contacto_principal",
            "estado",
            "cuentas_pagar_resumen",
        )
        read_only_fields = (
            "tipo_persona_display",
            "tipo_documento_display",
            "regimen_tributario_display",
            "nit",
            "contacto_principal",
            "estado",
            "cuentas_pagar_resumen",
        )

    def get_nit(self, obj) -> str:
        """
        Construye documento completo con digito de verificacion si aplica.
        """
        if obj.tipo_documento == "NIT" and obj.numero_documento:
            if obj.digito_verificacion:
                return f"{obj.numero_documento}-{obj.digito_verificacion}"
            return obj.numero_documento
        return obj.numero_documento or ""

    def get_contacto_principal(self, obj) -> str:
        """
        Retorna el contacto principal: email si existe, sino telefono, sino vacio.
        """
        if obj.email_contacto:
            return obj.email_contacto
        if obj.telefono_contacto:
            return obj.telefono_contacto
        return ""

    def get_estado(self, obj) -> str:
        return "Activo" if obj.activo else "Inactivo"

    def get_cuentas_pagar_resumen(self, obj) -> dict:
        """
        Lee del contexto el dict pre-calculado por el ViewSet (cero queries extra).
        Estructura: {pendiente_count, pendiente_monto, pagada_count, total_count}
        """
        cuentas_pagar_map = self.context.get("cuentas_pagar_map", {})
        resumen = cuentas_pagar_map.get(str(obj.uuid))
        if not resumen:
            return {
                "pendiente_count": 0,
                "pendiente_monto": "0",
                "pagada_count": 0,
                "total_count": 0,
            }
        return {
            "pendiente_count": resumen["pendiente_count"],
            "pendiente_monto": str(resumen["pendiente_monto"]),
            "pagada_count": resumen["pagada_count"],
            "total_count": resumen["total_count"],
        }


class ProveedorDetailSerializer(
    DvDelNitMixin,
    CamposRutValidacionMixin,
    ProveedorNormalizationMixin,
    serializers.ModelSerializer,
):
    """
    Serializer completo para DETALLE/EDICIÓN de Proveedores.
    Campos alineados con DETAIL_FIELDS de services.py.
    Aplica NormalizationMixin para sanitizar datos de entrada.
    """

    tipo_persona_display = serializers.CharField(source="get_tipo_persona_display", read_only=True)
    tipo_documento_display = serializers.CharField(
        source="get_tipo_documento_display", read_only=True
    )
    regimen_tributario_display = serializers.CharField(
        source="get_regimen_tributario_display", read_only=True
    )
    tipo_cuenta_display = serializers.CharField(source="get_tipo_cuenta_display", read_only=True)
    plantilla_uuid = serializers.UUIDField(
        write_only=True,
        required=False,
        allow_null=True,
        help_text="Plantilla de gobernanza (solo al crear). Si no viene se usa la vigente del tipo de persona.",
    )

    class Meta:
        model = Proveedor
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes y codigos (409).
        validators = []
        fields = DETAIL_FIELDS + (
            "plantilla_uuid",
            "tipo_persona_display",
            "tipo_documento_display",
            "regimen_tributario_display",
            "tipo_cuenta_display",
            "datos_rut",
            "rut_verificado_en",
        )
        # Las retenciones se capturan al crear/editar el proveedor (segun su RUT) y
        # ProveedorBusinessService las sincroniza a contabilidad.ConfiguracionRetenciones,
        # que es lo que consumen Gastos y demas modulos (antes eran de solo lectura y el
        # formulario las enviaba sin efecto).
        # Los datos del RUT solo se escriben por POST /proveedores/desde-rut/ (validados con el esquema 1.0).
        read_only_fields = (
            "id",
            "created_at",
            "updated_at",
            "datos_rut",
            "rut_verificado_en",
        )

    def validate(self, attrs):
        """
        Normalización estricta + anti-duplicidad (FASE 4 / Zero Trust).
        - Normaliza todos los campos de entrada.
        - Valida unicidad (tipo_documento, numero_documento):
          CREATE (instance=None) → rechaza si el documento ya existe.
          UPDATE (instance!=None) → rechaza si existe en OTRO registro.
        """
        attrs = self.normalize_data(attrs)
        attrs = self.resolver_dv_del_nit(attrs)

        numero_documento = attrs.get("numero_documento")
        tipo_documento = attrs.get("tipo_documento")

        if numero_documento and tipo_documento:
            # Normalizar (idéntico a ProveedorBusinessService.normalize_document_number)
            import re

            num_norm = re.sub(r"[\s\.\-]", "", str(numero_documento)).upper()
            attrs["numero_documento"] = num_norm

            qs = Proveedor.objects.filter(
                tipo_documento=tipo_documento,
                numero_documento=num_norm,
            )
            if self.instance is not None:
                # UPDATE: excluir el registro actual para no colisionar consigo mismo
                qs = qs.exclude(pk=self.instance.pk)

            if qs.only("id").exists():
                raise serializers.ValidationError(
                    {
                        "numero_documento": [
                            f"Ya existe un Proveedor registrado con el documento "
                            f"{tipo_documento} {num_norm}."
                        ]
                    }
                )

        return attrs

    def validate_tipos_suministro(self, value):
        """Lista de codigos del catalogo unico (`apps.core.tipos_suministro`), sin repetidos."""
        from apps.core.tipos_suministro import normalizar_tipos_suministro

        try:
            return normalizar_tipos_suministro(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from None

    def validate_cuenta_gasto_predeterminada(self, value):
        """Delega en la regla del Service Layer (existe, activa y auxiliar), para no duplicarla aqui."""
        from ..services.business_service import validar_cuenta_gasto_predeterminada

        try:
            return validar_cuenta_gasto_predeterminada(value)
        except serializers.ValidationError as exc:
            # El helper devuelve {"cuenta_gasto_predeterminada": [...]}; en un validate_<campo> el error ya
            # cuelga del campo, asi que se entrega solo la lista de mensajes.
            detalle = exc.detail
            if isinstance(detalle, dict):
                detalle = detalle.get("cuenta_gasto_predeterminada", list(detalle.values())[0])
            raise serializers.ValidationError(detalle) from None

    def validate_email_contacto(self, value):
        """
        Validación estricta del formato de email.
        El NormalizationMixin ya valida el formato, pero esta validación adicional
        asegura que el campo sea válido incluso si viene vacío.
        """
        if value:
            try:
                EmailValidator()(value.strip())
            except DjangoValidationError:
                raise serializers.ValidationError("El formato del email no es válido.") from None
        return value


# ==============================================================================
# FacturaCxPListSerializer — lee Factura COMPRA y la presenta como CxP
# Fuente de verdad para el listado de Cuentas por Pagar (Bounded Context §18)
# ==============================================================================


class FacturaCxPListSerializer(serializers.Serializer):
    """
    Serializer de solo lectura que adapta Factura(naturaleza=COMPRA) → formato CxP.

    Mapeos:
      Factura.numero            → numero_factura
      Factura.emisor_razon_social → proveedor_nombre  (en COMPRA el emisor es el proveedor)
      Factura.total             → valor_total
      Factura.total (si pendiente) o 0 → saldo
      Factura.payment_due_date  → fecha_vencimiento
      Factura.estado_pago (mapped) → estado_pago (SIN_PAGO | PARCIAL | PAGADA)
      Factura.uuid              → uuid
    """

    uuid = serializers.UUIDField(read_only=True)
    numero_factura = serializers.CharField(source="numero", read_only=True)
    proveedor_nombre = serializers.CharField(source="emisor_razon_social", read_only=True)
    proveedor_nit = serializers.CharField(source="emisor_nit", read_only=True)
    valor_total = serializers.DecimalField(
        source="total", max_digits=15, decimal_places=2, read_only=True
    )
    saldo = serializers.SerializerMethodField()
    fecha_vencimiento = serializers.DateField(source="payment_due_date", read_only=True)
    fecha_emision = serializers.DateTimeField(read_only=True)
    estado_pago = serializers.SerializerMethodField()
    estado_pago_display = serializers.SerializerMethodField()
    factura_uuid = serializers.SerializerMethodField()
    # Solo CxP manuales/generadas desde Compras traen este atributo (ver
    # CuentasPagarSelector._fila_unificada); una Factura(COMPRA) pura nunca
    # es eliminable individualmente desde esta grilla -- default=False.
    puede_eliminar = serializers.BooleanField(read_only=True, default=False)
    # CXP-008: su documento de origen (OC/Factura) se anulo con saldo
    # pendiente. Las filas de la grilla principal nunca llegan con esto en
    # True (se excluyen antes, ver qs_list_facturas_compra/extra_qs) -- solo
    # el detalle por uuid directo (resolver_fila_por_uuid) puede mostrarlo.
    anulada = serializers.BooleanField(read_only=True, default=False)
    pago_no_gestionado = serializers.SerializerMethodField()
    # COMPRA | PRESTAMO_SOCIO (solo las CxP manuales pueden ser prestamos; una Factura siempre es COMPRA).
    tipo_deuda = serializers.CharField(read_only=True, default="COMPRA")

    @extend_schema_field(serializers.BooleanField())
    def get_pago_no_gestionado(self, obj):
        """Periodo historico: el XML no dice si se pago; el ERP no gestiona ese pago."""
        return pago_no_gestionado(obj.fecha_emision)

    def get_factura_uuid(self, obj):
        """
        obj.uuid == su propio uuid solo cuando obj es realmente una Factura.
        Para filas adaptadas desde CuentasPagar (qs_list_unificado, v3.18.0 --
        CxP sin Factura real: generadas desde Compras o creadas a mano),
        `uuid` es el uuid de la CxP -- devolverlo aqui como "factura_uuid"
        seria engañoso (implica una Factura electronica que no existe).
        """
        from apps.facturas.models import Factura

        return obj.uuid if isinstance(obj, Factura) else None

    def get_estado_pago(self, obj):
        """Traduce estado Factura → estado CxP para el JS."""
        mapa = {
            "NO_PAGADA": "SIN_PAGO",
            "PAGO_PARCIAL": "PARCIAL",
            "PAGADA": "PAGADA",
        }
        return mapa.get(obj.estado_pago, "SIN_PAGO")

    def get_estado_pago_display(self, obj):
        if self.get_pago_no_gestionado(obj):
            return "No gestionado"
        mapa = {
            "NO_PAGADA": "Sin pago",
            "PAGO_PARCIAL": "Pago parcial",
            "PAGADA": "Pagada",
        }
        return mapa.get(obj.estado_pago, "Sin pago")

    def get_saldo(self, obj):
        """Saldo = total si no pagada/parcial, 0 si pagada."""
        from decimal import Decimal

        if obj.estado_pago == "PAGADA":
            return str(Decimal("0.00"))
        return str(obj.total or Decimal("0.00"))


# ==============================================================================
# CuentasPagar Serializers — modelo unificado de cuentas por pagar
# ==============================================================================


class CuentasPagarListSerializer(serializers.ModelSerializer):
    """
    Serializer de solo lectura para listados de CuentasPagar.
    Optimizado para tablas de resumen.
    """

    proveedor_nombre = serializers.CharField(source="proveedor.razon_social", read_only=True)
    estado_pago_display = serializers.CharField(source="get_estado_pago_display", read_only=True)

    class Meta:
        model = CuentasPagar
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes y codigos (409).
        validators = []
        fields = (
            "uuid",
            "proveedor_id",
            "proveedor_nombre",
            "numero_factura",
            "fecha_vencimiento",
            "valor_total",
            "saldo",
            "estado_pago",
            "estado_pago_display",
            "anulada",
            "created_at",
        )
        read_only_fields = fields


class CuentasPagarDetailSerializer(ProveedorNormalizationMixin, serializers.ModelSerializer):
    """
    Serializer de detalle para Cuentas por Pagar. Permite creacion y edicion controlada.
    Los campos 'saldo' y 'estado_pago' son estrictamente de solo lectura
    ya que se calculan a nivel de modelo en el metodo save().
    """

    proveedor_nombre = serializers.CharField(source="proveedor.razon_social", read_only=True)
    estado_pago_display = serializers.CharField(source="get_estado_pago_display", read_only=True)
    # El proveedor entra por uuid (la vista lo resuelve); antes el serializer exigia
    # ademas `proveedor` por PK y Swagger pedia el mismo dato dos veces.
    proveedor_uuid = serializers.UUIDField(
        write_only=True, required=False, help_text="UUID del proveedor (obligatorio al crear)."
    )

    class Meta:
        model = CuentasPagar
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes y codigos (409).
        validators = []
        fields = (
            "uuid",
            "proveedor",
            "proveedor_uuid",
            "proveedor_nombre",
            "numero_factura",
            "factura_uuid",
            "orden_compra_uuid",
            "fecha_emision",
            "fecha_vencimiento",
            "valor_total",
            "valor_pagado",
            "saldo",
            "estado_pago",
            "estado_pago_display",
            "anulada",
            "observaciones",
            "created_at",
            "updated_at",
        )
        # valor_pagado solo cambia por registrar-abono (antes un PATCH lo fijaba a mano y
        # dejaba la deuda PAGADA sin pago registrado). anulada solo cambia por
        # CuentasPagarBusinessService.anular_cuenta_pagar() (CXP-008), nunca por PATCH directo.
        read_only_fields = (
            "uuid",
            "proveedor",
            "factura_uuid",
            "orden_compra_uuid",
            "valor_pagado",
            "saldo",
            "estado_pago",
            "estado_pago_display",
            "anulada",
            "created_at",
            "updated_at",
        )

    def validate(self, attrs):
        """Aplica NormalizationMixin y valida coherencia de fechas."""
        attrs = self.normalize_data(attrs)

        valor_total = attrs.get("valor_total")
        if valor_total is not None and valor_total <= 0:
            raise serializers.ValidationError(
                {"valor_total": "El valor total debe ser mayor a cero."}
            )
        if (
            self.instance is not None
            and valor_total is not None
            and valor_total != self.instance.valor_total
            and self.instance.valor_pagado > 0
        ):
            raise serializers.ValidationError(
                {
                    "valor_total": "No se puede cambiar el valor de una obligacion con pagos registrados."
                }
            )

        fecha_emision = attrs.get("fecha_emision") or (
            self.instance.fecha_emision if self.instance else None
        )
        fecha_vencimiento = attrs.get("fecha_vencimiento") or (
            self.instance.fecha_vencimiento if self.instance else None
        )

        if fecha_emision and fecha_vencimiento and fecha_vencimiento < fecha_emision:
            raise serializers.ValidationError(
                {
                    "fecha_vencimiento": "La fecha de vencimiento no puede ser anterior a la fecha de emision."
                }
            )

        return attrs


class CuentasPagarPagarLoteSerializer(serializers.Serializer):
    """Pago rapido: salda por completo las obligaciones pendientes (simular o aplicar)."""

    modo = serializers.ChoiceField(choices=["simular", "aplicar"], default="simular")
    uuids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        allow_empty=False,
        help_text="Solo estas obligaciones; si se omite, todas las pendientes.",
    )
    proveedor_uuid = serializers.UUIDField(required=False)
    observaciones = serializers.CharField(required=False, allow_blank=True, default="")
    fecha = serializers.DateField(
        required=False, help_text="Fecha del pago (la del asiento); por defecto, hoy."
    )
    contabilizar = serializers.BooleanField(
        default=True,
        help_text="False: el pago baja la deuda pero no genera asiento (p. ej. pagadas antes del ERP).",
    )


class CuentasPagarAbonoSerializer(serializers.Serializer):
    """
    Serializer de entrada para la accion de registrar un pago o abono
    a una factura especifica en las Cuentas por Pagar.
    """

    monto = serializers.DecimalField(
        max_digits=18,
        decimal_places=2,
        min_value=Decimal("0.01"),
        help_text="Monto a abonar a la factura",
    )
    observaciones = serializers.CharField(required=False, allow_blank=True, default="")


class PagoProveedorAplicacionInputSerializer(serializers.Serializer):
    cuenta_pagar_uuid = serializers.UUIDField(
        help_text="UUID de la Cuenta por Pagar o de la Factura de compra."
    )
    valor = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))


class RegistrarPagoProveedorSerializer(serializers.Serializer):
    """Registro de un pago, aplicado a una o varias facturas de compra de un mismo proveedor."""

    aplicaciones = PagoProveedorAplicacionInputSerializer(many=True, allow_empty=False)
    fecha = serializers.DateField(required=False)
    medio = serializers.ChoiceField(choices=PagoProveedor.MEDIOS, required=False, allow_blank=True)
    referencia = serializers.CharField(max_length=60, required=False, allow_blank=True)
    observaciones = serializers.CharField(max_length=300, required=False, allow_blank=True)
    valor_total_pago = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, min_value=Decimal("0.01")
    )
    transaccion_uuid = serializers.UUIDField(
        required=False,
        help_text=(
            "Debito del extracto que respalda el pago (mismo valor). Sin soporte en Bancos se omite: "
            "el pago queda registrado «sin respaldo bancario» hasta vincularlo."
        ),
    )


class ReversarPagoProveedorSerializer(serializers.Serializer):
    pago_uuid = serializers.UUIDField()
    motivo = serializers.CharField(max_length=300)


class RespaldarPagoSerializer(serializers.Serializer):
    """Vincula un pago historico sin respaldo con el debito del extracto que lo explica."""

    pago_uuid = serializers.UUIDField()
    transaccion_uuid = serializers.UUIDField()
    motivo = serializers.CharField(max_length=300)


class PagoProveedorSerializer(serializers.ModelSerializer):
    """Lectura del historial de pagos de una obligacion (aplicaciones y reversos)."""

    factura = serializers.CharField(source="cuenta_pagar.numero_factura", read_only=True)
    cuenta_pagar_uuid = serializers.UUIDField(source="cuenta_pagar.uuid", read_only=True)
    registrado_por_nombre = serializers.SerializerMethodField()
    confirmado_por_nombre = serializers.SerializerMethodField()
    reversa_de_uuid = serializers.UUIDField(source="reversa_de.uuid", read_only=True, default=None)
    soporte_pdf = serializers.SerializerMethodField()

    class Meta:
        model = PagoProveedor
        fields = [
            "uuid",
            "cuenta_pagar_uuid",
            "factura",
            "fecha",
            "monto",
            "valor_total_pago",
            "medio",
            "referencia",
            "origen",
            "estado",
            "grupo",
            "observaciones",
            "motivo_reverso",
            "reversa_de_uuid",
            "historico_sin_respaldo",
            "respaldo_transaccion_uuid",
            "respaldo_motivo",
            "soporte_pdf",
            "registrado_por_nombre",
            "confirmado_por_nombre",
            "confirmado_at",
            "created_at",
        ]
        read_only_fields = fields

    @staticmethod
    def _nombre(perfil) -> str | None:
        user = getattr(perfil, "user", None)
        if user is None:
            return None
        return (user.get_full_name() or user.get_username()) or None

    def get_registrado_por_nombre(self, obj) -> str | None:
        return self._nombre(obj.registrado_por)

    def get_confirmado_por_nombre(self, obj) -> str | None:
        return self._nombre(obj.confirmado_por)

    def get_soporte_pdf(self, obj) -> str | None:
        """Ruta del PDF de soporte cuando el pago se confirmo desde un comprobante del correo."""
        if obj.origen != "CORREO" or not obj.grupo:
            return None
        return f"/api/v1/proveedores/cuentas-pagar/soportes-pago/{obj.grupo}/pdf/"


class CandidatoSoportePagoProveedorSerializer(serializers.Serializer):
    """Comprobante de pago saliente hallado en el correo que podria corresponder a una factura de compra."""

    uuid = serializers.UUIDField()
    puntos = serializers.IntegerField()
    nivel = serializers.CharField()
    razones = serializers.ListField(child=serializers.CharField())
    remitente = serializers.CharField(allow_blank=True)
    recibido_en = serializers.DateTimeField(allow_null=True)
    asunto = serializers.CharField(allow_blank=True)
    nombre_adjunto = serializers.CharField(allow_blank=True)
    banco = serializers.CharField(allow_blank=True)
    monto = serializers.DecimalField(max_digits=15, decimal_places=2, allow_null=True)
    fecha_pago = serializers.DateField(allow_null=True)
    referencia = serializers.CharField(allow_blank=True)
    beneficiario = serializers.CharField(allow_blank=True)


class BuscarSoportesPagoProveedorSerializer(serializers.Serializer):
    desde = serializers.DateField(
        required=False, help_text="Por defecto, la emision de la factura."
    )
    hasta = serializers.DateField(required=False)
    buzon = serializers.UUIDField(
        required=False, help_text="Obligatorio si hay 2+ buzones activos."
    )


class ConfirmarSoportePagoProveedorSerializer(serializers.Serializer):
    """Confirmacion humana de un comprobante del correo: lo aplica como pago a una o varias facturas."""

    soporte_uuid = serializers.UUIDField()
    aplicaciones = PagoProveedorAplicacionInputSerializer(many=True, allow_empty=False)
    fecha = serializers.DateField(
        required=False,
        help_text="Fecha efectiva. Sin ella: la del comprobante o, si no trae, la de recepcion del correo.",
    )
    medio = serializers.ChoiceField(choices=PagoProveedor.MEDIOS, required=False, allow_blank=True)
    referencia = serializers.CharField(max_length=60, required=False, allow_blank=True)
    observaciones = serializers.CharField(max_length=300, required=False, allow_blank=True)


class SoportePagoProveedorSerializer(serializers.ModelSerializer):
    pdf = serializers.SerializerMethodField()
    adjunto = serializers.SerializerMethodField()

    class Meta:
        model = SoportePagoProveedor
        fields = [
            "grupo",
            "fecha_efectiva",
            "fecha_efectiva_origen",
            "valor_pagado",
            "remitente",
            "recibido_en",
            "asunto",
            "nombre_adjunto",
            "adjunto_estado",
            "pdf",
            "adjunto",
        ]
        read_only_fields = fields

    def get_pdf(self, obj) -> str:
        return f"/api/v1/proveedores/cuentas-pagar/soportes-pago/{obj.grupo}/pdf/"

    def get_adjunto(self, obj) -> str | None:
        if obj.adjunto_estado != "GUARDADO":
            return None
        return f"/api/v1/proveedores/cuentas-pagar/soportes-pago/{obj.grupo}/adjunto/"


# ==============================================================================
# REPRESENTANTE SERIALIZERS — v3.17.0 (nueva entidad)
# ==============================================================================


class RepresentanteListSerializer(serializers.ModelSerializer):
    """
    Serializer optimizado para listados de representantes (Tabulator).
    Campos minimos para tabla: nombre, documento, cargo, es_principal.
    """

    tipo_documento_display = serializers.CharField(
        source="get_tipo_documento_display", read_only=True
    )

    class Meta:
        model = Representante
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes y codigos (409).
        validators = []
        fields = tuple(LIST_FIELDS_REPRESENTANTE) + ("tipo_documento_display",)
        read_only_fields = ("uuid", "id", "created_at") + ("tipo_documento_display",)


class RepresentanteDetailSerializer(ProveedorNormalizationMixin, serializers.ModelSerializer):
    """
    Serializer completo para detalle/edición de Representantes.
    Aplica NormalizationMixin y validaciones DSV.
    """

    tipo_documento_display = serializers.CharField(
        source="get_tipo_documento_display", read_only=True
    )
    proveedor_nombre = serializers.CharField(source="proveedor.razon_social", read_only=True)
    # Solo entrada: proveedor padre (obligatorio al crear; antes no se declaraba
    # y Swagger no lo documentaba).
    proveedor_uuid = serializers.UUIDField(
        write_only=True, required=False, help_text="UUID del proveedor (obligatorio al crear)."
    )

    class Meta:
        model = Representante
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes y codigos (409).
        validators = []
        fields = tuple(DETAIL_FIELDS_REPRESENTANTE) + (
            "tipo_documento_display",
            "proveedor_nombre",
            "proveedor_uuid",
        )
        read_only_fields = (
            "uuid",
            "id",
            "proveedor_id",
            "created_at",
            "updated_at",
            "tipo_documento_display",
            "proveedor_nombre",
        )

    def validate(self, attrs):
        """
        Normalización + validaciones específicas de Representante.
        """
        attrs = self.normalize_data(attrs)
        return attrs


class ProveedorImportRowSerializer(serializers.ModelSerializer):
    """Fila de un lote de importación de proveedores. Solo lectura -- las
    filas se crean/transicionan vía preview/validate/commit, nunca por
    POST directo a este serializer."""

    matched_proveedor_uuid = serializers.UUIDField(
        source="matched_proveedor.uuid", read_only=True, allow_null=True
    )
    matched_proveedor_razon_social = serializers.CharField(
        source="matched_proveedor.razon_social", read_only=True, allow_null=True
    )

    class Meta:
        model = ProveedorImportRow
        fields = (
            "uuid",
            "row_number",
            "raw_data",
            "normalized_data",
            "status",
            "matched_proveedor_uuid",
            "matched_proveedor_razon_social",
            "error_code",
            "error_message",
            "created_at",
        )
        read_only_fields = fields


class ProveedorImportBatchSerializer(serializers.ModelSerializer):
    """Resumen de un lote de importación de proveedores (estado + progreso)."""

    class Meta:
        model = ProveedorImportBatch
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


# ---------------------------------------------------------------------------
# Solo esquema OpenAPI: POST /api/v1/proveedores/ acepta `representante` (dict) fuera
# del modelo; la vista lo extrae de request.data y Swagger no lo documentaba.
# ---------------------------------------------------------------------------


class RepresentantePrincipalEntradaSerializer(serializers.Serializer):
    tipo_documento = serializers.CharField(required=False, help_text="Por defecto CC.")
    numero_documento = serializers.CharField()
    nombre_completo = serializers.CharField(
        required=False, help_text="Obligatorio si tipo_persona=JURIDICA; NATURAL usa el usuario."
    )
    email_contacto = serializers.EmailField(required=False)
    telefono_contacto = serializers.CharField(required=False)
    cargo = serializers.CharField(required=False)


class DesdeRutProveedorSerializer(serializers.Serializer):
    """Entrada de POST /proveedores/desde-rut/: el resultado del RUT Digest (revisado) y opciones."""

    datos = serializers.JSONField(
        help_text="Resultado normalizado del RUT (esquema 1.0), ya revisado"
    )
    archivo_rut_uuid = serializers.UUIDField(
        required=False,
        allow_null=True,
        help_text="PDF del RUT guardado al leerlo (respuesta del digest); se vincula al registro para soporte",
    )
    sobrescribir = serializers.BooleanField(
        default=False,
        help_text="Si ya existe un proveedor con ese NIT, actualizarlo en lugar de responder 409",
    )
    ajustes = serializers.DictField(
        required=False,
        help_text="Correcciones del usuario a campos del proveedor (nombre_comercial, regimen_tributario, banco...)",
    )
    representante = RepresentantePrincipalEntradaSerializer(
        required=False,
        help_text="Representante principal del formulario; si no viene se toma del RUT (obligatorio en personas juridicas)",
    )

    def validate_datos(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("datos debe ser el objeto JSON del RUT")
        return value


class ProveedorEntradaSerializer(ProveedorDetailSerializer):
    representante = RepresentantePrincipalEntradaSerializer(
        required=False, help_text="Representante principal (obligatorio en la creacion)."
    )

    class Meta(ProveedorDetailSerializer.Meta):
        fields = (*ProveedorDetailSerializer.Meta.fields, "representante")


class SolicitudPagoProveedorSerializer(serializers.ModelSerializer):
    """Pago pedido por un OPERADOR que espera la aprobacion de un ADMIN (D-P2)."""

    proveedor = serializers.CharField(source="proveedor.razon_social", read_only=True)
    solicitante = serializers.SerializerMethodField()

    class Meta:
        model = SolicitudPagoProveedor
        fields = ["uuid", "estado", "total", "proveedor", "solicitante", "motivo", "created_at"]
        read_only_fields = fields

    def get_solicitante(self, obj) -> str:
        user = getattr(obj.solicitante, "user", None)
        return (user.get_full_name() or user.get_username()) if user else "—"
