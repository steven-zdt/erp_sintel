"""
Eliminar facturas (decision del usuario 2026-11-30, reemplaza la guarda REM P0-01): el ADMIN la borra en
cualquier estado, con sus asientos; la vista previa avisa que no se anula ante la DIAN. Sigue disponible la
anulacion para conservar el documento.
"""

from rest_framework import status

from apps.contabilidad.models import AsientoContable
from apps.facturas.models import Factura
from tests.base import SintelTestCase


class EliminarFacturaTests(SintelTestCase):
    def _crear_factura(self, numero, estado, **extra):
        return Factura.objects.create(
            numero=numero,
            consecutivo=1,
            fecha_emision="2026-06-01T00:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit="123",
            receptor_razon_social="Cliente P0-01",
            estado=estado,
            **extra,
        )

    def test_se_elimina_en_cualquier_estado(self):
        for estado in Factura.Estado.values:
            factura = self._crear_factura(f"FA-DEL-{estado}"[:20], estado)
            resp = self.api_client.delete(f"/api/v1/facturas/{factura.uuid}/")
            self.assertEqual(resp.status_code, status.HTTP_200_OK, (estado, resp.content))
            self.assertFalse(Factura.objects.filter(id=factura.id).exists())

    def test_aceptada_por_la_dian_avisa_y_borra_su_asiento(self):
        factura = self._crear_factura("FA-DEL-DIAN", Factura.Estado.ACEPTADA, cufe="cufe-del")
        asiento = AsientoContable.objects.create(
            numero="ASI-DEL-1",
            fecha="2026-06-01",
            descripcion="venta",
            estado="APROBADO",
            documento_origen_app="facturas",
            documento_origen_modelo="Factura",
            documento_origen_id=factura.id,
        )
        url = f"/api/v1/facturas/{factura.uuid}/"

        previa = self.api_client.get(url + "vista-previa-eliminacion/").json()
        self.assertTrue(any("DIAN" in a for a in previa["avisos"]), previa)
        self.assertTrue(AsientoContable.objects.filter(pk=asiento.pk).exists())

        self.assertEqual(self.api_client.delete(url).status_code, status.HTTP_200_OK)
        self.assertFalse(AsientoContable.objects.filter(pk=asiento.pk).exists())

    def test_anulacion_sigue_disponible_para_factura_aceptada(self):
        factura = self._crear_factura("FA-P001-ANULA-VIA", Factura.Estado.ACEPTADA)
        resp = self.api_client.post(
            f"/api/v1/facturas/{factura.uuid}/cambiar-estado/",
            {"estado": "ANULADA"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        factura.refresh_from_db()
        self.assertEqual(factura.estado, Factura.Estado.ANULADA)
