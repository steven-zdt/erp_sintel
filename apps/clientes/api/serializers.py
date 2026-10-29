from decimal import Decimal

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.clientes.models import Cartera, Cliente, ContactoCliente
from apps.clientes.services.vencimiento import dias_de_atraso, vencimiento_efectivo
from apps.core.api.utils import NormalizationMixin
from apps.core.api.validadores_rut import CamposRutValidacionMixin, DvDelNitMixin


class DesdeRutSerializer(serializers.Serializer):
    """Entrada de POST /clientes/desde-rut/: el resultado del RUT Digest (revisado) y opciones."""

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
        help_text="Si ya existe un cliente con ese NIT, actualizarlo en lugar de responder 409",
    )
    crear_representante = serializers.BooleanField(
        default=True, help_text="Al crear, agregar el representante legal del RUT como contacto"
    )
    ajustes = serializers.DictField(
        required=False,
        help_text="Correcciones del usuario a campos del cliente (nombre_comercial, regimen_tributario, email...)",
    )
    contactos = serializers.ListField(
        child=serializers.DictField(),
        required=False,
        help_text="Lista completa de contactos del formulario; si viene, reemplaza al representante automatico",
    )
    cuentas_bancarias = serializers.ListField(
        child=serializers.DictField(),
        required=False,
        help_text="Cuentas bancarias del cliente (banco, tipo_cuenta, numero_cuenta, titular)",
    )

    def validate_datos(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("datos debe ser el objeto JSON del RUT")
        return value


class ClienteMiniSerializer(serializers.ModelSerializer):
    """
    Lightweight read-only serializer para uso nested en otros modulos.
    Uso: cotizaciones, proyectos, reportes - donde se necesita info minima del cliente
    sin cargar el serializer completo.
    """

    class Meta:
        model = Cliente
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes y codigos (409).
        validators = []
        fields = [
            "id",
            "uuid",
            "numero_documento",
            "razon_social",
            "nombre_comercial",
            "email",
            "telefono",
        ]
        read_only_fields = fields


class ClienteListSerializer(serializers.ModelSerializer):
    """
    Serializer optimizado para listas (Tabulator).
    Solo incluye campos estrictamente necesarios para la tabla del frontend.
    """

    tipo_documento_display = serializers.CharField(
        source="get_tipo_documento_display", read_only=True
    )
    tipo_persona_display = serializers.CharField(source="get_tipo_persona_display", read_only=True)
    regimen_tributario_display = serializers.CharField(
        source="get_regimen_tributario_display", read_only=True
    )
    encargado = serializers.SerializerMethodField()
    cartera_resumen = serializers.SerializerMethodField()

    def get_encargado(self, obj):
        principal = (
            obj.contactos_prefetched[0]
            if hasattr(obj, "contactos_prefetched") and obj.contactos_prefetched
            else None
        )
        if principal:
            return {"nombre": principal.nombre_completo, "email": principal.email}
        return None

    def get_cartera_resumen(self, obj):
        """Lee del contexto el dict pre-calculado por el ViewSet (cero queries extra)."""
        cartera_map = self.context.get("cartera_map", {})
        resumen = cartera_map.get(str(obj.uuid))
        if not resumen:
            return {
                "pendiente_count": 0,
                "pendiente_monto": "0",
                "cobrada_count": 0,
                "total_count": 0,
            }
        return {
            "pendiente_count": resumen["pendiente_count"],
            "pendiente_monto": str(resumen["pendiente_monto"]),
            "cobrada_count": resumen["cobrada_count"],
            "total_count": resumen["total_count"],
        }

    class Meta:
        model = Cliente
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes y codigos (409).
        validators = []
        fields = [
            "id",
            "uuid",
            "tipo_persona",
            "tipo_persona_display",
            "tipo_documento",
            "tipo_documento_display",
            "numero_documento",
            "razon_social",
            "nombre_comercial",
            "regimen_tributario",
            "regimen_tributario_display",
            "es_retenedor",
            "aplica_retefuente",
            "retefuente_porcentaje",
            "aplica_reteica",
            "reteica_porcentaje",
            "aplica_reteiva",
            "reteiva_porcentaje",
            "email",
            "telefono",
            "ciudad",
            "encargado",
            "activo",
            "cartera_resumen",
        ]
        read_only_fields = [
            "id",
            "uuid",
            "tipo_documento_display",
            "tipo_persona_display",
            "regimen_tributario_display",
            "encargado",
            "cartera_resumen",
        ]


class ContactoClienteSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    Serializer para Contactos de Cliente (CRUD independiente).
    Campo id explicito y forzado para preservarlo en actualizaciones anidadas.
    Integracion con NormalizationMixin para Zero Trust.
    """

    # cliente es opcional en el serializer para soportar el patron de creacion anidada inicial.
    cliente = serializers.PrimaryKeyRelatedField(
        queryset=Cliente.objects.only("id"),
        required=False,
        allow_null=True,
    )
    cliente_uuid = serializers.UUIDField(source="cliente.uuid", read_only=True)
    cliente_nombre = serializers.SerializerMethodField(read_only=True)
    cliente_documento = serializers.SerializerMethodField(read_only=True)

    def get_cliente_nombre(self, obj) -> str | None:
        return obj.cliente.razon_social if obj.cliente else None

    def get_cliente_documento(self, obj) -> str | None:
        return obj.cliente.numero_documento if obj.cliente else None

    class Meta:
        model = ContactoCliente
        fields = [
            "id",
            "uuid",
            "cliente",
            "cliente_uuid",
            "nombre_completo",
            "cargo",
            "email",
            "telefono",
            "activo",
            "is_principal",
            "es_representante_legal",
            "es_contacto_comercial",
            "cliente_nombre",
            "cliente_documento",
        ]

    def validate(self, attrs):
        attrs = self.normalize_data(attrs)
        if attrs.get("email"):
            attrs["email"] = attrs["email"].strip().lower()
        if attrs.get("nombre_completo"):
            attrs["nombre_completo"] = attrs["nombre_completo"].strip()

        cliente = attrs.get("cliente") or (self.instance.cliente if self.instance else None)

        # Validar unico (cliente, email) para notificar el error de forma temprana.
        email = attrs.get("email")
        if email and cliente and self.instance:
            existing = ContactoCliente.objects.filter(
                cliente_id=cliente.id,
                email=email,
            ).exclude(pk=self.instance.pk)
            if existing.exists():
                raise serializers.ValidationError(
                    {"email": ["Ya existe un contacto con este email para este cliente."]}
                )

        return attrs


class ClienteDetailSerializer(
    DvDelNitMixin, CamposRutValidacionMixin, NormalizationMixin, serializers.ModelSerializer
):
    """
    Serializer completo para detalle/edicion de Clientes.
    Contactos se gestionan de forma independiente via ContactoClienteViewSet.
    Las cuentas bancarias con las que paga el cliente viajan en `cuentas_bancarias` (escritura, lista
    completa) y se leen en `cuentas` (con el numero enmascarado).
    """

    cuentas_bancarias = serializers.ListField(
        child=serializers.DictField(),
        write_only=True,
        required=False,
        help_text="Cuentas del cliente: banco, tipo_cuenta (AHORROS|CORRIENTE), numero_cuenta, titular, uuid. "
        "Si viene, es la lista completa.",
    )
    cuentas = serializers.SerializerMethodField()
    plantilla_uuid = serializers.UUIDField(
        write_only=True,
        required=False,
        allow_null=True,
        help_text="Plantilla de gobernanza (solo al crear). Si no viene se usa la vigente del tipo de persona.",
    )

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_cuentas(self, obj) -> list:
        return [
            {
                "uuid": str(c.uuid),
                "banco": c.banco,
                "tipo_cuenta": c.tipo_cuenta,
                "numero_cuenta_mascara": "*" * max(len(c.numero_cuenta_normalizado) - 4, 0)
                + c.numero_cuenta_normalizado[-4:],
                "titular": c.titular,
            }
            for c in obj.cuentas_bancarias.filter(activo=True)
        ]

    class Meta:
        model = Cliente
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes y codigos (409).
        validators = []
        fields = [
            "id",
            "uuid",
            "cuentas_bancarias",
            "cuentas",
            "plantilla_uuid",
            "plantilla_snapshot",
            "tipo_persona",
            "tipo_documento",
            "numero_documento",
            "razon_social",
            "nombre_comercial",
            "regimen_tributario",
            "es_retenedor",
            "aplica_retefuente",
            "retefuente_porcentaje",
            "aplica_reteica",
            "reteica_porcentaje",
            "aplica_reteiva",
            "reteiva_porcentaje",
            "email",
            "telefono",
            "direccion",
            "ciudad",
            "departamento",
            "codigo_postal",
            "telefono_alterno",
            "digito_verificacion",
            "ciiu_principal",
            "ciiu_secundario",
            "otras_actividades_ciiu",
            "responsable_iva",
            "gran_contribuyente",
            "autoretenedor",
            "activo",
            "observaciones",
            "dias_credito",
            "rut_verificado_en",
            "datos_rut",
        ]
        # El RUT completo solo se escribe por POST /clientes/desde-rut/ (validado con el esquema 1.0); los campos
        # sueltos que trae (DV, CIIU, ubicacion, responsabilidades) si se corrigen en el formulario.
        read_only_fields = ["id", "uuid", "rut_verificado_en", "datos_rut", "plantilla_snapshot"]

    def validate(self, attrs):
        """
        Validacion completa (Zero Trust) — FASE 4 anti-duplicidad.
        1. Normalizar strings, numeros, booleanos.
        2. Separar el DV de un NIT escrito como `900123456-7` (numero + digito_verificacion, que debe coincidir con
           el calculado) y normalizar el documento (sin guiones/espacios) para comparacion exacta.
        3. Validar unicidad (tipo_documento, numero_documento):
           - CREATE (instance=None): rechaza si el documento ya existe.
           - UPDATE (instance!=None): rechaza si existe en OTRO registro (exclude pk actual).
        """
        attrs = self.normalize_data(attrs)
        attrs = self.resolver_dv_del_nit(attrs)

        numero_documento = attrs.get("numero_documento")
        tipo_documento = attrs.get("tipo_documento")

        if numero_documento and tipo_documento:
            num_norm = self.normalize_document_number(numero_documento)
            attrs["numero_documento"] = num_norm

            qs = Cliente.objects.filter(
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
                            f"Ya existe un Cliente registrado con el documento "
                            f"{tipo_documento} {num_norm}."
                        ]
                    }
                )

        if "nombre_comercial" in attrs and attrs["nombre_comercial"]:
            attrs["nombre_comercial"] = attrs["nombre_comercial"].strip()

        if "telefono" in attrs and attrs["telefono"]:
            attrs["telefono"] = self.normalize_phone(attrs["telefono"])

        return attrs


class CarteraListSerializer(serializers.ModelSerializer):
    """Serializer representation for accounts receivable list."""

    cliente_nombre = serializers.CharField(source="cliente.razon_social", read_only=True)
    cliente_documento = serializers.CharField(source="cliente.numero_documento", read_only=True)
    cliente_uuid = serializers.UUIDField(source="cliente.uuid", read_only=True)
    estado_pago_display = serializers.CharField(source="get_estado_pago_display", read_only=True)
    saldo = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)

    class Meta:
        model = Cartera
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes y codigos (409).
        validators = []
        fields = [
            "id",
            "uuid",
            "cliente",
            "cliente_uuid",
            "cliente_nombre",
            "cliente_documento",
            "numero_factura",
            "factura_uuid",
            "fecha_emision",
            "fecha_vencimiento",
            "valor_total",
            "valor_pagado",
            "saldo",
            "estado_pago",
            "estado_pago_display",
            "observaciones",
        ]
        read_only_fields = fields


class CarteraDetailSerializer(serializers.ModelSerializer):
    """
    Serializer de escritura para crear/actualizar Cartera (cuentas por cobrar).
    - saldo y estado_pago son read-only (calculados por models.Cartera.save())
    - cliente_uuid resuelve el FK via DSV en el ViewSet
    - factura_uuid es referencia débil (Bounded Context §18)
    """

    cliente_nombre = serializers.CharField(source="cliente.razon_social", read_only=True)
    cliente_uuid_out = serializers.UUIDField(source="cliente.uuid", read_only=True)
    estado_pago_display = serializers.CharField(source="get_estado_pago_display", read_only=True)
    saldo = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)

    class Meta:
        model = Cartera
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes y codigos (409).
        validators = []
        fields = [
            "id",
            "uuid",
            "cliente",  # FK (write: PK interno — resuelto por ViewSet via DSV)
            "cliente_uuid_out",  # UUID público del cliente (read-only)
            "cliente_nombre",  # read-only snapshot
            "numero_factura",
            "factura_uuid",
            "fecha_emision",
            "fecha_vencimiento",
            "valor_total",
            "valor_pagado",
            "saldo",  # calculado en save()
            "estado_pago",  # calculado en save()
            "estado_pago_display",
            "observaciones",
        ]
        read_only_fields = [
            "id",
            "uuid",
            "valor_pagado",  # solo cambia por registrar-abono (CL-01)
            "saldo",
            "estado_pago",
            "estado_pago_display",
            "cliente_uuid_out",
            "cliente_nombre",
        ]

    def validate(self, attrs):
        """Validaciones de negocio para creación/edición de Cartera."""
        valor_total = attrs.get("valor_total")
        valor_pagado = attrs.get("valor_pagado", 0)
        if valor_total is not None and valor_total <= 0:
            raise serializers.ValidationError(
                {"valor_total": "El valor total debe ser mayor a cero."}
            )
        if valor_pagado is not None and valor_pagado < 0:
            raise serializers.ValidationError(
                {"valor_pagado": "El valor pagado no puede ser negativo."}
            )
        if valor_total and valor_pagado and valor_pagado > valor_total:
            raise serializers.ValidationError(
                {"valor_pagado": "El valor pagado no puede superar el valor total."}
            )
        fecha_emision = attrs.get("fecha_emision") or getattr(self.instance, "fecha_emision", None)
        fecha_vencimiento = attrs.get("fecha_vencimiento") or getattr(
            self.instance, "fecha_vencimiento", None
        )
        if fecha_emision and fecha_vencimiento and fecha_vencimiento < fecha_emision:
            raise serializers.ValidationError(
                {
                    "fecha_vencimiento": "La fecha de vencimiento no puede ser anterior a la de emisión."
                }
            )
        return attrs


class FacturaCxCListSerializer(serializers.Serializer):
    """
    Read-only: mapea Factura.VENTA a los campos de display de la pestana Cartera.
    Patron Pull Model Bounded Context (AGENTS.md §18) — sin FK directa.

    Auditoria "Clientes + Cartera" (2026-09-11): antes, valor_pagado/saldo
    se INFERIAN del enum Factura.estado_pago (3 estados) — una factura
    PAGO_PARCIAL siempre mostraba valor_pagado=0/saldo=total, IGNORANDO el
    monto real de los abonos ya registrados en `Cartera` (fuente de verdad
    real de los abonos, ver CarteraBusinessService.registrar_abono()). Ahora
    el ViewSet arma un `cartera_map` (bulk, sin N+1) via
    CarteraSelector.get_cartera_map_by_factura_uuids() y lo pasa en
    `context` -- si existe una Cartera real para esta factura, sus
    valor_pagado/saldo/estado_pago mandan; si no existe (factura nunca
    tocada por Cartera), se mantiene el fallback anterior basado en el
    enum. Ver DEUDA documentada en AUDITORIA_FLUJO_CLIENTES.md sobre la
    reconciliacion pendiente con Bancos (tercera fuente de pagos, fuera de
    alcance de este fix puntual).
    """

    uuid = serializers.UUIDField()
    numero_factura = serializers.CharField(source="numero")
    cliente_nombre = serializers.CharField(source="receptor_razon_social")
    cliente_documento = serializers.CharField(source="receptor_nit")
    cliente_uuid = serializers.UUIDField(allow_null=True)
    fecha_emision = serializers.DateTimeField()
    fecha_vencimiento = serializers.SerializerMethodField()
    vencimiento_origen = serializers.SerializerMethodField()
    dias_atraso = serializers.SerializerMethodField()
    vencida = serializers.SerializerMethodField()
    valor_total = serializers.DecimalField(source="total", max_digits=15, decimal_places=2)
    valor_pagado = serializers.SerializerMethodField()
    saldo = serializers.SerializerMethodField()
    estado_pago = serializers.SerializerMethodField()
    estado_pago_display = serializers.SerializerMethodField()

    _ESTADO_MAP = {"NO_PAGADA": "SIN_PAGO", "PAGO_PARCIAL": "PARCIAL", "PAGADA": "PAGADA"}
    _DISPLAY_MAP = {"NO_PAGADA": "Sin Pago", "PAGO_PARCIAL": "Pago Parcial", "PAGADA": "Pagada"}
    _CARTERA_DISPLAY_MAP = {"SIN_PAGO": "Sin Pago", "PARCIAL": "Pago Parcial", "PAGADA": "Pagada"}

    def _cartera(self, obj):
        return (self.context.get("cartera_map") or {}).get(str(obj.uuid))

    def _vencimiento(self, obj):
        """(fecha, origen): la de la factura o, si no trae, emision + plazo del cliente."""
        return vencimiento_efectivo(
            obj.fecha_emision, obj.payment_due_date, getattr(obj, "dias_credito_cliente", None)
        )

    @extend_schema_field(serializers.DateField(allow_null=True))
    def get_fecha_vencimiento(self, obj):
        return self._vencimiento(obj)[0]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_vencimiento_origen(self, obj):
        """FACTURA = fecha declarada en el documento; CLIENTE = calculada con el plazo del cliente."""
        return self._vencimiento(obj)[1]

    @extend_schema_field(serializers.IntegerField())
    def get_dias_atraso(self, obj):
        if self.get_estado_pago(obj) == "PAGADA":
            return 0
        return dias_de_atraso(self._vencimiento(obj)[0])

    @extend_schema_field(serializers.BooleanField())
    def get_vencida(self, obj):
        return self.get_dias_atraso(obj) > 0

    def get_estado_pago(self, obj):
        cartera = self._cartera(obj)
        if cartera:
            return cartera["estado_pago"]
        return self._ESTADO_MAP.get(obj.estado_pago, "SIN_PAGO")

    def get_estado_pago_display(self, obj):
        cartera = self._cartera(obj)
        if cartera:
            return self._CARTERA_DISPLAY_MAP.get(cartera["estado_pago"], cartera["estado_pago"])
        return self._DISPLAY_MAP.get(obj.estado_pago, obj.estado_pago)

    def get_valor_pagado(self, obj):
        cartera = self._cartera(obj)
        if cartera:
            return str(cartera["valor_pagado"])
        return str(obj.total) if obj.estado_pago == "PAGADA" else "0.00"

    def get_saldo(self, obj):
        cartera = self._cartera(obj)
        if cartera:
            return str(cartera["saldo"])
        return "0.00" if obj.estado_pago == "PAGADA" else str(obj.total)


class CarteraAbonoSerializer(serializers.Serializer):
    """Serializer for registering a payment/abono on cartera."""

    monto = serializers.DecimalField(max_digits=15, decimal_places=2, min_value=Decimal("0.01"))


class CarteraNotaInputSerializer(serializers.Serializer):
    """Input para registrar una nueva CarteraNota."""

    texto = serializers.CharField(max_length=4000)
    tipo = serializers.ChoiceField(
        choices=["SEGUIMIENTO", "PROMESA_PAGO", "DISPUTA", "OTRO"],
        default="SEGUIMIENTO",
        required=False,
    )


class CarteraNotaSerializer(serializers.Serializer):
    """Read-only: historial de notas de una obligacion de Cartera."""

    uuid = serializers.UUIDField()
    tipo = serializers.CharField()
    tipo_display = serializers.SerializerMethodField()
    texto = serializers.CharField()
    created_at = serializers.DateTimeField()
    usuario_nombre = serializers.SerializerMethodField()

    _TIPO_DISPLAY = {
        "SEGUIMIENTO": "Seguimiento",
        "PROMESA_PAGO": "Promesa de pago",
        "DISPUTA": "Disputa/Reclamo",
        "OTRO": "Otro",
    }

    def get_tipo_display(self, obj):
        return self._TIPO_DISPLAY.get(obj.tipo, obj.tipo)

    def get_usuario_nombre(self, obj):
        if not obj.usuario or not obj.usuario.user:
            return None
        nombre = f"{obj.usuario.user.first_name} {obj.usuario.user.last_name}".strip()
        return nombre or obj.usuario.user.email
