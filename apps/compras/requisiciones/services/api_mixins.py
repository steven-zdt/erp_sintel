from apps.compras.requisiciones.services.business_service import (
    RequisicionCompraBusinessService,
)
from apps.compras.requisiciones.services.crud_service import RequisicionCompraCRUDService
from apps.compras.requisiciones.services.selectors import RequisicionCompraSelector
from apps.compras.services.business_service import OrdenCompraBusinessService
from apps.core.api.mixins import BaseServiceMixin


class RequisicionCompraServiceMixin(BaseServiceMixin):
    """Mixin para inyectar logica de negocio y acceso a datos de
    RequisicionCompra en el ViewSet (mismo patron que
    OrdenCompraServiceMixin en apps.compras.services.api_mixins)."""

    selector_class = RequisicionCompraSelector
    crud_service_class = RequisicionCompraCRUDService
    business_service_class = RequisicionCompraBusinessService

    def get_qs_list(self):
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        estado = self.request.query_params.get("estado") if hasattr(self, "request") else None

        return self.selector_class.get_list(
            search=search,
            estado=estado,
        )

    def get_qs_detail(self, requisicion_uuid: str):
        return self.selector_class.get_detail(requisicion_uuid)

    def service_crear_requisicion(self, data: dict, items_data: list):
        sede = self._get_sede()
        solicitante = self._perfil_actual()
        ok, resultado, codigo = self.business_service_class.crear_requisicion(
            data, items_data, sede, solicitante
        )
        if ok:  # ADMIN: autoaprobada; OPERADOR: a aprobacion del ADMIN (politica de aprobacion)
            resultado = self.business_service_class.aplicar_politica_de_aprobacion(
                resultado, solicitante
            )
        return ok, resultado, codigo

    def service_actualizar_requisicion(
        self, requisicion_uuid: str, data: dict, items_data: list = None
    ):
        return self.business_service_class.actualizar_requisicion(
            requisicion_uuid, data, items_data
        )

    def service_enviar_a_aprobacion(self, requisicion_uuid: str):
        usuario = self._perfil_actual()
        return self.business_service_class.enviar_a_aprobacion(requisicion_uuid, usuario)

    def service_aprobar_requisicion(self, requisicion_uuid: str, comentario: str = ""):
        usuario = self._perfil_actual()
        return self.business_service_class.aprobar_requisicion(
            requisicion_uuid, usuario, comentario
        )

    def service_rechazar_requisicion(self, requisicion_uuid: str, motivo: str):
        usuario = self._perfil_actual()
        return self.business_service_class.rechazar_requisicion(requisicion_uuid, motivo, usuario)

    def service_cancelar_requisicion(self, requisicion_uuid: str, motivo: str = ""):
        usuario = self._perfil_actual()
        return self.business_service_class.cancelar_requisicion(requisicion_uuid, motivo, usuario)

    def service_vincular_cotizacion(self, requisicion_uuid: str, cotizacion_uuid: str, **kwargs):
        return self.business_service_class.vincular_cotizacion(
            requisicion_uuid, cotizacion_uuid, **kwargs
        )

    def service_vincular_cotizaciones(self, requisicion_uuid: str, cotizaciones: list):
        return self.business_service_class.vincular_cotizaciones(requisicion_uuid, cotizaciones)

    def service_vincular_factura(self, requisicion_uuid: str, factura_uuid: str, **kwargs):
        return self.business_service_class.vincular_factura(
            requisicion_uuid, factura_uuid, **kwargs
        )

    def service_crear_orden_desde_requisicion(
        self, requisicion_uuid: str, oc_data: dict, items_ordenados: list
    ):
        sede = self._get_sede()
        ok, resultado, codigo = self.business_service_class.crear_orden_desde_requisicion(
            requisicion_uuid,
            oc_data,
            items_ordenados,
            sede,
        )
        if ok:  # Misma politica que «Nueva orden»: ADMIN aprobada, OPERADOR a aprobacion.
            resultado = OrdenCompraBusinessService.aplicar_politica_de_aprobacion(
                resultado, self._perfil_actual()
            )
        return ok, resultado, codigo

    def service_adjuntar_documento(self, requisicion_uuid: str, data: dict):
        return self.business_service_class.adjuntar_documento(requisicion_uuid, data)

    def service_sincronizar_trazabilidad_proyecto(self, requisicion_uuid: str):
        return self.business_service_class.sincronizar_trazabilidad_proyecto(requisicion_uuid)

    def service_get_siguiente_consecutivo(self) -> int:
        return self.selector_class.get_siguiente_consecutivo()

    def service_get_disponibles_para_orden(self):
        """Fase 7 del plan (#32): Solicitudes de Compra que pueden vincularse a una
        nueva/existente Orden de Compra."""
        return self.selector_class.get_available_for_purchase()
