from rest_framework.exceptions import ValidationError

from apps.compras.services.business_service import (
    OrdenCompraBusinessService,
    RecepcionCompraBusinessService,
)
from apps.compras.services.crud_service import (
    OrdenCompraCRUDService,
    PlantillaOrdenCompraCRUDService,
    RecepcionCompraCRUDService,
)
from apps.compras.services.selectors import (
    OrdenCompraSelector,
    PlantillaOrdenCompraSelector,
    RecepcionCompraSelector,
)
from apps.core.api.mixins import BaseServiceMixin


class PlantillaOrdenCompraServiceMixin(BaseServiceMixin):
    """
    Mixin para inyectar logica de negocios y acceso a datos de Plantillas de Orden de Compra
    en los ViewSets correspondientes.
    """

    selector_class = PlantillaOrdenCompraSelector
    crud_service_class = PlantillaOrdenCompraCRUDService

    def get_qs_list(self, vigente_only: bool = False):
        return self.selector_class.get_list(vigente_only=vigente_only)

    def get_qs_detail(self, plantilla_uuid: str):
        return self.selector_class.get_detail(plantilla_uuid)

    def service_crear_plantilla(self, data: dict):
        """
        Crea una plantilla usando el CRUD service.
        """
        return self.crud_service_class.crear_plantilla(data)

    def service_actualizar_plantilla(self, plantilla_uuid: str, data: dict):
        """
        Actualiza una plantilla existente.
        """
        plantilla = self.selector_class.get_detail(plantilla_uuid).first()
        if not plantilla:
            raise ValidationError({"plantilla": "Plantilla no encontrada."})
        return self.crud_service_class.actualizar_plantilla(plantilla, data)


class OrdenCompraServiceMixin(BaseServiceMixin):
    """
    Mixin para inyectar logica de negocios y acceso a datos de Ordenes de Compra
    en los ViewSets correspondientes.
    """

    selector_class = OrdenCompraSelector
    crud_service_class = OrdenCompraCRUDService
    business_service_class = OrdenCompraBusinessService

    def get_qs_list(self):
        """Listado completo (el alcance por sede/area del CRM no aplica en single-tenant)."""
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        return self.selector_class.get_list(search=search)

    def service_crear_orden_compra(self, data: dict, items_data: list):
        """
        Orquesta la creacion de la Orden de Compra desde el ViewSet.

        [ADR-003] `sede` se resuelve aqui (via _get_sede(), heredado de
        BaseServiceMixin) y se pasa explicita al business service - nunca se
        re-deriva dentro de business_service.py/crud_service.py.
        """
        sede = self._get_sede()
        ok, resultado, codigo = self.business_service_class.crear_orden_compra(
            data, items_data, sede
        )
        if ok:  # ADMIN: autoaprobada; OPERADOR: a aprobacion del ADMIN (politica de aprobacion)
            resultado = self.business_service_class.aplicar_politica_de_aprobacion(
                resultado, self._perfil_actual()
            )
        return ok, resultado, codigo

    def service_actualizar_orden_compra(self, orden_uuid: str, data: dict, items_data: list = None):
        """
        Orquesta la actualizacion de la Orden de Compra y sus items desde el ViewSet.
        """
        return self.business_service_class.actualizar_orden_compra(orden_uuid, data, items_data)

    def service_cambiar_estado(self, orden_uuid: str, nuevo_estado: str):
        """
        Cambia el estado de una Orden de Compra. `usuario` se resuelve aqui
        (mismo patron que RequisicionesApiMixin.service_enviar_a_aprobacion())
        para quedar como solicitante de la SolicitudAprobacion cuando
        nuevo_estado == "PENDIENTE".
        """
        usuario = self._perfil_actual()
        return self.business_service_class.cambiar_estado_orden_compra(
            orden_uuid, nuevo_estado, usuario=usuario
        )

    def service_eliminar_orden_compra(self, orden_uuid: str):
        """
        Elimina fisicamente una Orden de Compra en estado Borrador.
        """
        return self.business_service_class.eliminar_orden_compra(orden_uuid)

    def service_vincular_factura(self, orden_uuid: str, factura_uuid: str):
        """FACTURAS-UI-CRONO-01: vinculacion manual de una Factura ya
        persistida (naturaleza COMPRA) -- nunca crea/emite una Factura."""
        return self.business_service_class.vincular_factura_existente(orden_uuid, factura_uuid)

    def service_desvincular_factura(self, orden_uuid: str):
        """PLAN_VINCULAR_FACTURA_COMPRA_COMPRAS: elimina el vinculo con la
        Factura (nunca la Factura fiscal en si)."""
        return self.business_service_class.desvincular_factura_existente(orden_uuid)

    def service_registrar_pago(self, orden_uuid: str, observaciones: str = ""):
        """Pago rapido: salda la obligacion por pagar de la orden."""
        return self.business_service_class.registrar_pago_orden(orden_uuid, observaciones)

    def service_abonar(self, orden_uuid: str, monto, observaciones: str = ""):
        """Auditoria 2026-11-01: Compras es la unica duena del pago de sus facturas --
        abono parcial (monto propio) sobre la obligacion de esta orden."""
        return self.business_service_class.registrar_abono(orden_uuid, monto, observaciones)

    def service_vincular_requisicion(self, orden_uuid: str, requisicion_uuid: str):
        """Vinculacion manual de una Requisicion existente (con saldo) a
        una Orden ya creada -- complementa la seleccion obligatoria al
        crear."""
        return self.business_service_class.vincular_requisicion_existente(
            orden_uuid, requisicion_uuid
        )

    def service_desvincular_requisicion(self, orden_uuid: str, requisicion_uuid: str):
        """Elimina el vinculo con una Requisicion (nunca la Requisicion en
        si)."""
        return self.business_service_class.desvincular_requisicion_existente(
            orden_uuid, requisicion_uuid
        )

    def service_get_siguiente_consecutivo(self) -> int:
        """
        Obtiene el consecutivo siguiente.
        """
        return self.selector_class.get_siguiente_consecutivo()


class RecepcionCompraServiceMixin(BaseServiceMixin):
    """Mixin para inyectar logica de negocios de Recepcion de Compras (F21)."""

    selector_class = RecepcionCompraSelector
    crud_service_class = RecepcionCompraCRUDService
    business_service_class = RecepcionCompraBusinessService

    def get_qs_list(self, orden_compra_uuid: str = None, estado: str = None):
        return self.selector_class.get_list(
            orden_compra_uuid=orden_compra_uuid,
            estado=estado,
        )

    def get_qs_detail(self, recepcion_uuid: str):
        return self.selector_class.get_detail(recepcion_uuid)

    def service_crear_recepcion(self, data: dict, items_data: list):
        sede = self._get_sede()
        usuario = self._perfil_actual()
        return self.business_service_class.crear_recepcion(data, items_data, sede, usuario)

    def service_confirmar_recepcion(self, recepcion_uuid: str):
        return self.business_service_class.confirmar_recepcion(recepcion_uuid)

    def service_anular_recepcion(self, recepcion_uuid: str):
        return self.business_service_class.anular_recepcion(recepcion_uuid)
