"""
API Mixins para Gastos - Inyeccion de servicios en ViewSets (v3.10.1).

SINTEL v3.10.1: Arquitectura Service Layer Modular.
- Hereda de BaseServiceMixin (canonical, consolidado)
- get_qs_list(), get_qs_detail() → BaseServiceMixin
- Mantiene solo métodos service_* específicos de Gastos
"""

from apps.core.api.mixins import BaseServiceMixin
from apps.gastos.services.business_service import (
    GastoBusinessService,
    ResolucionBusinessService,
)
from apps.gastos.services.crud_service import (
    DocumentoCRUDService,
    ResolucionCRUDService,
)
from apps.gastos.services.selectors import (
    DocumentoSelector,
    ResolucionSelector,
)


class GastoServiceMixin(BaseServiceMixin):
    """
    Service mixin para Gasto ViewSet.
    Hereda de BaseServiceMixin para get_qs_list(), get_qs_detail(), etc.
    """

    selector_class = DocumentoSelector
    business_service_class = GastoBusinessService
    crud_service_class = DocumentoCRUDService

    def get_qs_list(self):
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        return self.selector_class.get_list(search=search)

    def service_crear_gasto(self, data):
        """Bridge para creacion de gasto desde ViewSet."""
        return self.business_service_class.procesar_gasto(data)

    def service_anular_gasto(self, gasto, motivo, usuario):
        """Anula un gasto usando business service."""
        return self.business_service_class.anular_gasto(gasto.id, motivo, usuario)

    def service_get_summary(self):
        """Obtiene resumen de gastos usando selector."""
        return self.selector_class.get_summary()


class ResolucionServiceMixin(BaseServiceMixin):
    """
    Service mixin para ResolucionDIAN ViewSet.
    Hereda de BaseServiceMixin para get_qs_list(), get_qs_detail(), etc.
    """

    selector_class = ResolucionSelector
    crud_service_class = ResolucionCRUDService
    business_service_class = ResolucionBusinessService

    def get_qs_list(self):
        """Sobrescribe para agregar parámetro vigentes."""
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        solo_vigentes = (
            self.request.query_params.get("vigentes") == "true"
            if hasattr(self, "request")
            else False
        )
        return self.selector_class.get_list(search=search, solo_vigentes=solo_vigentes)

    def service_crear_resolucion(self, serializer):
        """Crea resolucion usando business service."""
        return self.business_service_class.crear_resolucion(data=serializer.validated_data)

    def service_actualizar_resolucion(self, resolucion, serializer):
        """Edita resolucion usando business service."""
        return self.business_service_class.actualizar_resolucion(
            resolucion.id, serializer.validated_data
        )

    def service_desactivar_resolucion(self, resolucion):
        """Desactiva resolucion usando business service."""
        return self.business_service_class.desactivar_resolucion(resolucion.id)

    def service_obtener_vigente(self):
        """Obtiene resolucion vigente usando business service."""
        return self.selector_class.get_vigente()

    def service_obtener_siguiente_numero_soporte(self):
        """Obtiene el siguiente consecutivo para la resolucion vigente."""
        resolucion = self.service_obtener_vigente()
        if not resolucion:
            return None
        return DocumentoCRUDService._obtener_siguiente_consecutivo(resolucion)
