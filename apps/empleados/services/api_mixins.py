"""
API Mixins para Empleados - Inyeccion de servicios en ViewSets (v3.10.1).

SINTEL v3.10.1: Arquitectura Service Layer Modular.
- Hereda de BaseServiceMixin (canonical, consolidado)
- Mantiene solo métodos service_* específicos de Empleados
"""

from apps.core.api.mixins import BaseServiceMixin
from apps.empleados.models import Empleado
from apps.empleados.services.business_service import (
    ContratoBusinessService,
    DevengoBusinessService,
    EmpleadoBusinessService,
    NominaCalculationService,
)
from apps.empleados.services.selectors import (
    ContratoSelector,
    DevengoSelector,
    EmpleadoSelector,
    NominaSummarySelector,
)
from apps.perfil.services.crud_service import PerfilCRUDService


class EmpleadoServiceMixin(BaseServiceMixin):
    """
    Service mixin para Empleado ViewSet.
    Hereda de BaseServiceMixin para get_qs_list(), get_qs_detail(), etc.
    """

    # Instancias de servicios (pueden ser sobrescritas en subclasses)
    selector_class = EmpleadoSelector
    contrato_selector = ContratoSelector
    devengo_selector = DevengoSelector
    business_service_class = EmpleadoBusinessService
    summary_selector_class = NominaSummarySelector

    def get_qs_list(self):
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        return self.selector_class.get_list(search=search)

    def get_qs_detail(self):
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field or "pk"
        return self.selector_class.get_detail(self.kwargs.get(lookup_url_kwarg))

    def service_crear_empleado(self, serializer):
        """Crea empleado usando business service."""
        return self.business_service_class.crear_empleado(serializer.validated_data)

    def service_actualizar_empleado(self, serializer):
        """Actualiza empleado usando business service."""
        return self.business_service_class.actualizar_empleado(
            serializer.instance, serializer.validated_data
        )

    def service_eliminar_empleado_retirado(self, empleado):
        """Elimina empleado retirado usando business service."""
        return self.business_service_class.eliminar_empleado_retirado(empleado)

    def service_get_nomina_summary(self, request):
        """Obtiene resumen de nomina usando selector."""
        return self.summary_selector_class.get_summary()


class ContratoServiceMixin(BaseServiceMixin):
    """
    Service mixin para Contrato ViewSet.
    """

    selector_class = ContratoSelector
    business_service_class = ContratoBusinessService

    def get_qs_list(self):
        """Sobrescribe para agregar parámetro empleado."""
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        empleado_id = (
            self.request.query_params.get("empleado") if hasattr(self, "request") else None
        )
        if empleado_id:
            try:
                empleado_id = int(empleado_id)
            except TypeError, ValueError:
                empleado_id = None
        return self.selector_class.get_list(search=search, empleado_id=empleado_id)

    def get_empleado_by_id(self, empleado_id):
        """Obtiene empleado por PK recibido en payload ."""
        return EmpleadoSelector.get_by_id(empleado_id)

    def get_contrato_activo_for_empleado(self, empleado_id):
        """Obtiene contrato activo por empleado ."""
        return self.selector_class.get_activo_for_empleado(empleado_id)

    def service_gestionar_contrato(self, empleado, data, contrato_existente=None):
        """Gestiona creacion/actualizacion de contrato."""
        return self.business_service_class.gestionar_contrato(empleado, data, contrato_existente)

    def service_preparar_datos_contrato(self, data, es_creacion=True):
        """Prepara y normaliza datos de contrato."""
        return self.business_service_class.preparar_datos_contrato(data, es_creacion)


