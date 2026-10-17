from apps.approvals.services.business_service import ApprovalBusinessService
from apps.approvals.services.selectors import SolicitudAprobacionSelector
from apps.approvals.services.trace_service import ApprovalTraceService
from apps.core.api.mixins import BaseServiceMixin


class SolicitudAprobacionServiceMixin(BaseServiceMixin):
    """Mixin para inyectar logica de negocio y acceso a datos de
    SolicitudAprobacion en el ViewSet (mismo patron que
    RequisicionCompraServiceMixin)."""

    selector_class = SolicitudAprobacionSelector
    business_service_class = ApprovalBusinessService

    def get_qs_list(self):
        estado = self.request.query_params.get("estado") if hasattr(self, "request") else None
        tipo_documento = (
            self.request.query_params.get("tipo_documento") if hasattr(self, "request") else None
        )
        return self.selector_class.get_list(estado=estado, tipo_documento=tipo_documento)

    def get_qs_detail(self, solicitud_uuid: str):
        return self.selector_class.get_detail(solicitud_uuid)

    def _perfil_actual(self):
        return getattr(self.request.user, "perfil", None)

    def service_aprobar(self, solicitud_uuid: str, observacion: str = ""):
        return self.business_service_class.aprobar(
            solicitud_uuid, self._perfil_actual(), observacion
        )

    def service_devolver_para_correccion(self, solicitud_uuid: str, comentario: str):
        return self.business_service_class.devolver_para_correccion(
            solicitud_uuid, self._perfil_actual(), comentario
        )

    def service_trazabilidad(self, solicitud):
        return ApprovalTraceService.construir_trazabilidad(solicitud)
