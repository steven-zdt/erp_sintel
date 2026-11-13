from datetime import date
from decimal import Decimal

from django.db.models import Sum
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    SincronizacionBancaria,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.empresa.models import Sede
from services.maildigester.soportes_pago import enmascarar_cuenta

TOLERANCIA_APLICACION = Decimal("0.01")


class UUIDOrPKRelatedField(serializers.PrimaryKeyRelatedField):
    """Field that accepts either UUID (string) or internal PK (integer) for lookups."""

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


class CuentaBancariaSerializer(serializers.ModelSerializer):
    """Serializer for CuentaBancaria."""

    class Meta:
        model = CuentaBancaria
        fields = (
            "id",
            "uuid",
            "nombre",
            "banco",
            "tipo",
            "numero",
            "activo",
        )
        # B-4: 'activo' solo se muta via las acciones dedicadas
        # (activar/desactivar), nunca por el PUT/PATCH generico -- mismo
        # criterio que CO-3 (no bypasear la maquina de estados/flags desde
        # el serializer generico de edicion).
        read_only_fields = ("id", "uuid", "activo")


class ExtractoBancarioListSerializer(serializers.ModelSerializer):
    """Serializer for ExtractoBancario lists with conciliacion summary."""

    cuenta_nombre = serializers.CharField(source="cuenta.nombre", read_only=True)
    cuenta_numero = serializers.CharField(source="cuenta.numero", read_only=True)
    cuenta_uuid = serializers.UUIDField(source="cuenta.uuid", read_only=True)
    total_transacciones = serializers.IntegerField(read_only=True, default=0)
    tx_conciliadas = serializers.IntegerField(read_only=True, default=0)
    tx_pendientes = serializers.SerializerMethodField()
    sede_nombre = serializers.CharField(
        source="sede.nombre", read_only=True, allow_null=True
    )  # BAN-11

    def get_tx_pendientes(self, obj) -> int:
        total = getattr(obj, "total_transacciones", 0) or 0
        conc = getattr(obj, "tx_conciliadas", 0) or 0
        return max(total - conc, 0)

    class Meta:
        model = ExtractoBancario
        fields = (
            "id",
            "uuid",
            "cuenta_id",
            "cuenta_uuid",
            "cuenta_nombre",
            "cuenta_numero",
            "mes",
            "anio",
            "archivo_s3",
            "procesado",
            "saldo_inicial",
            "saldo_final",
            "total_transacciones",
            "tx_conciliadas",
            "tx_pendientes",
            "sede_nombre",  # BAN-11
        )
        read_only_fields = fields


class ExtractoBancarioCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating an ExtractoBancario."""

    cuenta = UUIDOrPKRelatedField(queryset=CuentaBancaria.objects.all())
    sede = UUIDOrPKRelatedField(
        queryset=Sede.objects.all(),
        required=False,
        allow_null=True,
        help_text="UUID de la sede a la que pertenece este extracto (opcional).",
    )  # BAN-11 (DT-SEDE-01)

    class Meta:
        model = ExtractoBancario
        fields = (
            "id",
            "uuid",
            "cuenta",
            "mes",
            "anio",
            "archivo_s3",
            "procesado",
            "saldo_inicial",
            "saldo_final",
            "sede",  # BAN-11
        )
        read_only_fields = ("id", "uuid", "procesado")
        # UniqueConstraint (cuenta, anio, mes) sin empresa: DRF generaria un
        # UniqueTogetherValidator generico; validate() ya da el mensaje de negocio.
        validators = []

    def validate_mes(self, value):
        if not (1 <= value <= 12):
            raise serializers.ValidationError("El mes debe estar entre 1 y 12.")
        return value

    def validate_anio(self, value):
        if not (2000 <= value <= 2100):
            raise serializers.ValidationError("El anio debe ser valido (entre 2000 y 2100).")
        return value

    def validate(self, attrs):
        cuenta = attrs.get("cuenta")
        mes = attrs.get("mes")
        anio = attrs.get("anio")

        # Check for duplicates on creation
        request = self.context.get("request")
        if (
            request
            and request.method == "POST"
            and ExtractoBancario.objects.filter(cuenta=cuenta, mes=mes, anio=anio).exists()
        ):
            raise serializers.ValidationError(
                "Ya existe un extracto registrado para esta cuenta en el periodo indicado."
            )

        return attrs


class ExtractoBancarioDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for ExtractoBancario."""

    cuenta = CuentaBancariaSerializer(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    sede_nombre = serializers.CharField(
        source="sede.nombre", read_only=True, allow_null=True
    )  # BAN-11

    class Meta:
        model = ExtractoBancario
        fields = (
            "id",
            "uuid",
            "cuenta",
            "mes",
            "anio",
            "archivo_s3",
            "procesado",
            "saldo_inicial",
            "saldo_final",
            "created_at",
            "updated_at",
            "sede_nombre",  # BAN-11
        )
        read_only_fields = fields


class TransaccionBancariaListSerializer(serializers.ModelSerializer):
    """Serializer para listados Tabulator con campos de conciliacion y display."""

    extracto_uuid = serializers.UUIDField(source="extracto.uuid", read_only=True)
    tipo_movimiento = serializers.CharField(read_only=True)  # @property: DEBITO | CREDITO
    monto = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)  # abs(valor)
    factura_info = serializers.SerializerMethodField(read_only=True)
    proveedor_info = serializers.SerializerMethodField(read_only=True)
    conciliacion_display = serializers.SerializerMethodField(read_only=True)
    monto_aplicado = serializers.SerializerMethodField(read_only=True)
    monto_pendiente = serializers.SerializerMethodField(read_only=True)
    estado_aplicacion = serializers.SerializerMethodField(read_only=True)

    def _monto_aplicado_total(self, obj):
        # Viene anotado por el selector (Sum) -- evita N+1 en listados.
        return getattr(obj, "monto_aplicado_total", None) or Decimal("0.00")

    def get_monto_aplicado(self, obj) -> str:
        return str(self._monto_aplicado_total(obj))

    def get_monto_pendiente(self, obj) -> str:
        pendiente = abs(obj.valor) - self._monto_aplicado_total(obj)
        return str(max(pendiente, Decimal("0.00")))

    def get_estado_aplicacion(self, obj) -> str:
        aplicado = self._monto_aplicado_total(obj)
        monto = abs(obj.valor)
        if aplicado <= 0:
            return "PENDIENTE"
        if monto - aplicado <= TOLERANCIA_APLICACION:
            return "CONCILIADO"
        return "PARCIAL"

    def get_factura_info(self, obj) -> dict | None:
        """Info snapshot de factura (read-only)."""
        if obj.factura_uuid:
            return {"uuid": str(obj.factura_uuid)}
        return None

    def get_proveedor_info(self, obj) -> dict | None:
        """Info snapshot de proveedor (read-only)."""
        if obj.proveedor_uuid:
            return {"uuid": str(obj.proveedor_uuid)}
        return None

    def get_conciliacion_display(self, obj) -> str:
        partes = []
        if obj.factura_uuid:
            partes.append("Factura")
        if obj.proveedor_uuid:
            partes.append("Proveedor")
        if obj.cliente_uuid:
            partes.append("Cliente")
        if obj.conciliado and partes:
            return "Vinculado: " + " + ".join(partes)
        if obj.conciliado:
            return "Conciliado"
        return "No conciliado"

    class Meta:
        model = TransaccionBancaria
        fields = (
            "id",
            "uuid",
            "extracto_uuid",
            "fecha",
            "descripcion",
            "sucursal",
            "dcto",
            "valor",
            "monto",
            "saldo",
            "tipo_movimiento",
            "factura_uuid",
            "proveedor_uuid",
            "cliente_uuid",
            "conciliado",
            "factura_info",
            "proveedor_info",
            "conciliacion_display",
            "notas_conciliacion",
            "monto_aplicado",
            "monto_pendiente",
            "estado_aplicacion",
        )
        read_only_fields = fields