class DevengoServiceMixin(BaseServiceMixin):
    """
    Service mixin para Devengo ViewSet.
    """

    selector_class = DevengoSelector
    business_service_class = DevengoBusinessService
    calculation_service_class = NominaCalculationService

    def get_qs_list(self):
        """Sobrescribe para agregar parámetros empleado y periodo_mes."""
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        empleado_id = (
            self.request.query_params.get("empleado") if hasattr(self, "request") else None
        )
        periodo_mes = (
            self.request.query_params.get("periodo_mes") if hasattr(self, "request") else None
        )

        if empleado_id:
            try:
                empleado_id = int(empleado_id)
            except TypeError, ValueError:
                empleado_id = None

        return self.selector_class.get_list(
            search=search, empleado_id=empleado_id, periodo_mes=periodo_mes
        )

    def get_historial_qs(self, empleado_id: int):
        """Retorna queryset de historial de nominas de un empleado."""
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        return self.selector_class.get_historial(empleado_id, search=search)

    def service_procesar_devengo(self, serializer, instance=None):
        """Procesa creacion/actualizacion de devengo con validaciones y calculos."""
        validated_data = serializer.validated_data

        empleado = validated_data.get("empleado", instance.empleado if instance else None)
        contrato = validated_data.get("contrato", instance.contrato if instance else None)

        return self.business_service_class.procesar_devengo(
            empleado=empleado,
            contrato=contrato,
            data=validated_data,
            instance=instance,
        )

    def service_anular_devengo(self, devengo):
        """Anula un devengo."""
        return self.business_service_class.anular_devengo(devengo)

    def service_eliminar_devengo(self, devengo, *args, **kwargs):
        """Elimina un devengo."""
        return self.business_service_class.eliminar_devengo(devengo)

    def service_enviar_revision_individual(self, devengo):
        """DEUDA-31: crea (idempotente) la SolicitudAprobacion individual
        de este devengo -- no decide por si mismo, delega a
        DevengoBusinessService.enviar_a_revision_individual()."""
        perfil = PerfilCRUDService.perfil_de(self.request.user)
        return self.business_service_class.enviar_a_revision_individual(devengo, usuario=perfil)

    def service_marcar_pagado_individual(self, devengo, fecha_pago_real=None):
        """DEUDA-31: registro manual de pago de esta nomina individual
        (requiere que ya este APROBADA)."""
        perfil = PerfilCRUDService.perfil_de(self.request.user)
        return self.business_service_class.marcar_pagado_individual(
            devengo, pagado_por=perfil, fecha_pago_real=fecha_pago_real
        )

    def service_validar_limite_dias(self, payload=None, *args, **kwargs):
        """Valida limite de dias en un mes. Soporta payload o argumentos directos."""

        if payload:
            empleado_id = payload.get("empleado")
            periodo_mes = payload.get("periodo_mes")
            dias_laborados = payload.get("dias_laborados")
            devengo_id_excluir = payload.get("id")
        else:
            empleado_id = kwargs.get("empleado_id")
            periodo_mes = kwargs.get("periodo_mes")
            dias_laborados = kwargs.get("dias_laborados")
            devengo_id_excluir = kwargs.get("devengo_id_excluir")

        return self.business_service_class.validar_limite_dias_mes(
            empleado_id=empleado_id,
            periodo_mes=periodo_mes,
            nuevos_dias=dias_laborados,
            devengo_id_excluir=devengo_id_excluir,
        )

    def service_validar_duplicado(self, payload, exclude_id=None):
        """
        Valida que no exista devengo duplicado.

        WARNING [mision auditoria nomina "sincronizacion backend<->frontend",
        2026-09-10]: bug real encontrado al auditar el contrato JSON con un
        POST real -- este pre-check (corre ANTES de que el serializer
        resuelva el FK) asumia que 'empleado' siempre venia como PK entero,
        y crasheaba con un ValueError interno filtrado al usuario
        ("Field 'id' expected a number but got '<uuid>'") si se enviaba UUID
        -- la forma correcta segun AGENTS.md Sec.14 y lo que
        UUIDOrPKRelatedField acepta explicitamente. Se resuelve aqui el
        mismo UUID-o-PK que el serializer resolveria, ANTES de filtrar.

        `exclude_id`: PK de la nomina que se esta editando (update), para no
        detectarse a si misma como duplicada.
        """
        empleado_id = self._resolver_empleado_id(payload.get("empleado"))
        return self.business_service_class.validar_duplicado(
            empleado_id=empleado_id,
            periodo_mes=payload.get("periodo_mes"),
            fecha_pago=payload.get("fecha_pago"),
            exclude_id=exclude_id,
        )

    @staticmethod
    def _resolver_empleado_id(valor):
        """UUID-o-PK -> PK entero (o None si no resuelve), mismo criterio de
        deteccion que UUIDOrPKRelatedField.to_internal_value() (serializers.py):
        '-' presente y no son puros digitos => es UUID."""
        if valor is None or valor == "":
            return None
        valor_str = str(valor).strip()
        if "-" in valor_str and not valor_str.isdigit():
            return Empleado.objects.filter(uuid=valor_str).values_list("id", flat=True).first()
        try:
            return int(valor_str)
        except TypeError, ValueError:
            return None

    def service_calcular_nomina(self, contrato, dias_laborados, **kwargs):
        """Calcula nomina usando servicio de calculo."""
        return self.calculation_service_class.calcular_liquidacion(
            contrato=contrato, dias_laborados=dias_laborados, **kwargs
        )

    def get_contrato_by_id(self, contrato_id):
        """Obtiene contrato por PK recibido en payload ."""
        return ContratoSelector.get_by_id(contrato_id)

    def get_ultima_nomina_for_empleado(self, empleado_id):
        """Obtiene la ultima nomina de un empleado ."""
        return self.selector_class.get_ultima_for_empleado(empleado_id)

    def exists_devengo_for_periodo(self, empleado_id, periodo_mes):
        """Valida existencia de nomina vigente en un periodo."""
        return self.selector_class.exists_for_periodo(
            empleado_id,
            periodo_mes,
        )
