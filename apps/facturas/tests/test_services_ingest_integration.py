"""
Tests for facturas.services consuming xml_ingest service.

# WARNING: INTEGRATION TESTS: Verify that importar_ubl_sync invokes ingest_ubl_sync
and then materializes correctly.
"""

from unittest.mock import patch

from apps.facturas.models import Factura, FacturaAnexos
from apps.facturas.services import importar_ubl_sync
from tests.base import SintelTestCase


class ServicesIngestIntegrationTests(SintelTestCase):
    """Test that facturas.services consumes xml_ingest correctly."""

    def setUp(self):
        super().setUp()
        self.set_empresa(
            razon_social="SINTEL",
            nit="901123299",
            dv="1",
            direccion="Calle 123",
            telefono="3001234567",
        )

    def test_importar_ubl_sync_invokes_ingest_ubl_sync(self):
        """Verify that importar_ubl_sync calls ingest_document (pipeline universal).

        Hallazgo real: FacturaBusinessService.importar_documento() (llamado
        por importar_ubl_sync) invoca `ingest_document`, importado
        DIRECTAMENTE en business_service.py (linea 30) -- NO el alias
        `apps.facturas.services.ingest_ubl_sync` que este test
        parcheaba (ese alias solo existe "para que el test de integracion
        pueda parcharlo", pero nunca es la referencia que el codigo de
        produccion realmente usa). Ademas el pipeline universal envuelve
        el resultado en {"dto": {...}} (ver importar_documento():
        `dto = result.get("dto", {})`), no un dict plano.
        """
        xml_bytes = b'<?xml version="1.0"?><Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"><cbc:ID>FV-001</cbc:ID><cbc:IssueDate>2026-01-30</cbc:IssueDate><cac:AccountingSupplierParty><cac:Party><cac:PartyTaxScheme><cbc:CompanyID>901123299</cbc:CompanyID><cbc:RegistrationName>SINTEL</cbc:RegistrationName></cac:PartyTaxScheme></cac:Party></cac:AccountingSupplierParty><cac:AccountingCustomerParty><cac:Party><cac:PartyTaxScheme><cbc:CompanyID>900298074</cbc:CompanyID><cbc:RegistrationName>GVS</cbc:RegistrationName></cac:PartyTaxScheme></cac:Party></cac:AccountingCustomerParty><cac:LegalMonetaryTotal><cbc:TaxExclusiveAmount>1000.00</cbc:TaxExclusiveAmount><cbc:TaxInclusiveAmount>1190.00</cbc:TaxInclusiveAmount><cbc:PayableAmount>1190.00</cbc:PayableAmount></cac:LegalMonetaryTotal></Invoice>'

        with patch("apps.facturas.services.business_service.ingest_document") as mock_ingest:
            mock_ingest.return_value = (
                {
                    "dto": {
                        "numero": "FV-001",
                        "prefijo": "FV",
                        "consecutivo": 1,
                        "fecha_emision": "2026-01-30T00:00:00-05:00",
                        "emisor_nit": "901123299",
                        "emisor_razon_social": "SINTEL",
                        "receptor_nit": "900298074",
                        "receptor_razon_social": "GVS",
                        "moneda": "COP",
                        "subtotal": 1000.00,
                        "impuestos": 190.00,
                        "total": 1190.00,
                        "cufe": None,
                        "naturaleza": None,
                        "ubl_xml": xml_bytes.decode("utf-8"),
                        "application_response_xml": None,
                    },
                },
                200,
            )

            payload, code = importar_ubl_sync(xml_bytes)

            # Verify ingest_document was called with the real keyword contract
            mock_ingest.assert_called_once_with(
                content=xml_bytes,
                filename="ubl.xml",
                preview=False,
                async_mode=False,
            )

            # Verify factura was created
            self.assertIn(code, (200, 201))
            self.assertTrue(Factura.objects.filter(numero="FV-001").exists())

            factura = Factura.objects.get(numero="FV-001")
            self.assertEqual(factura.naturaleza, Factura.Naturaleza.VENTA)  # Emisor == Empresa

            # Verify anexos were created (if persist_anexos=True)
            self.assertTrue(FacturaAnexos.objects.filter(factura=factura).exists())
            anexos = FacturaAnexos.objects.get(factura=factura)
            self.assertIsNotNone(anexos.ubl_xml)

    def test_importar_ubl_sync_handles_parse_error(self):
        """Verify that importar_ubl_sync converts an unhandled ingest_document
        exception into a clean 422 parse_error response.

        FacturaBusinessService.importar_documento() (rama del pipeline
        universal, activa por defecto) ahora envuelve la llamada a
        ingest_document() en try/except, replicando el comportamiento de
        la rama "Fallback legacy". El patch target real es
        business_service.ingest_document (import directo, no el alias
        apps.facturas.services.ingest_ubl_sync).
        """
        xml_bytes = b"<invalid>xml"

        with patch(
            "apps.facturas.services.business_service.ingest_document",
            side_effect=Exception("Parse error"),
        ):
            payload, code = importar_ubl_sync(xml_bytes)

            # Should return error response
            self.assertEqual(code, 422)
            self.assertIn("error", payload)
            self.assertIn("parse_error", payload["error"])