class TransaccionBancariaDetailSerializer(serializers.ModelSerializer):
    """Serializer de detalle con relacion extracto completa."""

    extracto = ExtractoBancarioDetailSerializer(read_only=True)
    tipo_movimiento = serializers.CharField(read_only=True)
    monto = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    monto_aplicado = serializers.SerializerMethodField(read_only=True)
    monto_pendiente = serializers.SerializerMethodField(read_only=True)
    estado_aplicacion = serializers.SerializerMethodField(read_only=True)

    def _monto_aplicado_total(self, obj):
        total = obj.aplicaciones.aggregate(total=Sum("monto_aplicado"))["total"]
        return total or Decimal("0.00")

    def get_monto_aplicado(self, obj) -> str:
        return str(self._monto_aplicado_total(obj))

    def get_monto_pendiente(self, obj) -> str:
        pendiente = abs(obj.valor) - self._monto_aplicado_total(obj)
        return str(max(pendiente, Decimal("0.00")))

    def get_estado_aplicacion(self, obj) -> str:
        aplicado = self._monto_aplicado_total(obj)
        monto = abs(obj.valor)
        if aplicado <= 0:
            return "PENDIENTE"
        if monto - aplicado <= TOLERANCIA_APLICACION:
            return "CONCILIADO"
        return "PARCIAL"

    class Meta:
        model = TransaccionBancaria
        fields = (
            "id",
            "uuid",
            "extracto",
            "fecha",
            "descripcion",
            "sucursal",
            "dcto",
            "valor",
            "monto",
            "saldo",
            "tipo_movimiento",
            "factura_uuid",
            "proveedor_uuid",
            "cliente_uuid",
            "conciliado",
            "created_at",
            "updated_at",
            "notas_conciliacion",
            "monto_aplicado",
            "monto_pendiente",
            "estado_aplicacion",
        )
        read_only_fields = fields


class TransaccionBancariaConciliarSerializer(serializers.ModelSerializer):
    """PATCH parcial para vincular transaccion con factura, proveedor, cliente y notas."""

    class Meta:
        model = TransaccionBancaria
        fields = (
            "factura_uuid",
            "proveedor_uuid",
            "cliente_uuid",
            "conciliado",
            "notas_conciliacion",
        )

    def validate(self, attrs):
        factura_uuid = attrs.get(
            "factura_uuid", self.instance.factura_uuid if self.instance else None
        )
        proveedor_uuid = attrs.get(
            "proveedor_uuid", self.instance.proveedor_uuid if self.instance else None
        )
        cliente_uuid = attrs.get(
            "cliente_uuid", self.instance.cliente_uuid if self.instance else None
        )
        if factura_uuid or proveedor_uuid or cliente_uuid:
            attrs.setdefault("conciliado", True)
        return attrs


class MovimientoBancarioAplicacionSerializer(serializers.ModelSerializer):
    """Serializer de lectura/creacion para aplicaciones multiples (Fase 5/17)."""

    transaccion_uuid = serializers.UUIDField(source="transaccion.uuid", read_only=True)
    tipo_referencia_display = serializers.CharField(
        source="get_tipo_referencia_display", read_only=True
    )
    # Opcional: el frontend no siempre la envia (el flujo tipico es "aplicar
    # hoy") -- crud_service.crear_aplicacion() la completa con la fecha
    # actual cuando no se especifica.
    fecha_aplicacion = serializers.DateField(required=False)

    class Meta:
        model = MovimientoBancarioAplicacion
        fields = (
            "id",
            "uuid",
            "transaccion_uuid",
            "tipo_referencia",
            "tipo_referencia_display",
            "referencia_uuid",
            "tercero_tipo",
            "tercero_uuid",
            "monto_aplicado",
            "fecha_aplicacion",
            "notas",
            "origen_matching",
            "confianza",
            "created_at",
        )
        read_only_fields = (
            "id",
            "uuid",
            "transaccion_uuid",
            "tipo_referencia_display",
            "created_at",
        )

    def validate_monto_aplicado(self, value):
        if value <= 0:
            raise serializers.ValidationError("El monto aplicado debe ser mayor a 0.")
        return value

    def validate_confianza(self, value):
        if value is not None and not (0 <= value <= 1):
            raise serializers.ValidationError("La confianza debe estar entre 0 y 1.")
        return value


