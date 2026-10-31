"""Regresion: codigos de retencion de WithholdingTaxTotal segun la DIAN (05 ReteIVA, 06 ReteRenta, 07 ReteICA).

Hasta 2026-10-31 el ERP tenia 05 y 06 invertidos: retenciones de renta al 5 % (FVE17300, FVE17753, FVEL17003) quedaron
como ReteIVA, se contabilizaron en la 2367 y salian en la casilla 131 del F-350. Ademas no se leia la base
(TaxableAmount) ni la tarifa (Percent).
"""

from decimal import Decimal

from django.test import SimpleTestCase

from services.document_parser.xml_parser.parser import parse_to_dto


def _retencion(esquema: str, base: str, tarifa: str, valor: str) -> str:
    return f"""
  <cac:WithholdingTaxTotal>
    <cbc:TaxAmount currencyID="COP">{valor}</cbc:TaxAmount>
    <cac:TaxSubtotal>
      <cbc:TaxableAmount currencyID="COP">{base}</cbc:TaxableAmount>
      <cbc:TaxAmount currencyID="COP">{valor}</cbc:TaxAmount>
      <cac:TaxCategory><cbc:Percent>{tarifa}</cbc:Percent>
        <cac:TaxScheme><cbc:ID>{esquema}</cbc:ID></cac:TaxScheme>
      </cac:TaxCategory>
    </cac:TaxSubtotal>
  </cac:WithholdingTaxTotal>"""


def _factura(retenciones: str) -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
  xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
  xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:UBLVersionID>UBL 2.1</cbc:UBLVersionID>
  <cbc:ID>FVE17300</cbc:ID>
  <cbc:IssueDate>2026-01-14</cbc:IssueDate>
  <cbc:InvoiceTypeCode>01</cbc:InvoiceTypeCode>
  <cac:AccountingSupplierParty><cac:Party><cac:PartyTaxScheme>
    <cbc:RegistrationName>PROVEEDOR</cbc:RegistrationName><cbc:CompanyID>900111222</cbc:CompanyID>
  </cac:PartyTaxScheme></cac:Party></cac:AccountingSupplierParty>
  <cac:AccountingCustomerParty><cac:Party><cac:PartyTaxScheme>
    <cbc:RegistrationName>SINTEL</cbc:RegistrationName><cbc:CompanyID>901123299</cbc:CompanyID>
  </cac:PartyTaxScheme></cac:Party></cac:AccountingCustomerParty>
  {retenciones}
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="COP">947600.00</cbc:LineExtensionAmount>
    <cbc:PayableAmount currencyID="COP">1127644.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
</Invoice>""".encode()


class CodigosDeRetencionTests(SimpleTestCase):
    def test_06_es_retencion_en_la_fuente_con_base_y_tarifa(self):
        t = parse_to_dto(_factura(_retencion("06", "947600.00", "5.00", "47380.00")), "f.xml")[
            "totales"
        ]
        self.assertEqual(t["retefuente"], "47380.00")
        self.assertEqual(t["reteiva"], "0.00")
        self.assertEqual((t["retefuente_base"], t["retefuente_porcentaje"]), ("947600.00", "5.000"))

    def test_05_es_reteiva_y_07_reteica(self):
        xml = _factura(
            _retencion("05", "180044.00", "15.00", "27006.60")
            + _retencion("07", "947600.00", "1.104", "10461.50")
        )
        t = parse_to_dto(xml, "f.xml")["totales"]
        self.assertEqual((t["reteiva"], t["reteiva_base"]), ("27006.60", "180044.00"))
        self.assertEqual((t["reteica"], t["reteica_porcentaje"]), ("10461.50", "1.104"))
        self.assertEqual(t["retefuente"], "0.00")
        self.assertNotIn("retefuente_base", t)

    def test_montos_se_suman_por_tipo(self):
        xml = _factura(
            _retencion("06", "100.00", "4.00", "4.00") + _retencion("06", "200.00", "4.00", "8.00")
        )
        t = parse_to_dto(xml, "f.xml")["totales"]
        self.assertEqual((t["retefuente"], t["retefuente_base"]), ("12.00", "300.00"))
        self.assertEqual(Decimal(t["retefuente_porcentaje"]), Decimal("4"))
