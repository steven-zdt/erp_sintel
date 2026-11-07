"""
Serializadores DRF del Dashboard (contratos de los DTOs del Pull Model).
"""

from rest_framework import serializers

# --- Serializers v3.9.4 --- Pull Model DTOs ---


class WidgetFacturasSerializer(serializers.Serializer):
    """Serializer para métricas de Facturas (WidgetFacturasDTO)."""

    total_facturas = serializers.IntegerField()
    facturas_pendientes = serializers.IntegerField()
    facturas_vencidas = serializers.IntegerField()
    ingresos_mes = serializers.DecimalField(max_digits=15, decimal_places=2)
    ingresos_promedio = serializers.DecimalField(max_digits=15, decimal_places=2)


class WidgetInventarioSerializer(serializers.Serializer):
    """Serializer para métricas de Inventario (WidgetInventarioDTO)."""

    total_productos = serializers.IntegerField()
    productos_bajo_stock = serializers.IntegerField()
    movimientos_mes = serializers.IntegerField()
    valor_inventario = serializers.DecimalField(max_digits=15, decimal_places=2)
    rotacion_promedio = serializers.DecimalField(max_digits=15, decimal_places=2)


class WidgetEmpleadosSerializer(serializers.Serializer):
    """Serializer para métricas de Empleados (WidgetEmpleadosDTO)."""

    total_empleados = serializers.IntegerField()
    empleados_activos = serializers.IntegerField()
    nominas_pendientes = serializers.IntegerField()
    # D9 (auditoria 2026-10-30): el viewset lo sobrescribe a None para VISOR DESPUES de
    # serializar (el total agrega salarios, ver DashboardViewSet.list) -- allow_null=True para
    # que el esquema OpenAPI declarado coincida con lo que un VISOR realmente recibe.
    total_nómina_mes = serializers.DecimalField(max_digits=15, decimal_places=2, allow_null=True)


class WidgetGastosSerializer(serializers.Serializer):
    """Serializer para métricas de Gastos (WidgetGastosDTO)."""

    total_gastos_mes = serializers.DecimalField(max_digits=15, decimal_places=2)
    gastos_pendientes = serializers.IntegerField()
    gastos_anulados = serializers.IntegerField()  # REM P3-03: antes gastos_vencidos, mal etiquetado
    gasto_promedio = serializers.DecimalField(max_digits=15, decimal_places=2)


class WidgetProyectosSerializer(serializers.Serializer):
    """Serializer para métricas de Proyectos (WidgetProyectosDTO)."""

    total_proyectos = serializers.IntegerField()
    proyectos_activos = serializers.IntegerField()
    tareas_pendientes = serializers.IntegerField()
    tareas_vencidas = serializers.IntegerField()


class WidgetClientesSerializer(serializers.Serializer):
    """Serializer para métricas de Clientes (WidgetClientesDTO)."""

    total_clientes = serializers.IntegerField()
    clientes_activos = serializers.IntegerField()
    nuevos_mes = serializers.IntegerField()
    personas_juridicas = serializers.IntegerField()
    retenedores = serializers.IntegerField()


class WidgetProveedoresSerializer(serializers.Serializer):
    """Serializer para métricas de Proveedores (WidgetProveedoresDTO)."""

    total_provedores = serializers.IntegerField()
    total_gastos = serializers.DecimalField(max_digits=15, decimal_places=2)
    cartera_pendiente = serializers.DecimalField(max_digits=15, decimal_places=2)


class KpiSedeParamsSerializer(serializers.Serializer):
    """Filtros de `kpis-por-sede/`: fechas ISO (YYYY-MM-DD), opcionales."""

    fecha_inicio = serializers.DateField(required=False)
    fecha_fin = serializers.DateField(required=False)

    def validate(self, attrs):
        inicio, fin = attrs.get("fecha_inicio"), attrs.get("fecha_fin")
        if inicio and fin and inicio > fin:
            raise serializers.ValidationError(
                {"fecha_fin": "La fecha final no puede ser anterior a la inicial."}
            )
        return attrs


class KpiSedeSerializer(serializers.Serializer):
    """Serializer para indicadores transversales por sede."""

    sede_uuid = serializers.CharField(allow_null=True)
    sede_nombre = serializers.CharField()
    gastos_total = serializers.DecimalField(max_digits=15, decimal_places=2)
    ingresos_total = serializers.DecimalField(max_digits=15, decimal_places=2)
    proyectos_activos = serializers.IntegerField()
    valor_proyectos = serializers.DecimalField(max_digits=15, decimal_places=2)
    movimientos_inventario = serializers.IntegerField()
    margen = serializers.DecimalField(max_digits=15, decimal_places=2)


class DashboardMetricasSerializer(serializers.Serializer):
    """
    Serializer principal para DashboardMetricasDTO v3.9.4.
    Contrato canónico para métricas consolidadas (Pull Model).
    """

    empresa_nombre = serializers.CharField()
    empresa_nit = serializers.CharField()
    fecha_actualizacion = serializers.DateTimeField()
    # True en un periodo historico (2025): el pago de sus facturas no se gestiona.
    periodo_historico = serializers.BooleanField(read_only=True, required=False)
    facturas = WidgetFacturasSerializer()
    inventario = WidgetInventarioSerializer()
    empleados = WidgetEmpleadosSerializer()
    gastos = WidgetGastosSerializer(required=False, allow_null=True)
    proveedores = WidgetProveedoresSerializer(required=False, allow_null=True)
    proyectos = WidgetProyectosSerializer(required=False, allow_null=True)
    clientes = WidgetClientesSerializer(required=False, allow_null=True)
