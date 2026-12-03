"""
REM P1-02 (docs/remediation/REM-P1-02.md) exigia anular antes de eliminar, tambien con DEBUG=True.
Desde 2026-11-30 (decision del usuario) un gasto se elimina en cualquier estado; se conserva la
cobertura de que el resultado no depende de settings.DEBUG.
"""

from decimal import Decimal

from django.test import override_settings
from rest_framework import status

from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.proveedores.models import Proveedor
from tests.base import SintelTestCase


class GastoDeleteDebugBypassP1_02Tests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.resolucion = ResolucionDIAN.objects.create(
            numero_resolucion="RES-P102-1",
            prefijo="GP102",
            rango_desde=1,
            rango_hasta=1000,
            fecha_resolucion="2026-01-01",
            fecha_fin="2027-01-01",
            vigente=True,
        )
        self.proveedor = Proveedor.objects.create(
            razon_social="Proveedor P1-02",
            numero_documento="P102-1",
            tipo_documento="NIT",
        )

    def _crear_documento(self, anulado=False):
        return DocumentoSoporte.objects.create(
            resolucion_dian=self.resolucion,
            consecutivo=1,
            fecha="2026-06-01",
            proveedor=self.proveedor,
            subtotal=Decimal("1000000"),
            total=Decimal("1000000"),
            descripcion="Gasto P1-02",
            categoria_contable="ARRENDAMIENTOS",
            anulado=anulado,
        )

    @override_settings(DEBUG=True)
    def test_delete_gasto_vigente_en_debug(self):
        documento = self._crear_documento(anulado=False)
        resp = self.api_client.delete(f"/api/v1/gastos/{documento.uuid}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertFalse(DocumentoSoporte.objects.filter(id=documento.id).exists())

    def test_delete_gasto_anulado(self):
        documento = self._crear_documento(anulado=True)
        resp = self.api_client.delete(f"/api/v1/gastos/{documento.uuid}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertFalse(DocumentoSoporte.objects.filter(id=documento.id).exists())
