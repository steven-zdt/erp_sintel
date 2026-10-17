"""
Vistas HTML server-rendered (django-tables2 + HTMX) para los paneles Detail
de los split-pane Master-Detail de Empleados (historial de nominas/
liquidaciones del empleado seleccionado en el Master).

El directorio de Empleados, Contratos, Resoluciones DIAN, Periodos de Nomina,
y los paneles Master de Nominas/Liquidaciones migraron a DataTables -- POST
/api/v1/empleados/{dt,contratos/dt,resoluciones-dian/dt,periodos-nomina/dt,
con-nominas/dt,con-liquidaciones/dt}/ + DataTables JS, ver
docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md (EmpleadoTable/
ContratoTable/ResolucionDIANTable/PeriodoNominaTable/
NominaEmpleadoMasterTable/LiquidacionEmpleadoMasterTable, django-tables2,
retirados junto con sus TableView). Los paneles Detail siguen aqui porque no
son listados planos independientes -- dependen de la seleccion hecha en el
Master (?empleado_uuid=), no de paginacion/busqueda propia.

No reemplazan la API DRF (apps/empleados/api/viewsets.py), que sigue
viva para crear/editar/cancelar/eliminar y para consumidores API-first.
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django_tables2 import SingleTableView

from apps.empleados.models import Devengo, Empleado, LiquidacionPrestacion, PeriodoNomina
from apps.empleados.services.selectors import (
    DevengoSelector,
    EmpleadoSelector,
    PeriodoNominaSelector,
)
from apps.empleados.tables import (
    DevengoDetailTable,
    DevengoPeriodoDetailTable,
    LiquidacionDetailTable,
)


class _EmpleadosTableViewBase(LoginRequiredMixin, SingleTableView):
    table_pagination = {"per_page": 20}


# ============================================================================
# MASTER-DETAIL: Nominas
# ============================================================================


class NominaDetailTableView(_EmpleadosTableViewBase):
    """
    Detail: historico de nominas (Devengo) del empleado indicado en
    ?empleado_uuid=. Retorna el panel completo (header + tabla), no solo la
    tabla, porque el nombre/contador/boton "Nueva Nomina" del header dependen
    del empleado seleccionado en el master.
    """

    table_class = DevengoDetailTable
    template_name = "empleados/partials/tabla_nomina_detalle.html"

    def get_queryset(self):
        empleado_uuid = self.request.GET.get("empleado_uuid")
        if not empleado_uuid:
            self._empleado = None
            return Devengo.objects.none()

        self._empleado = (
            Empleado.objects.filter(uuid=empleado_uuid)
            .only("id", "uuid", "primer_nombre", "primer_apellido", "numero_documento")
            .first()
        )
        if not self._empleado:
            return Devengo.objects.none()

        return DevengoSelector.get_historial(empleado_id=self._empleado.id)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["empleado"] = getattr(self, "_empleado", None)
        return context


class NominaPeriodoDetailTableView(_EmpleadosTableViewBase):
    """
    Detail: TODAS las nominas (Devengo) creadas en el periodo indicado en
    ?periodo_uuid= (PLAN_REDISENO_UX_NOMINA: master de "Nominas (Devengos)"
    pasa de empleados-con-nomina a periodos). Reutiliza DevengoSelector.
    get_by_periodo() -- misma fuente ya usada por PeriodoNominaViewSet.
    empleados_liquidados() en la pestaña "Periodos de Nomina" -- no una
    segunda definicion de "nominas de un periodo".
    """

    table_class = DevengoPeriodoDetailTable
    template_name = "empleados/partials/tabla_nomina_periodo_detalle.html"

    def get_queryset(self):
        periodo_uuid = self.request.GET.get("periodo_uuid")
        if not periodo_uuid:
            self._periodo = None
            return Devengo.objects.none()

        try:
            self._periodo = PeriodoNominaSelector.get_detail(periodo_uuid)
        except PeriodoNomina.DoesNotExist:
            self._periodo = None
            return Devengo.objects.none()

        return DevengoSelector.get_by_periodo(self._periodo.id)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        periodo = getattr(self, "_periodo", None)
        context["periodo"] = periodo
        # PLAN_REDISENO_UX_NOMINA (ciclo "organizar logica", 2026-10-09): el
        # usuario pidio poder agregar un empleado pendiente SIN salir de esta
        # pestaña -- se muestra el conteo aqui y el boton del template abre
        # el mismo PeriodoDetail (Pendientes) ya existente en "Periodos de
        # Nomina", en vez de reconstruir busqueda+alta en una segunda
        # pantalla (misma garantia anti-duplicado de siempre: UniqueConstraint
        # uniq_nomina_activo_per_empleado_periodo + validate() del serializer).
        context["pendientes_count"] = (
            EmpleadoSelector.get_empleados_pendientes_para_periodo(periodo).count()
            if periodo
            else 0
        )
        return context


# ============================================================================
# MASTER-DETAIL: Liquidaciones
# ============================================================================


class LiquidacionDetailTableView(_EmpleadosTableViewBase):
    """
    Detail: historico de liquidaciones del empleado indicado en
    ?empleado_uuid= (y opcionalmente ?tipo_liquidacion=). Retorna el panel
    completo (header + filtros + tabla), mismo motivo que NominaDetailTableView.
    """

    table_class = LiquidacionDetailTable
    template_name = "empleados/partials/tabla_liquidacion_detalle.html"

    def get_queryset(self):
        empleado_uuid = self.request.GET.get("empleado_uuid")
        if not empleado_uuid:
            self._empleado = None
            return LiquidacionPrestacion.objects.none()

        self._empleado = (
            Empleado.objects.filter(uuid=empleado_uuid)
            .only("id", "uuid", "primer_nombre", "primer_apellido", "numero_documento")
            .first()
        )
        if not self._empleado:
            return LiquidacionPrestacion.objects.none()

        qs = LiquidacionPrestacion.objects.filter(
            empleado_id=self._empleado.id
        ).only(
            "id",
            "uuid",
            "tipo_liquidacion",
            "fecha_corte",
            "base_salarial",
            "valor_total",
            "estado",
        )
        tipo = self.request.GET.get("tipo_liquidacion") or None
        if tipo:
            qs = qs.filter(tipo_liquidacion=tipo)
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["empleado"] = getattr(self, "_empleado", None)
        context["tipo_activo"] = self.request.GET.get("tipo_liquidacion") or ""
        return context
