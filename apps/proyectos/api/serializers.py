"""
Serializers para Proyectos v3.3 - Alineado con Modelo, Tabulator y Zero Trust (v2.40)

# WARNING: v3.3: Stand-Alone Module (SSoT Strict)
- Serializers alineados con el modelo actual (v3.3)
- Campos optimizados para Tabulator Factory v2.40 (List vs Detail)
- Soporte para snapshots de clientes y responsables
- [SHIELD] Zero Trust: Implementacion de NormalizationMixin obligatoria para inputs
"""

from decimal import Decimal

from rest_framework import serializers

from apps.core.api.utils import NormalizationMixin, UUIDOrPKRelatedField
from apps.empresa.models import Sede
from apps.proyectos.models import (
    AlcanceProyectoVersion,
    AsignacionPersonal,
    CotizacionCostoProyecto,
    DocumentoProyecto,
    HistorialFaseProyecto,
    InversionProyectoInicio,
    ItemPedido,
    ItemPresupuestoProyecto,
    PedidoProyecto,
    Proyecto,
    TareaCorta,
    TareaDiariaProyecto,
)
from apps.proyectos.services.business_service import TRANSICIONES_VALIDAS_FASE
from apps.proyectos.services.cierre_service import normalizar_acciones_mejora
from apps.proyectos.services.documentos_service import resolver_requisitos_transicion
from apps.proyectos.services.tareas_service import TareasDiariasBusinessService

try:
    from apps.facturas.services.business_service import (
        FacturaInterAppAPI as _FacturaInterAppAPI,
    )
except ImportError:
    _FacturaInterAppAPI = None


class ProyectoListSerializer(serializers.ModelSerializer):
    """
    Serializer optimizado para listado Tabulator v3.3.
    Minima exposicion de datos (Need-to-Know) y sin campos anidados pesados.

    # WARNING: Campos alineados con proyectos.page.js:
    - id, codigo, nombre, tipo_servicio_display, estado_display
    - fecha_inicio, fecha_fin_prevista (alias de fecha_fin_estimada)
    """

    tipo_servicio_display = serializers.CharField(
        source="get_tipo_servicio_display", read_only=True
    )
    estado_display = serializers.CharField(source="get_estado_tarea_display", read_only=True)
    fase_actual_display = serializers.CharField(source="get_fase_actual_display", read_only=True)
    # Estado general de cara al usuario, derivado de la fase (D3, 2026-11-15): Por iniciar / En proceso / Cerrado.
    estado_general = serializers.CharField(read_only=True)
    estado_general_display = serializers.CharField(read_only=True)
    fecha_fin_prevista = serializers.DateField(source="fecha_fin_estimada", read_only=True)

    # Snapshots (campos desacoplados)
    cliente_nombre = serializers.CharField(read_only=True)
    responsable_actual_nombre = serializers.CharField(read_only=True)
    responsable_empleado_uuid = serializers.UUIDField(read_only=True, allow_null=True)
    proveedor_nombre = serializers.CharField(read_only=True)
    servicio_nombre = serializers.CharField(
        source="servicio_asociado.nombre", read_only=True, allow_null=True
    )

    # Campos financieros calculados
    costo_total = serializers.SerializerMethodField()
    utilidad_estimada = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    margen_rentabilidad = serializers.DecimalField(max_digits=5, decimal_places=2, read_only=True)
    factura_costo_numero = serializers.CharField(source="factura_costo.numero", read_only=True)
    cotizacion_numero = serializers.CharField(
        source="factura_costo.cotizacion_numero", read_only=True
    )
    cotizacion_uuid = serializers.UUIDField(source="factura_costo.cotizacion_uuid", read_only=True)

    # DT-SEDE-03: sede para KPIs por sede
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, allow_null=True)

    class Meta:
        model = Proyecto
        fields = [
            # Campos basicos (Tabulator)
            "id",
            "uuid",
            "codigo",
            "nombre",
            "tipo_servicio",
            "tipo_servicio_display",
            "fase_actual",
            "fase_actual_display",
            "estado_tarea",
            "estado_display",
            "estado_general",
            "estado_general_display",
            "fecha_inicio",
            "fecha_fin_estimada",
            "fecha_fin_prevista",
            # Snapshots
            "cliente_id",
            "cliente_nombre",
            "responsable_actual_id",
            "responsable_actual_nombre",
            "responsable_empleado_uuid",
            "proveedor_id",
            "proveedor_nombre",
            # Vinculos
            "factura_costo",
            "factura_costo_numero",
            "cotizacion_numero",
            "cotizacion_uuid",
            "servicio_asociado_id",
            "servicio_nombre",
            # Sede (DT-SEDE-03)
            "sede_nombre",
            # Financieros
            "valor_contrato_proyectado",
            "costo_planeado_total",
            "utilidad_planeada",
            "margen_planeado",
            "costo_mano_obra_real",
            "costo_materiales_real",
            "costo_gastos_real",
            "costo_total",
            "utilidad_estimada",
            "margen_rentabilidad",
            # Progreso
            "porcentaje_avance",
            "fecha_cierre_real",
            # Timestamps
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "updated_at",
            "costo_mano_obra_real",
            "costo_materiales_real",
            "costo_gastos_real",
            "utilidad_estimada",
            "margen_rentabilidad",
        ]

    def get_costo_total(self, obj) -> Decimal:
        """Calcula el costo total (mano de obra + materiales + gastos)."""
        return obj.costo_mano_obra_real + obj.costo_materiales_real + obj.costo_gastos_real


class AsignacionPersonalSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    Serializer para asignaciones de personal al proyecto.
    [SHIELD] Zero Trust: Aplica normalizacion de datos en el input.
    """

    rol_display = serializers.CharField(source="get_rol_display", read_only=True)

    class Meta:
        model = AsignacionPersonal
        fields = [
            "id",
            "empleado_id",
            "nombre_colaborador",
            "rol",
            "rol_display",
            "fecha_asignacion",
            "fecha_fin_asignacion",
            "horas_totales_registradas",
            "costo_hora",
            "costo_total_asignacion",
            "activo",
        ]
        read_only_fields = ["id", "costo_total_asignacion"]

    def validate(self, attrs):
        """# WARNING: Zero Trust: Normalizacion estricta antes de persistir."""
        attrs = self.normalize_data(attrs)

        # Validacion de negocio: No permitir asignaciones en proyectos en fase de CIERRE
        proyecto = attrs.get("proyecto") or (self.instance.proyecto if self.instance else None)
        if not proyecto and self.context:
            proyecto = self.context.get("proyecto")
        if (
            not proyecto
            and self.parent
            and hasattr(self.parent, "instance")
            and self.parent.instance
        ):
            proyecto = self.parent.instance

        if proyecto and proyecto.fase_actual == "CIERRE":
            raise serializers.ValidationError(
                "No se pueden agregar o modificar asignaciones de personal para proyectos en fase de CIERRE."
            )
        return attrs


class ItemPedidoSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    Serializer para items de pedido.
    [SHIELD] Zero Trust: Aplica normalizacion de strings numericos.
    """

    subtotal = serializers.SerializerMethodField()

    class Meta:
        model = ItemPedido
        fields = [
            "id",
            "material_ref",
            "nombre_material",
            "cantidad",
            "unidad_medida",
            "precio_unitario",
            "subtotal",
        ]
        read_only_fields = ["id"]

    def get_subtotal(self, obj) -> Decimal:
        """Calcula el subtotal del item."""
        return obj.cantidad * obj.precio_unitario

    def validate(self, attrs):
        """# WARNING: Zero Trust: Normalizacion estricta antes de persistir."""
        attrs = self.normalize_data(attrs)
        return attrs


class PedidoProyectoSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    Serializer para pedidos de recursos del proyecto.
    [SHIELD] Zero Trust: Aplica normalizacion estricta de inputs.
    """

    items = ItemPedidoSerializer(many=True, read_only=True)
    tipo_recurso_display = serializers.CharField(source="get_tipo_recurso_display", read_only=True)
    fuente_suministro_display = serializers.CharField(
        source="get_fuente_suministro_display", read_only=True
    )
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)

    class Meta:
        model = PedidoProyecto
        fields = [
            "id",
            "proyecto",
            "tipo_recurso",
            "tipo_recurso_display",
            "fuente_suministro",
            "fuente_suministro_display",
            "proveedor_id",
            "proveedor_nombre",
            "empleado_encargado_nombre",
            "fecha_solicitud",
            "estado",
            "estado_display",
            "observaciones",
            "archivo_adjunto",
            "items",
        ]
        read_only_fields = ["id", "fecha_solicitud"]

    def validate(self, attrs):
        """
        # WARNING: Zero Trust: Normalizacion estricta y validacion de reglas de negocio.
        """
        attrs = self.normalize_data(attrs)

        # Validacion de negocio: No permitir pedidos en proyectos cerrados
        proyecto = attrs.get("proyecto") or (self.instance.proyecto if self.instance else None)
        if not proyecto and self.context:
            proyecto = self.context.get("proyecto")
        if (
            not proyecto
            and self.parent
            and hasattr(self.parent, "instance")
            and self.parent.instance
        ):
            proyecto = self.parent.instance

        if proyecto and proyecto.fase_actual == "CIERRE":
            raise serializers.ValidationError(
                "No se pueden generar o modificar pedidos para proyectos en fase de CIERRE."
            )
        return attrs


class ItemPresupuestoSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    Serializer para items de presupuesto planeado (v3.5.2).
    Usado en endpoint independiente /api/v1/proyectos/items-presupuesto/
    y anidado en ProyectoDetailSerializer.

    """

    categoria_display = serializers.CharField(source="get_categoria_display", read_only=True)
    origen_display = serializers.CharField(source="get_origen_display", read_only=True)

    # Solo entrada: el proyecto padre (obligatorio al crear; ver _proyecto_de_entrada).
    proyecto_uuid = serializers.UUIDField(
        write_only=True, required=False, help_text="UUID del proyecto (obligatorio al crear)."
    )

    class Meta:
        model = ItemPresupuestoProyecto
        fields = [
            "proyecto_uuid",
            "id",
            "uuid",
            "proyecto_id",
            "categoria",
            "categoria_display",
            "descripcion",
            "cantidad",
            "valor_unitario",
            "subtotal",
            "origen",
            "origen_display",
            "cotizacion_item_uuid",
        ]
        # origen/cotizacion_item_uuid: read-only aqui a proposito (Fase 12/18
        # del plan) -- solo PresupuestoBusinessService.sincronizar_desde_
        # cotizacion() los asigna (origen=COTIZACION); la creacion manual
        # via este serializer siempre fuerza origen=MANUAL en el service
        # layer (crear_item() descarta estos 2 campos si vienen en el
        # payload). Nunca se exponen como escribibles por API.
        read_only_fields = [
            "id",
            "uuid",
            "subtotal",
            "origen",
            "cotizacion_item_uuid",
        ]

    # subtotal = max_digits 15, 2 decimales -> maximo 9 999 999 999 999,99
    SUBTOTAL_MAXIMO = Decimal("10000000000000")

    def validate(self, attrs):
        """Zero Trust: Normalizacion de datos."""
        attrs = self.normalize_data(attrs)
        # cantidad (10 digitos) x valor_unitario (15 digitos) puede superar el campo `subtotal`
        # (15 digitos): sin esta validacion el INSERT fallaba con DataError -> 500.
        instancia = self.instance
        cantidad = attrs.get("cantidad", getattr(instancia, "cantidad", None))
        valor = attrs.get("valor_unitario", getattr(instancia, "valor_unitario", None))
        if cantidad is not None and cantidad <= 0:
            raise serializers.ValidationError({"cantidad": "La cantidad debe ser mayor a 0."})
        if valor is not None and valor < 0:
            raise serializers.ValidationError(
                {"valor_unitario": "El valor unitario no puede ser negativo."}
            )
        if cantidad is not None and valor is not None:
            if abs(Decimal(cantidad) * Decimal(valor)) >= self.SUBTOTAL_MAXIMO:
                raise serializers.ValidationError(
                    {
                        "valor_unitario": "El subtotal (cantidad x valor unitario) excede el maximo permitido."
                    }
                )
        return attrs


class CotizacionCostoProyectoSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    Cotizacion de COSTO de Fase 1 (PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_
    VIABILIDAD_APROBACION, Secciones 15-19). Usada en el endpoint
    independiente /api/v1/proyectos/cotizaciones-costos/.
    """

    categoria_display = serializers.CharField(source="get_categoria_display", read_only=True)

    # Solo entrada: el proyecto padre (obligatorio al crear; ver _proyecto_de_entrada).
    proyecto_uuid = serializers.UUIDField(
        write_only=True, required=False, help_text="UUID del proyecto (obligatorio al crear)."
    )

    class Meta:
        model = CotizacionCostoProyecto
        fields = [
            "proyecto_uuid",
            "id",
            "uuid",
            "proyecto_id",
            "categoria",
            "categoria_display",
            "descripcion",
            "proveedor_id",
            "proveedor_nombre",
            "fecha",
            "numero_documento",
            "valor",
            "moneda",
            "archivo_pdf",
            "observaciones",
            "activo",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "uuid", "activo", "created_at", "updated_at"]

    def validate(self, attrs):
        attrs = self.normalize_data(attrs)
        return attrs


class InversionProyectoInicioSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    Inversion Real de Fase 1 (PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_
    VIABILIDAD_APROBACION, Secciones 20-22). Usada en el endpoint
    independiente /api/v1/proyectos/inversiones-inicio/.
    """

    categoria_display = serializers.CharField(source="get_categoria_display", read_only=True)

    # Solo entrada: el proyecto padre (obligatorio al crear; ver _proyecto_de_entrada).
    proyecto_uuid = serializers.UUIDField(
        write_only=True, required=False, help_text="UUID del proyecto (obligatorio al crear)."
    )

    class Meta:
        model = InversionProyectoInicio
        fields = [
            "proyecto_uuid",
            "id",
            "uuid",
            "proyecto_id",
            "categoria",
            "categoria_display",
            "descripcion",
            "fecha",
            "valor",
            "proveedor_id",
            "proveedor_nombre",
            "documento_referencia",
            "observaciones",
            "activo",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "uuid", "activo", "created_at", "updated_at"]

    def validate(self, attrs):
        attrs = self.normalize_data(attrs)
        return attrs


