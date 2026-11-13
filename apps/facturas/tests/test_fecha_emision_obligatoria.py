"""PLAN_ACCION_PARSEO (2026-11-12): la fecha de emision solo sale del documento; nunca se inventa."""

from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.facturas.models import Factura, NaturalezaFactura
from apps.facturas.services.business_service import FacturaBusinessService
from tests.base import SintelTestCase


class FechaEmisionObligatoriaTests(SintelTestCase):
    def _dto(self, **extra):
        dto = {
            "document_type": "invoice.ubl21",
            "tipo": "FE",
            "numero": "FEO-1",
            "emisor": {"nit": "900111222", "razon_social": "Proveedor SA"},
            "receptor": {"nit": self.empresa.nit, "razon_social": self.empresa.razon_social},
            "identificadores": {"cufe": "CUFE-FEO-1-" + "x" * 20},
            "totales": {
                "subtotal": "100.00",
                "impuestos": "19.00",
                "total": "119.00",
                "moneda": "COP",
            },
            "items": [],
        }
        dto.update(extra)
        return dto

    def test_modelo_externo_sin_fecha_no_se_guarda(self):
        with self.assertRaises(ValidationError):
            Factura.objects.create(
                numero="X-1",
                naturaleza=NaturalezaFactura.COMPRA,
                emisor_nit="900111222",
                receptor_nit=self.empresa.nit,
                subtotal=Decimal("1"),
                total=Decimal("1"),
            )
        self.assertFalse(Factura.objects.filter(numero="X-1").exists())

    def test_dto_sin_fecha_o_con_fecha_ilegible_se_rechaza_sin_inventar(self):
        for caso, esperado in (
            ({}, "fecha_emision_ausente"),
            ({"fecha_emision": ""}, "fecha_emision_ausente"),
            ({"fecha_emision": "no-es-fecha"}, "fecha_emision_invalida"),
            ({"fecha_emision": "2026-13-45"}, "fecha_emision_invalida"),
        ):
            with self.subTest(caso=caso):
                resultado, code = FacturaBusinessService.guardar_desde_dto(
                    self._dto(**caso), xml_text="<xml/>"
                )
                self.assertEqual(code, 422, resultado)
                self.assertEqual(resultado["error"], esperado)
        self.assertFalse(Factura.objects.filter(numero="FEO-1").exists())

    def test_fecha_valida_conserva_exactamente_la_del_documento(self):
        resultado, code = FacturaBusinessService.guardar_desde_dto(
            self._dto(fecha_emision="2025-12-31T22:30:00-05:00"), xml_text="<xml/>"
        )
        self.assertIn(code, (200, 201), resultado)
        f = Factura.objects.get(numero="FEO-1")
        self.assertEqual(f.fecha_emision.isoformat(), "2026-01-01T03:30:00+00:00")
