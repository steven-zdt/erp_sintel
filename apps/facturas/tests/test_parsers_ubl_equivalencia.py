"""
PLAN_ACCION_PARSEO Fase 2 (decision tecnica): el parser PRINCIPAL (`services.document_parser.xml_parser`) es la
unica fuente de verdad. `apps/facturas/utils/ubl_parser.py` solo sobrevive por `fast_get_cufe` (pre-chequeo de
idempotencia); estas pruebas impiden que diverja del principal y fijan que la fecha de emision es la del propio
documento (no la de un envoltorio ni la de una referencia a otro documento).
"""

from django.test import SimpleTestCase

from apps.facturas.utils.ubl_parser import fast_get_cufe
from services.document_parser.xml_parser.parser import parse_to_dto

NS = (
    'xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
    'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
    'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"'
)


def factura(fecha="2025-12-31", hora="22:30:00-05:00", vence="2026-01-30", extra=""):
    issue = f"<cbc:IssueDate>{fecha}</cbc:IssueDate>" if fecha else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice {NS}>
  <cbc:UBLVersionID>UBL 2.1</cbc:UBLVersionID>
  <cbc:ID>SETT1001</cbc:ID>
  <cbc:UUID schemeName="CUFE-SHA384">{"a1b2c3d4" * 12}</cbc:UUID>
  {issue}
  <cbc:IssueTime>{hora}</cbc:IssueTime>
  <cbc:DueDate>{vence}</cbc:DueDate>
  <cbc:InvoiceTypeCode>01</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>COP</cbc:DocumentCurrencyCode>
  {extra}
  <cac:AccountingSupplierParty><cac:Party>
    <cac:PartyTaxScheme><cbc:RegistrationName>Proveedor SA</cbc:RegistrationName>
      <cbc:CompanyID schemeID="1">900111222</cbc:CompanyID></cac:PartyTaxScheme>
    <cac:PartyLegalEntity><cbc:RegistrationName>Proveedor SA</cbc:RegistrationName>
      <cbc:CompanyID schemeID="1">900111222</cbc:CompanyID></cac:PartyLegalEntity>
  </cac:Party></cac:AccountingSupplierParty>
  <cac:AccountingCustomerParty><cac:Party>
    <cac:PartyTaxScheme><cbc:RegistrationName>Cliente SAS</cbc:RegistrationName>
      <cbc:CompanyID schemeID="2">901123299</cbc:CompanyID></cac:PartyTaxScheme>
    <cac:PartyLegalEntity><cbc:RegistrationName>Cliente SAS</cbc:RegistrationName>
      <cbc:CompanyID schemeID="2">901123299</cbc:CompanyID></cac:PartyLegalEntity>
  </cac:Party></cac:AccountingCustomerParty>
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="COP">100.00</cbc:LineExtensionAmount>
    <cbc:TaxExclusiveAmount currencyID="COP">100.00</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount currencyID="COP">119.00</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="COP">119.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
  <cac:InvoiceLine><cbc:ID>1</cbc:ID>
    <cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="COP">100.00</cbc:LineExtensionAmount>
    <cac:Item><cbc:Description>Servicio</cbc:Description></cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="COP">100.00</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>
</Invoice>""".encode()


class ParserUnicoTests(SimpleTestCase):
    def test_cufe_del_helper_legacy_coincide_con_el_principal(self):
        xml = factura()
        dto = parse_to_dto(xml, "f.xml")
        self.assertEqual(fast_get_cufe(xml), dto["identificadores"]["cufe"])
        self.assertEqual(fast_get_cufe(xml), "a1b2c3d4" * 12)

    def test_fecha_de_emision_es_la_del_documento_y_no_el_vencimiento(self):
        dto = parse_to_dto(factura(), "f.xml")
        self.assertTrue(
            dto["fecha_emision"].startswith("2025-12-31T22:30:00"), dto["fecha_emision"]
        )
        self.assertNotIn("2026-01-30", dto["fecha_emision"])

    def test_sin_issuedate_no_se_inventa_fecha(self):
        dto = parse_to_dto(factura(fecha=""), "f.xml")
        self.assertFalse(dto.get("fecha_emision"), dto.get("fecha_emision"))

    def test_una_issuedate_de_una_referencia_no_reemplaza_la_propia(self):
        ref = (
            "<cac:BillingReference><cac:InvoiceDocumentReference><cbc:ID>OTRA</cbc:ID>"
            "<cbc:IssueDate>2024-01-05</cbc:IssueDate></cac:InvoiceDocumentReference></cac:BillingReference>"
        )
        dto = parse_to_dto(factura(extra=ref), "f.xml")
        self.assertTrue(dto["fecha_emision"].startswith("2025-12-31"), dto["fecha_emision"])