class AsignacionPagoItemSerializer(serializers.Serializer):
    """PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
    (LOOP 5, §40): una linea del payload de /asignar-pago/ -- una factura y el
    monto que se le asigna. El tipo (venta/compra) lo resuelve el signo del
    movimiento, no se repite aqui por factura."""

    factura_uuid = serializers.UUIDField()
    monto = serializers.DecimalField(max_digits=15, decimal_places=2, min_value=Decimal("0.01"))


class TerceroAsignacionSerializer(serializers.Serializer):
    tipo = serializers.ChoiceField(choices=["CLIENTE", "PROVEEDOR"])
    uuid = serializers.UUIDField()


class RegistrarPrestamoSerializer(serializers.Serializer):
    """POST /transacciones/{uuid}/registrar-prestamo/: el abono es un prestamo de un socio a la empresa."""

    proveedor_uuid = serializers.UUIDField(
        help_text="El socio que presto, registrado como tercero en Proveedores."
    )
    notas = serializers.CharField(required=False, allow_blank=True, max_length=500)


class AsignarPagoSerializer(serializers.Serializer):
    """Payload de POST /transacciones/{uuid}/asignar-pago/ -- confirma en una
    sola operacion atomica la asignacion de un movimiento a una o varias
    facturas (§40 del plan). `tercero` es opcional (el usuario puede asignar
    solo por factura sin repetir el cliente/proveedor)."""

    tercero = TerceroAsignacionSerializer(required=False, allow_null=True)
    asignaciones = AsignacionPagoItemSerializer(many=True)

    def validate_asignaciones(self, value):
        if not value:
            raise serializers.ValidationError("Debe incluir al menos una asignacion.")
        return value


class MovimientoBancarioSugerenciaSerializer(serializers.Serializer):
    """Serializer de solo-lectura para los candidatos que produce
    BankTransactionMatchingService (Fase 8). No es un ModelSerializer --
    los candidatos son dicts, nunca se persisten desde aqui."""

    tipo = serializers.CharField()
    uuid = serializers.CharField()
    descripcion = serializers.CharField()
    monto = serializers.CharField(allow_null=True)
    score = serializers.FloatField()
    reason = serializers.ListField(child=serializers.CharField())


class SincronizacionBancariaSerializer(serializers.ModelSerializer):
    """Abono/reversa de un movimiento bancario que no se pudo reflejar en Cartera/CxP (solo lectura)."""

    factura_numero = serializers.SerializerMethodField()

    class Meta:
        model = SincronizacionBancaria
        fields = (
            "uuid",
            "operacion",
            "factura_uuid",
            "factura_numero",
            "monto",
            "fecha",
            "motivo",
            "estado",
            "intentos",
            "ultimo_error",
            "resuelta_en",
            "created_at",
        )
        read_only_fields = fields

    def get_factura_numero(self, obj) -> str | None:
        from apps.facturas.models import Factura

        return (
            Factura.objects.filter(uuid=obj.factura_uuid).values_list("numero", flat=True).first()
        )


class AnalizarExtractoInputSerializer(serializers.Serializer):
    archivo = serializers.FileField()
    cuenta_uuid = serializers.UUIDField(required=False, allow_null=True)