class DocumentoProyectoSerializer(serializers.ModelSerializer):
    """
    Serializer del expediente documental (Ciclo de Vida Controlado v4.0).

    [SHIELD] No expone la ruta fisica del archivo -- solo metadatos y una
    bandera `tiene_archivo`; la descarga real ocurre exclusivamente via el
    endpoint autenticado `documentos/{uuid}/descargar/` (nunca una URL
    directa), porque el storage es privado (ver models.documentos_storage).
    """

    tipo_documento_display = serializers.CharField(
        source="get_tipo_documento_display", read_only=True
    )
    fase_display = serializers.CharField(source="get_fase_display", read_only=True)
    subido_por_nombre = serializers.SerializerMethodField()
    tiene_archivo = serializers.SerializerMethodField()
    nombre_archivo = serializers.SerializerMethodField()

    class Meta:
        model = DocumentoProyecto
        fields = [
            "uuid",
            "proyecto_id",
            "fase",
            "fase_display",
            "tipo_documento",
            "tipo_documento_display",
            "nombre",
            "nombre_archivo",
            "tiene_archivo",
            "fecha_documento",
            "observaciones",
            "subido_por_nombre",
            "activo",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_subido_por_nombre(self, obj) -> str | None:
        if not obj.subido_por_id:
            return None
        return (
            str(obj.subido_por.user)
            if getattr(obj.subido_por, "user_id", None)
            else str(obj.subido_por)
        )

    def get_tiene_archivo(self, obj) -> bool:
        return bool(obj.archivo)

    def get_nombre_archivo(self, obj) -> str | None:
        if not obj.archivo:
            return None
        return obj.nombre or obj.archivo.name.rsplit("/", 1)[-1]


class HistorialFaseProyectoSerializer(serializers.ModelSerializer):
    """Serializer de solo lectura para el historial append-only de fases."""

    usuario_nombre = serializers.SerializerMethodField()

    class Meta:
        model = HistorialFaseProyecto
        fields = [
            "uuid",
            "proyecto_id",
            "fase_anterior",
            "fase_nueva",
            "usuario_nombre",
            "motivo",
            "created_at",
        ]
        read_only_fields = fields

    def get_usuario_nombre(self, obj) -> str | None:
        if not obj.usuario_id:
            return None
        return str(obj.usuario.user) if getattr(obj.usuario, "user_id", None) else str(obj.usuario)


class AlcanceProyectoVersionSerializer(serializers.ModelSerializer):
    """Solo lectura: historial append-only del alcance confirmado."""

    usuario_nombre = serializers.SerializerMethodField()

    class Meta:
        model = AlcanceProyectoVersion
        fields = [
            "uuid",
            "version",
            "tipo_cambio",
            "motivo",
            "referencia_aprobacion",
            "usuario_nombre",
            "cambios",
            "contenido",
            "created_at",
        ]
        read_only_fields = fields

    def get_usuario_nombre(self, obj) -> str | None:
        if not obj.usuario_id:
            return None
        return str(obj.usuario.user) if getattr(obj.usuario, "user_id", None) else str(obj.usuario)


class ProyectoDetailSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    Serializer completo para detalle de proyecto v3.3 y operaciones Write.

    # WARNING: Incluye todas las relaciones y campos calculados. Excluye datos pesados en listados.
    [SHIELD] Zero Trust: Aplica normalizacion de datos.
    """

    # Display fields
    tipo_servicio_display = serializers.CharField(
        source="get_tipo_servicio_display", read_only=True
    )
    fase_actual_display = serializers.CharField(source="get_fase_actual_display", read_only=True)
    estado_tarea_display = serializers.CharField(source="get_estado_tarea_display", read_only=True)
    # Estado general de cara al usuario, derivado de la fase (D3, 2026-11-15): Por iniciar / En proceso / Cerrado.
    estado_general = serializers.CharField(read_only=True)
    estado_general_display = serializers.CharField(read_only=True)

    # Relaciones anidadas
    equipo_trabajo = AsignacionPersonalSerializer(many=True, read_only=True)
    pedidos = PedidoProyectoSerializer(many=True, read_only=True)
    items_presupuesto = ItemPresupuestoSerializer(many=True, read_only=True)

    # Campos calculados
    costo_total = serializers.SerializerMethodField()
    indicadores_financieros = serializers.SerializerMethodField()

    # Snapshots (informacion desacoplada)
    cliente_info = serializers.SerializerMethodField()
    responsables_info = serializers.SerializerMethodField()
    proveedor_info = serializers.SerializerMethodField()
    # PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_VIABILIDAD_APROBACION, Decision 01:
    # "Supervisor del Proyecto", mismo patron snapshot que proveedor_info.
    supervisor_info = serializers.SerializerMethodField()
    # Ligeros (1 query) para que el frontend pueda pintar el candado de
    # "2. Planeacion" sin esperar al GET completo de .../inicio/ (Seccion
    # 68/69: el resumen pesado de Fase 1 -- facturas/cotizaciones/
    # inversiones/viabilidad -- vive SOLO en ese endpoint dedicado).
    estado_aprobacion_inicio = serializers.SerializerMethodField()
    puede_avanzar_planeacion = serializers.SerializerMethodField()
    # PLAN_REESTRUCTURACION_FASE_3_EJECUCION_FASE_4_CIERRE, Seccion 51/52:
    # mismo patron -- gate ligero para que el frontend pinte el checklist
    # "Listo para Cierre" en Fase 3 sin esperar al GET pesado de .../cierre/.
    puede_cerrar = serializers.SerializerMethodField()
    bloqueos_cierre = serializers.SerializerMethodField()
    servicio_nombre = serializers.CharField(
        source="servicio_asociado.nombre", read_only=True, allow_null=True
    )
    servicio_asociado_uuid = serializers.CharField(
        source="servicio_asociado.uuid", read_only=True, allow_null=True
    )
    movimiento_inventario_uuid = serializers.UUIDField(required=False, allow_null=True)
    movimiento_referencia = serializers.DictField(read_only=True, allow_null=True)
    cotizacion_info = serializers.SerializerMethodField()

    # Cotizacion vinculada (PLAN_PROYECTOS_FASE_2_COTIZACION_RECURSOS_
    # PRESUPUESTO, Fase 39): vinculo DIRECTO Proyecto->Cotizacion, SSoT de
    # Planeacion (reemplaza a cotizacion_info, que la resolvia indirecto via
    # Factura -- ese sigue existiendo por compatibilidad historica, sin
    # tocar). SerializerMethodField (no PrimaryKeyRelatedField) a proposito:
    # expone UUID, nunca el PK entero interno (AGENTS.md Seccion 25.1), y
    # queda SIEMPRE read-only -- "cotizacion" nunca se asigna por PATCH
    # directo (Decision/Fase 19: solo via vincular-cotizacion/
    # desvincular-cotizacion/sincronizar-costos-cotizacion).
    cotizacion = serializers.SerializerMethodField()
    # Gobernanza: la plantilla se elige por tipo de servicio (o se fuerza con `plantilla_uuid` al
    # crear); la copia de sus reglas queda en `plantilla_snapshot` y nunca se escribe a mano.
    plantilla = serializers.SerializerMethodField()
    plantilla_uuid = serializers.UUIDField(
        write_only=True,
        required=False,
        allow_null=True,
        help_text="Plantilla de gobernanza (solo al crear). Si no viene se usa la vigente del tipo de servicio.",
    )
    cotizacion_numero = serializers.SerializerMethodField()
    cotizacion_estado = serializers.SerializerMethodField()
    cotizacion_fecha = serializers.SerializerMethodField()
    cotizacion_valor_antes_iva = serializers.SerializerMethodField()
    cotizacion_recursos = serializers.SerializerMethodField()

    # PLAN_PROYECTOS_FASE_3_EJECUCION_TIEMPOS_GASTOS_NO_FACTURABLES: bloque
    # "Control de Tiempo" (Seccion 16/40) y "Gastos No Facturables" (Seccion
    # 10/42) de la Fase 3 -- SerializerMethodField porque son derivados
    # calculados server-side, nunca replicados en JavaScript.
    ejecucion_tiempo = serializers.SerializerMethodField()
    gastos_no_facturables = serializers.SerializerMethodField()

    # Ciclo de Vida Controlado v4.0: checklist de gate documental resuelto
    # server-side, listo para que el frontend (siguiente pasada) lo pinte
    # sin reimplementar la logica de REQUISITOS_TRANSICION en JS.
    requisitos_siguiente_fase = serializers.SerializerMethodField()

    # DT-SEDE-03: sede para KPIs por sede
    sede = UUIDOrPKRelatedField(
        queryset=Sede.objects.only("id", "uuid", "nombre"),
        required=False,
        allow_null=True,
        help_text="UUID de la sede donde se ejecuta el proyecto (opcional)",
    )
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, allow_null=True)

    class Meta:
        model = Proyecto
        fields = "__all__"
        read_only_fields = [
            "id",
            "uuid",
            "created_at",
            "updated_at",
            "costo_mano_obra_real",
            "costo_materiales_real",
            "costo_gastos_real",
            "utilidad_estimada",
            "margen_rentabilidad",
            "costo_planeado_total",
            "utilidad_planeada",
            "margen_planeado",
            # Se asigna al confirmar el cierre (cambiar_fase_proyecto), nunca a mano.
            "fecha_cierre_real",
            "plantilla_snapshot",
        ]
        extra_kwargs = {
            # Configuracion Write-Only para evitar redundancia en la respuesta JSON
            # (La lectura se realiza via cliente_info y responsables_info)
            "servicio_asociado": {"read_only": True},
            "cliente_id": {"write_only": True},
            "cliente_nombre": {"write_only": True},
            "proveedor_id": {"write_only": True},
            "proveedor_nombre": {"write_only": True},
            "supervisor_id": {"write_only": True},
            "supervisor_nombre": {"write_only": True},
            "responsable_actual_id": {"write_only": True},
            "responsable_actual_nombre": {"write_only": True},
            "responsable_comercial_id": {"write_only": True},
            "responsable_comercial_nombre": {"write_only": True},
            "responsable_tecnico_id": {"write_only": True},
            "responsable_tecnico_nombre": {"write_only": True},
            "responsable_operativo_id": {"write_only": True},
            "responsable_operativo_nombre": {"write_only": True},
            "responsable_administrativo_id": {"write_only": True},
            "responsable_administrativo_nombre": {"write_only": True},
        }

    def get_cotizacion(self, obj) -> str | None:
        return str(obj.cotizacion.uuid) if obj.cotizacion_id else None

    def get_plantilla(self, obj) -> str | None:
        return (obj.plantilla_snapshot or {}).get("uuid")

    def get_cotizacion_numero(self, obj) -> str | None:
        return obj.cotizacion.numero_cotizacion if obj.cotizacion_id else None

    def get_cotizacion_estado(self, obj) -> str | None:
        return obj.cotizacion.estado if obj.cotizacion_id else None

    def get_cotizacion_fecha(self, obj) -> str | None:
        if not obj.cotizacion_id or not obj.cotizacion.fecha_emision:
            return None
        return obj.cotizacion.fecha_emision.isoformat()

    def _resumen_cotizacion_cached(self, obj):
        """Memoiza el resumen en el propio `obj` dentro de esta pasada de
        serializacion -- get_cotizacion_valor_antes_iva() y
        get_cotizacion_recursos() lo piden por separado, nunca se calcula
        2 veces para el mismo objeto (Zero Waste)."""
        if not obj.cotizacion_id:
            return None
        if not hasattr(obj, "_cotizacion_resumen_cache"):
            from ..services.cotizacion_planeacion_service import (
                ProyectoCotizacionPlaneacionService,
            )

            obj._cotizacion_resumen_cache = (
                ProyectoCotizacionPlaneacionService.obtener_resumen_cotizacion(obj)
            )
        return obj._cotizacion_resumen_cache

    def get_cotizacion_valor_antes_iva(self, obj) -> str | None:
        resumen = self._resumen_cotizacion_cached(obj)
        return resumen["cotizacion"]["valor_antes_iva"] if resumen else None

    def get_cotizacion_recursos(self, obj) -> dict | None:
        """Fase 39 del plan: resumen Mano de Obra/Materiales/Equipos +
        detalle de items, vía ProyectoCotizacionPlaneacionService -- SSoT
        unica, reutilizada tambien por el endpoint dedicado GET
        .../cotizacion-planeacion/."""
        resumen = self._resumen_cotizacion_cached(obj)
        return resumen["resumen"] if resumen else None

    def get_ejecucion_tiempo(self, obj) -> dict:
        from ..services import calcular_ejecucion_tiempo

        return calcular_ejecucion_tiempo(obj)

    def get_gastos_no_facturables(self, obj) -> dict:
        from ..services import GastosProyectoService

        return GastosProyectoService.get_resumen_gastos_no_facturables(obj)

    def get_cotizacion_info(self, obj) -> dict | None:
        """Resuelve la cotizacion vinculada via Factura.cotizacion_uuid (Zero-Waste).

        Mantenido por compatibilidad historica (Decision A del plan: ya NO
        es la SSoT de Planeacion, ver `cotizacion`/`cotizacion_recursos`
        arriba, que resuelven el vinculo DIRECTO Proyecto->Cotizacion)."""
        if not obj.factura_costo_id or _FacturaInterAppAPI is None:
            return None
        try:
            return _FacturaInterAppAPI.resolve_cotizacion(factura_id=obj.factura_costo_id)
        except Exception:
            return None

    def get_requisitos_siguiente_fase(self, obj) -> dict | None:
        """
        Checklist de documentos requeridos para avanzar desde la fase actual
        a la siguiente (si existe una siguiente fase en la maquina de
        estados). None si ya esta en CIERRE (no hay siguiente).
        """
        siguientes = TRANSICIONES_VALIDAS_FASE.get(obj.fase_actual, set())
        if not siguientes:
            return None
        nueva_fase = next(iter(siguientes))
        return {
            "fase_destino": nueva_fase,
            "requisitos": resolver_requisitos_transicion(obj, obj.fase_actual, nueva_fase),
        }

    def to_internal_value(self, data):
        """
        Convierte strings vacios a None en los campos responsable_*_id ANTES
        de la validacion de tipo por campo.

        WARNING: responsable_*_id son IntegerField -- DRF rechaza '' con
        "Introduzca un numero entero valido" durante run_validation() del
        campo individual, que ocurre ANTES de validate(). La limpieza de
        string vacio que ya existia en validate() (mas abajo) nunca se
        alcanzaba para estos campos por esta razon; se mantiene ahi para
        los campos que SI llegan (ya limpios) como defensa adicional.
        """
        responsable_id_fields = [
            "responsable_comercial_id",
            "responsable_tecnico_id",
            "responsable_operativo_id",
            "responsable_administrativo_id",
        ]
        if hasattr(data, "copy"):
            data = data.copy()
            for field in responsable_id_fields:
                if field in data and data[field] == "":
                    data[field] = None
        return super().to_internal_value(data)

    def validate(self, attrs):
        """
        # WARNING: Zero Trust: Limpieza y normalizacion de todos los datos ingresados.
        Phase-based validation: Only require responsables for their designated phase and later.
        """
        attrs = self.normalize_data(attrs)

        # Rangos de negocio: fechas coherentes, contrato no negativo, avance 0-100.
        instancia = self.instance
        inicio = attrs.get("fecha_inicio", getattr(instancia, "fecha_inicio", None))
        fin = attrs.get("fecha_fin_estimada", getattr(instancia, "fecha_fin_estimada", None))
        if inicio and fin and fin < inicio:
            raise serializers.ValidationError(
                {"fecha_fin_estimada": "La fecha fin estimada no puede ser anterior al inicio."}
            )
        valor = attrs.get("valor_contrato_proyectado")
        if valor is not None and valor < 0:
            raise serializers.ValidationError(
                {"valor_contrato_proyectado": "El valor del contrato no puede ser negativo."}
            )
        avance = attrs.get("porcentaje_avance")
        if avance is not None and not 0 <= avance <= 100:
            raise serializers.ValidationError(
                {"porcentaje_avance": "El porcentaje de avance debe estar entre 0 y 100."}
            )

        if "acciones_mejora" in attrs:
            attrs["acciones_mejora"] = normalizar_acciones_mejora(attrs["acciones_mejora"])

        # Get the project's current phase (from instance if updating, from attrs if creating)
        proyecto = self.instance if self.instance else None
        fase_actual = attrs.get("fase_actual") or (proyecto.fase_actual if proyecto else "BORRADOR")

        # Phase mapping to numeric values
        PHASE_LEVELS = {
            "BORRADOR": 0,
            "INICIO": 1,
            "PLANEACION": 2,
            "EJECUCION": 3,
            "CIERRE": 4,
        }

        current_phase_level = PHASE_LEVELS.get(fase_actual, 0)

        # Bloqueo de edicion en fase CIERRE: mismo criterio ya aplicado a
        # asignaciones/pedidos/tareas/presupuesto (ver AsignacionPersonalSerializer,
        # PedidoProyectoSerializer, tareas_service.py, presupuesto_service.py).
        # PLAN_REESTRUCTURACION_FASE_3_EJECUCION_FASE_4_CIERRE, Seccion 26/40:
        # Fase 4 es un consolidado READ-ONLY -- ya NO existe un carve-out
        # para avance/estado/actas (esos campos se completan ANTES de
        # cerrar, en Fase 3). Antes este bloque permitia seguir editandolos
        # incluso despues de CIERRE, contradiciendo "Cierre read-only".
        # Plan de reestructuracion del flujo (2026-12-04): en Fase 4 se cargan el Acta firmada y
        # el cierre administrativo (retroalimentacion, acciones de mejora) HASTA el cierre
        # definitivo; despues todo es de solo lectura.
        if proyecto and proyecto.fase_actual == "CIERRE" and attrs:
            campos_cierre = {
                "acta_entrega_archivo",
                "informe_final_archivo",
                "observaciones_cierre",
                "resumen_administrativo",
                "retroalimentacion",
                "acciones_mejora",
            }
            if proyecto.cierre_definitivo_en or set(attrs) - campos_cierre:
                raise serializers.ValidationError(
                    "El proyecto esta en fase de CIERRE: es un consolidado de solo lectura, no admite modificaciones."
                )

        # Convert empty strings to None for responsable_*_id fields (avoid
        # "invalid integer" errors). WARNING: los campos _nombre companion
        # son CharField sin null=True en BD (solo blank=True) -- convertirlos
        # a None aqui causaba NotNullViolation al guardar. '' ya es su valor
        # vacio correcto, no se tocan.
        responsable_fields = [
            "responsable_comercial_id",
            "responsable_tecnico_id",
            "responsable_operativo_id",
            "responsable_administrativo_id",
        ]

        for field in responsable_fields:
            if field in attrs and attrs[field] == "":
                attrs[field] = None

        # Phase-based validation: require responsables only if fase_actual allows it
        if current_phase_level >= PHASE_LEVELS["INICIO"]:
            # Phase 1+: responsable_comercial is optional (form shows it but doesn't force it)
            pass

        if current_phase_level >= PHASE_LEVELS["PLANEACION"]:
            # Phase 2+: responsable_tecnico is optional (form shows it but doesn't force it)
            pass

        if current_phase_level >= PHASE_LEVELS["EJECUCION"]:
            # Phase 3+: responsable_operativo is optional
            pass

        if current_phase_level >= PHASE_LEVELS["CIERRE"]:
            # Phase 4: responsable_administrativo is optional
            pass

        # Note: All responsables are optional by design to allow flexibility.
        # The template controls visibility, but the API accepts any phase configuration.

        return attrs

    def get_costo_total(self, obj) -> Decimal:
        """Calcula el costo total del proyecto."""
        return obj.costo_mano_obra_real + obj.costo_materiales_real + obj.costo_gastos_real

    def get_indicadores_financieros(self, obj) -> dict:
        """
        Indicadores financieros reales y planeados (v3.5.3-fix, GASTOS_PROYECTOS_01).

        BASE: valor_contrato_proyectado es la base de todos los calculos.
        REAL:
          utilidad_real   = valor_contrato - (costo_mano_obra_real + costo_materiales_real + costo_gastos_real)
          margen_real %   = utilidad_real / valor_contrato * 100
        PLANEADO:
          utilidad_plan   = valor_contrato - costo_planeado_total
          margen_plan %   = utilidad_plan / valor_contrato * 100
        VARIACION:
          variacion_costo = costo_planeado_total - costo_total_real
          (positivo = bajo presupuesto, negativo = sobre presupuesto)
        """
        valor_contrato = float(obj.valor_contrato_proyectado or 0)
        costo_mano_obra = float(obj.costo_mano_obra_real or 0)
        costo_materiales = float(obj.costo_materiales_real or 0)
        costo_gastos = float(obj.costo_gastos_real or 0)
        costo_total_real = costo_mano_obra + costo_materiales + costo_gastos
        costo_plan = float(obj.costo_planeado_total or 0)

        utilidad_real = valor_contrato - costo_total_real
        margen_real = (utilidad_real / valor_contrato * 100) if valor_contrato > 0 else 0

        utilidad_plan = float(obj.utilidad_planeada or 0)
        margen_plan = float(obj.margen_planeado or 0)

        # variacion_costo: diferencia presupuesto vs ejecucion
        # positivo = se ejecuto bajo presupuesto, negativo = sobrecosto
        variacion_costo = costo_plan - costo_total_real
        variacion_costo_pct = (variacion_costo / costo_plan * 100) if costo_plan > 0 else 0

        return {
            "real": {
                "valor_contrato": float(valor_contrato),
                "costo_mano_obra": float(costo_mano_obra),
                "costo_materiales": float(costo_materiales),
                "costo_gastos": float(costo_gastos),
                "costo_total": float(costo_total_real),
                "utilidad_estimada": float(utilidad_real),
                "margen_rentabilidad": round(float(margen_real), 2),
            },
            "planeado": {
                "costo_planeado_total": float(costo_plan),
                "utilidad_planeada": float(utilidad_plan),
                "margen_planeado": round(float(margen_plan), 2),
            },
            "variacion": {
                "costo_abs": variacion_costo,
                "costo_pct": round(variacion_costo_pct, 2),
            },
        }

    def get_cliente_info(self, obj) -> dict | None:
        """Informacion del cliente (snapshot)."""
        if obj.cliente_id:
            return {
                "id": obj.cliente_id,
                "nombre": obj.cliente_nombre or "N/A",
            }
        return None

    def get_responsables_info(self, obj) -> dict:
        """Informacion de todos los responsables por fase (snapshots)."""
        return {
            "comercial": {
                "id": obj.responsable_comercial_id,
                "nombre": obj.responsable_comercial_nombre or "N/A",
            },
            "tecnico": {
                "id": obj.responsable_tecnico_id,
                "nombre": obj.responsable_tecnico_nombre or "N/A",
            },
            "operativo": {
                "id": obj.responsable_operativo_id,
                "nombre": obj.responsable_operativo_nombre or "N/A",
            },
            "administrativo": {
                "id": obj.responsable_administrativo_id,
                "nombre": obj.responsable_administrativo_nombre or "N/A",
            },
            "actual": {
                "id": obj.responsable_actual_id,
                "nombre": obj.responsable_actual_nombre or "N/A",
            },
        }

    def get_proveedor_info(self, obj) -> dict | None:
        """Informacion del proveedor (snapshot). UI de Fase 1 lo presenta
        como 'Contratista / Proveedor Principal' (Decision 02 del plan)."""
        if obj.proveedor_id:
            return {
                "id": obj.proveedor_id,
                "nombre": obj.proveedor_nombre or "N/A",
            }
        return None

    def get_supervisor_info(self, obj) -> dict | None:
        """Informacion del supervisor (snapshot, Decision 01 del plan)."""
        if obj.supervisor_id:
            return {
                "id": obj.supervisor_id,
                "nombre": obj.supervisor_nombre or "N/A",
            }
        return None

    def get_estado_aprobacion_inicio(self, obj) -> str:
        from ..services.inicio_service import ProyectoInicioAprobacionService

        solicitud = ProyectoInicioAprobacionService.get_ultima_solicitud(obj)
        return solicitud.estado if solicitud else "SIN_ENVIAR"

    def get_puede_avanzar_planeacion(self, obj) -> bool:
        from ..services.inicio_service import ProyectoInicioAprobacionService

        return ProyectoInicioAprobacionService.can_enter_planeacion(obj)

    def get_puede_cerrar(self, obj) -> bool:
        from ..services.cierre_service import ProyectoCierreGateService

        return ProyectoCierreGateService.puede_cerrar(obj)

    def get_bloqueos_cierre(self, obj) -> list[str]:
        from ..services.cierre_service import ProyectoCierreGateService

        return ProyectoCierreGateService.bloqueos(obj)


class TareaDiariaSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    Serializer para tareas diarias (v3.5.4).
    Usado en endpoint independiente /api/v1/proyectos/tareas-diarias/

    Soporta tareas con periodo [fecha_inicio, fecha_fin].

    Validaciones integradas contra fechas del proyecto y fase CIERRE.
    """

    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    prioridad_display = serializers.CharField(source="get_prioridad_display", read_only=True)
    # PLAN_PROYECTOS_FASE_3_EJECUCION_TIEMPOS_GASTOS_NO_FACTURABLES Seccion
    # 23: criterio de "atrasada" vive unicamente en
    # TareasDiariasBusinessService, nunca se recalcula en JavaScript.
    atrasada = serializers.SerializerMethodField()
    dias_atraso = serializers.SerializerMethodField()

    # Solo entrada: el proyecto padre (obligatorio al crear; ver _proyecto_de_entrada).
    proyecto_uuid = serializers.UUIDField(
        write_only=True, required=False, help_text="UUID del proyecto (obligatorio al crear)."
    )

    class Meta:
        model = TareaDiariaProyecto
        fields = [
            "proyecto_uuid",
            "id",
            "uuid",
            "proyecto_id",
            "fecha_inicio",
            "fecha_fin",
            "titulo",
            "descripcion",
            "estado",
            "estado_display",
            "prioridad",
            "prioridad_display",
            "asignado_a",
            "notas_progreso",
            "es_solicitud_especial",
            "detalle_solicitud",
            "avance",
            "bloqueos",
            "incidencias",
            "atrasada",
            "dias_atraso",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "uuid",
            "estado",  # cambia solo por la accion cambiar-estado
            "estado_display",
            "prioridad_display",
            "atrasada",
            "dias_atraso",
            "created_at",
        ]

    def get_atrasada(self, obj) -> bool:
        return TareasDiariasBusinessService.esta_atrasada(obj)

    def get_dias_atraso(self, obj) -> int:
        return TareasDiariasBusinessService.dias_atraso(obj)

    def validate(self, attrs):
        """
        Zero Trust: Validacion integrada de fechas y fase CIERRE.
        """
        attrs = self.normalize_data(attrs)

        # Obtener proyecto desde datos o desde instancia existente
        proyecto = attrs.get("proyecto") or (self.instance.proyecto if self.instance else None)
        if not proyecto and self.context:
            proyecto = self.context.get("proyecto")

        fecha_inicio = attrs.get("fecha_inicio") or (
            self.instance.fecha_inicio if self.instance else None
        )
        fecha_fin = attrs.get("fecha_fin") or (self.instance.fecha_fin if self.instance else None)

        # Validar rango si tenemos proyecto y ambas fechas
        if proyecto and fecha_inicio and fecha_fin:
            if fecha_inicio > fecha_fin:
                raise serializers.ValidationError(
                    "La fecha de inicio no puede ser posterior a la fecha de fin"
                )
            if proyecto.fecha_fin_estimada and fecha_fin > proyecto.fecha_fin_estimada:
                raise serializers.ValidationError(
                    f"La fecha de fin de la tarea no puede ser posterior a la fecha fin del proyecto ({proyecto.fecha_fin_estimada})"
                )

        # Validar que proyecto NO este en CIERRE
        if proyecto and proyecto.fase_actual == "CIERRE":
            raise serializers.ValidationError(
                "No se pueden crear, modificar o eliminar tareas en proyectos en fase de CIERRE"
            )

        return attrs


class TareaCortaSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    Serializer para tareas cortas v3.10.0.
    Alineado con Tabulator, UUID Lookups y Zero Trust.
    Vinculado a Cliente y Empleado como SSoT de asignacion.
    """

    from apps.clientes.models import Cliente as _Cliente
    from apps.empleados.models import Empleado as _Empleado

    cliente_uuid = serializers.UUIDField(source="cliente.uuid", read_only=True, allow_null=True)
    cliente = UUIDOrPKRelatedField(
        queryset=_Cliente.objects.only("id", "uuid", "razon_social", "numero_documento"),
        required=True,
        write_only=True,
    )
    cliente_nombre = serializers.SerializerMethodField(read_only=True)
    cliente_info = serializers.SerializerMethodField(read_only=True)
    empleado_uuid = serializers.UUIDField(source="empleado.uuid", read_only=True, allow_null=True)
    empleado = UUIDOrPKRelatedField(
        queryset=_Empleado.objects.only("id", "uuid", "primer_nombre", "primer_apellido"),
        required=True,
        write_only=True,
    )
    empleado_nombre = serializers.SerializerMethodField(read_only=True)
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    prioridad_display = serializers.CharField(source="get_prioridad_display", read_only=True)

    class Meta:
        model = TareaCorta
        fields = [
            "id",
            "uuid",
            "cliente_uuid",
            "cliente",
            "cliente_nombre",
            "cliente_info",
            "empleado_uuid",
            "empleado",
            "empleado_nombre",
            "fecha_inicio",
            "fecha_fin",
            "titulo",
            "descripcion",
            "estado",
            "estado_display",
            "prioridad",
            "prioridad_display",
            "notas_progreso",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "uuid",
            "cliente_uuid",
            "cliente_nombre",
            "cliente_info",
            "empleado_uuid",
            "empleado_nombre",
            "estado_display",
            "prioridad_display",
            "created_at",
            "updated_at",
        ]

    def get_cliente_nombre(self, obj) -> str | None:
        if obj.cliente:
            return obj.cliente.razon_social
        return None

    def get_cliente_info(self, obj) -> dict | None:
        if not obj.cliente:
            return None
        return {
            "uuid": str(obj.cliente.uuid),
            "razon_social": obj.cliente.razon_social,
            "numero_documento": obj.cliente.numero_documento,
            "label": obj.cliente.razon_social,
        }

    def get_empleado_nombre(self, obj) -> str | None:
        if obj.empleado:
            partes = [obj.empleado.primer_nombre, obj.empleado.primer_apellido]
            return " ".join(p for p in partes if p).strip() or None
        return None
