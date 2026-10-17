"""
FacturaServiceMixin — Inyección de dependencias para Controladores (ViewSets).

Responsabilidad única: Proveer acceso estandarizado a la capa de servicios
desde el ViewSet.
"""

from apps.facturas.services.business_service import FacturaBusinessService
from apps.facturas.services.selectors import FacturaSelectors


class FacturaServiceMixin:
    """
    Mixin para FacturaViewSet que delega en la Service Layer modular.
    """

    # --- Acceso a Selectors (v3.5 Zero Waste) ---
    def get_qs_list(self, search=None, sede_ids=None):
        """Retorna QuerySet optimizado para listados."""
        return FacturaSelectors.qs_list(search=search, sede_ids=sede_ids)

    def get_qs_detail(self, sede_ids=None):
        """Retorna QuerySet optimizado para detalle."""
        return FacturaSelectors.qs_detail(sede_ids=sede_ids)

    def get_summary(self):
        """Retorna resumen financiero."""
        return FacturaSelectors.get_summary()

    # --- Acceso a CRUD Service ---
    def service_eliminar(self, instance):
        """
        Elimina una factura y sus relacionados -- solo si esta en BORRADOR
        (REM P0-01, docs/remediation/REM-P0-01.md). Delegado a
        FacturaBusinessService.eliminar_factura() para que la validacion de
        estado viva en la capa de negocio, no en el CRUD puro.
        """
        return FacturaBusinessService.eliminar_factura(instance)

    # --- Acceso a Business Service ---
    def service_importar_documento(self, file_bytes, **kwargs):
        """Orquesta la importación de un documento UBL/PDF."""
        return FacturaBusinessService.importar_documento(file_bytes, **kwargs)

    def service_materializar(self, result):
        """Materializa una factura desde un resultado previo del pipeline."""
        return FacturaBusinessService.materializar_desde_result(result)

    def service_obtener_xml(self, factura, tipo):
        """Retorna el XML de un anexo."""
        return FacturaBusinessService.obtener_xml(factura, tipo)
