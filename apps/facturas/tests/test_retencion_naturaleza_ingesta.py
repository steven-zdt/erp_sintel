"""
Las retenciones de una factura cargada desde UBL heredan su naturaleza: en una factura de COMPRA las practica la
empresa (COMPRA), en una de VENTA las practica el cliente (VENTA). Antes todas quedaban como VENTA y el F-350 no
veia las retenciones practicadas a proveedores.
"""

from apps.contabilidad.models import Retencion
from apps.facturas.models import Factura
from apps.facturas.services.business_service import FacturaBusinessService
from tests.base import SintelTestCase


class RetencionNaturalezaIngestaTests(SintelTestCase):
    def _dto(self, emisor_nit, receptor_nit, cufe, numero):
        return {
            "document_type": "invoice.ubl21",
            "tipo": "FE",
            "numero": numero,
            "emisor": {"nit": emisor_nit, "razon_social": "EMISOR SAS"},
            "receptor": {"nit": receptor_nit, "razon_social": "RECEPTOR SAS"},
            "identificadores": {"cufe": cufe},
            "totales": {
                "subtotal": "1000.00",
                "impuestos": "190.00",
                "total": "1190.00",
                "moneda": "COP",
                "reteiva": "28.50",
            },
            "fecha_emision": "2026-06-10T10:00:00Z",
            "items": [],
        }

    def _retencion_de(self, cufe):
        factura = Factura.objects.get(cufe=cufe)
        return factura, Retencion.objects.get(
            documento_origen_app="facturas",
            documento_origen_modelo="Factura",
            documento_origen_id=factura.id,
            tipo="RETEIVA",
        )

    def test_factura_de_compra_guarda_la_retencion_como_compra(self):
        cufe = "CUFE-COMPRA-RET-" + "A" * 20
        _, code = FacturaBusinessService.guardar_desde_dto(
            self._dto("900555666", self.empresa.nit, cufe, "FC-RET-1"), xml_text="<xml/>"
        )
        self.assertEqual(code, 201, _)

        factura, ret = self._retencion_de(cufe)
        self.assertEqual(factura.naturaleza, Factura.Naturaleza.COMPRA)
        self.assertEqual(ret.naturaleza, "COMPRA")

    def test_factura_de_venta_guarda_la_retencion_como_venta(self):
        cufe = "CUFE-VENTA-RET-" + "B" * 20
        _, code = FacturaBusinessService.guardar_desde_dto(
            self._dto(self.empresa.nit, "900777888", cufe, "FV-RET-1"), xml_text="<xml/>"
        )
        self.assertEqual(code, 201, _)

        factura, ret = self._retencion_de(cufe)
        self.assertEqual(factura.naturaleza, Factura.Naturaleza.VENTA)
        self.assertEqual(ret.naturaleza, "VENTA")