class SoportePagoCorreoSerializer(serializers.ModelSerializer):
    """Soporte de pago hallado en el correo (solo lectura). Las cuentas se muestran enmascaradas."""

    clase_display = serializers.CharField(source="get_clase_display", read_only=True)
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    cuenta_origen_mascara = serializers.SerializerMethodField()
    cuenta_destino_mascara = serializers.SerializerMethodField()
    cuenta_bancaria_nombre = serializers.CharField(
        source="cuenta_bancaria.nombre", read_only=True, default=None
    )
    transaccion_uuid = serializers.UUIDField(
        source="transaccion.uuid", read_only=True, default=None
    )
    asociacion_cliente = serializers.SerializerMethodField()

    class Meta:
        model = SoportePagoCorreo
        fields = (
            "uuid",
            "recibido_en",
            "asunto",
            "remitente",
            "nombre_adjunto",
            "clase",
            "clase_display",
            "motivo_clasificacion",
            "estado",
            "estado_display",
            "banco",
            "monto",
            "fecha_pago",
            "referencia",
            "cuenta_origen_mascara",
            "cuenta_destino_mascara",
            "beneficiario",
            "pagador",
            "sentido",
            "facturas_referidas",
            "documento_tercero",
            "cuenta_bancaria_nombre",
            "transaccion_uuid",
            "asociacion_cliente",
            "created_at",
        )
        read_only_fields = fields

    @extend_schema_field(serializers.JSONField(allow_null=True))
    def get_asociacion_cliente(self, obj):
        """Con ?cliente=: el pago del extracto que respalda y las facturas a las que se asocia."""
        mapa = self.context.get("asociaciones_cliente")
        if mapa is None:
            return None
        return mapa.get(str(obj.uuid))

    @extend_schema_field(serializers.CharField())
    def get_cuenta_origen_mascara(self, obj) -> str:
        return enmascarar_cuenta(obj.cuenta_origen)

    @extend_schema_field(serializers.CharField())
    def get_cuenta_destino_mascara(self, obj) -> str:
        return enmascarar_cuenta(obj.cuenta_destino)


class AuditoriaCobrosClienteQuerySerializer(serializers.Serializer):
    cliente = serializers.UUIDField()
    desde = serializers.DateField(required=False, allow_null=True, default=None)
    hasta = serializers.DateField(required=False, allow_null=True, default=None)


class AsignacionAuditoriaCobroSerializer(serializers.Serializer):
    factura_uuid = serializers.UUIDField()
    monto = serializers.DecimalField(max_digits=15, decimal_places=2, min_value=Decimal("0.01"))


class ConfirmarAsociacionCobroSerializer(serializers.Serializer):
    """Registra en Bancos la asociacion de un abono con sus facturas (y el abono en Cartera)."""

    cliente = serializers.UUIDField()
    transaccion_uuid = serializers.UUIDField()
    soporte_uuid = serializers.UUIDField(required=False, allow_null=True, default=None)
    asignaciones = AsignacionAuditoriaCobroSerializer(many=True, allow_empty=False)


class EscanearSoportesPagoSerializer(serializers.Serializer):
    """`buzon` es opcional solo si hay un unico buzon activo (o ninguno: 422 claro); con 2+ buzones
    activos, `SoportesPagoCorreoService._resolver_buzon` exige elegir uno (ya no toma el primero por
    id en silencio). `after_uid` sin enviar retoma el cursor de ESE buzon (`SoportesPagoBuzonEstado`)
    en vez de revisar el correo desde cero en cada busqueda."""

    desde = serializers.DateField(required=False, default=date(2026, 1, 1))
    hasta = serializers.DateField(required=False, allow_null=True, default=None)
    after_uid = serializers.IntegerField(required=False, allow_null=True, default=None, min_value=1)
    buzon = serializers.UUIDField(required=False, allow_null=True, default=None)


class VincularSoportePagoSerializer(serializers.Serializer):
    transaccion = serializers.UUIDField()


class CambiarEstadoSoportePagoSerializer(serializers.Serializer):
    estado = serializers.ChoiceField(choices=["IGNORADO", "PENDIENTE"])


class EmparejarClientesSerializer(serializers.Serializer):
    """Entrada de emparejar movimientos del extracto con pagos de clientes (simular o aplicar)."""

    modo = serializers.ChoiceField(choices=["simular", "aplicar"], default="simular")
    confianza_minima = serializers.ChoiceField(choices=["EXACTA", "PROBABLE"], default="EXACTA")
    desde = serializers.DateField(required=False, allow_null=True, default=None)
    hasta = serializers.DateField(required=False, allow_null=True, default=None)
    extracto = serializers.UUIDField(required=False, allow_null=True, default=None)
    transacciones = serializers.ListField(
        child=serializers.UUIDField(), required=False, allow_empty=True, default=list
    )


class AprenderCuentasSerializer(serializers.Serializer):
    modo = serializers.ChoiceField(choices=["simular", "aplicar"], default="simular")
