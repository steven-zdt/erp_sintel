from apps.core.api.mixins import BaseServiceMixin
from apps.ventas.services.business_service import (
    ResolucionFacturacionBusinessService,
    VentaBusinessService,
)
from apps.ventas.services.crud_service import (
    ResolucionFacturacionCRUDService,
    VentaCRUDService,
)
from apps.ventas.services.selectors import (
    ResolucionFacturacionSelector,
    VentaSelector,
)


class VentaServiceMixin(BaseServiceMixin):
    selector_class = VentaSelector
    business_service_class = VentaBusinessService
    crud_service_class = VentaCRUDService

    def service_crear_borrador(self, payload: dict):
        return self.business_service_class.crear_venta_borrador(payload=payload)

    def service_actualizar_venta(self, venta_uuid: str, payload: dict):
        return self.business_service_class.actualizar_venta_borrador(
            venta_uuid=venta_uuid,
            payload=payload,
        )

    def service_procesar_y_facturar(self, payload: dict, venta_existente=None):
        """
        [OSF Fase F10] Resuelve la sede ACTIVA (BaseServiceMixin._get_sede(),
        mismo criterio que compras usa para OrdenCompra.sede) y la propaga al
        DTO Venta->Factura via un id plano, nunca una FK directa
        Ventas->Facturas (contrato inter-app, ver crear_factura_desde_venta()).

        [COMERCIAL-04] `venta_existente`: pasada por
        `VentaViewSet.procesar_facturar()` cuando la operacion es sobre una
        Venta ya persistida (`{uuid}` en el URL) -- promueve esa misma fila
        en vez de crear una hermana nueva, y resuelve idempotencia real por
        `Venta.uuid`. Ver `VentaBusinessService.procesar_y_facturar_venta()`.
        """
        sede = self._get_sede()
        return self.business_service_class.procesar_y_facturar_venta(
            payload=payload,
            sede_id=sede.id if sede else None,
            venta_existente=venta_existente,
        )

    def service_anular_venta(self, venta_uuid: str):
        return self.business_service_class.anular_venta(venta_uuid=venta_uuid)

    def service_eliminar_venta_sincronizada(self, venta_uuid: str):
        """PLAN_SINCRONIZACION_FACTURAS_VENTAS_FASES: elimina una Venta
        creada/vinculada por sincronizacion (nunca la Factura origen)."""
        return self.business_service_class.eliminar_venta_sincronizada(
            venta_uuid=venta_uuid,
        )

    def service_vincular_factura_existente(self, venta, factura_uuid: str):
        """FACTURAS-UI-CRONO-01: vinculacion manual de una Factura ya
        persistida (naturaleza VENTA) -- nunca crea/emite una Factura."""
        return self.business_service_class.vincular_factura_existente(
            venta=venta,
            factura_uuid=factura_uuid,
            gobernar=True,
        )

    def service_actualizar_gestion_pago(self, venta, data: dict):
        """Integracion Facturas<->Ventas: pass-through de Gestion Manual de
        Pago hacia la Factura vinculada (SSoT sigue siendo Factura)."""
        return self.business_service_class.actualizar_gestion_pago(
            venta=venta,
            data=data,
        )

    def service_registrar_abono(self, venta, monto, observaciones: str = ""):
        """Auditoria 2026-11-01: Ventas es la unica duena del pago de sus facturas."""
        return self.business_service_class.registrar_abono(
            venta=venta,
            monto=monto,
            observaciones=observaciones,
        )

    def service_pagar_completamente(self, venta, observaciones: str = ""):
        return self.business_service_class.pagar_completamente(
            venta=venta,
            observaciones=observaciones,
        )

    def service_listar_pendientes_sincronizacion(self, search: str | None = None):
        """PLAN_SINCRONIZACION_FACTURAS_VENTAS_FASES: Facturas naturaleza
        VENTA (FE) sin Venta comercial vinculada aun."""
        from apps.ventas.services.business_service import FacturaVentaSyncService

        return FacturaVentaSyncService.listar_pendientes(search=search)

    def service_sincronizar_facturas(self, factura_uuids: list):
        """PLAN_SINCRONIZACION_FACTURAS_VENTAS_FASES: vincula (o crea) Venta
        comercial para cada Factura pendiente, unitaria o masivamente."""
        from apps.ventas.services.business_service import FacturaVentaSyncService

        return FacturaVentaSyncService.sincronizar_masivo(factura_uuids)

    def get_qs_list(self):
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        estado = self.request.query_params.get("estado") if hasattr(self, "request") else None
        return self.selector_class.get_list(search=search, estado=estado)

    def get_qs_detail(self):
        venta_uuid = self.kwargs.get(self.lookup_field or "uuid")
        return self.selector_class.get_detail(venta_uuid)


class ResolucionFacturacionServiceMixin(BaseServiceMixin):
    selector_class = ResolucionFacturacionSelector
    business_service_class = ResolucionFacturacionBusinessService
    crud_service_class = ResolucionFacturacionCRUDService

    def service_crear_resolucion(self, payload: dict):
        return self.business_service_class.crear_resolucion(payload=payload)

    def service_actualizar_resolucion(self, resolucion_uuid: str, payload: dict):
        return self.business_service_class.actualizar_resolucion(
            resolucion_uuid=resolucion_uuid,
            payload=payload,
        )

    def service_eliminar_resolucion(self, resolucion_uuid: str):
        return self.business_service_class.eliminar_resolucion(
            resolucion_uuid=resolucion_uuid,
        )

    def get_qs_list(self):
        vigente_only = (
            self.request.query_params.get("vigente") == "true"
            if hasattr(self, "request")
            else False
        )
        return self.selector_class.get_list(vigente_only=vigente_only)

    def get_qs_detail(self):
        resolucion_uuid = self.kwargs.get(self.lookup_field or "uuid")
        return self.selector_class.get_detail(resolucion_uuid)
