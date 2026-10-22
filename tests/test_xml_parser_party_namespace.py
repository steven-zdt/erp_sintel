"""Regresion: Party de emisor/receptor con un homonimo en namespace propio antes del UBL cac.

Hallado con un buzon real: facturas de un proveedor tecnologico traen, dentro de un
Header de extension, un `AccountingSupplierParty` de otro namespace SIN PartyTaxScheme y
antes del estandar. El parser tomaba el primero por local-name() y NIT/razon social
quedaban vacios ("Validacion fallida: emisor.nit, receptor.nit").
"""

from django.test import SimpleTestCase

from services.document_parser.xml_parser.parser import parse_to_dto

_PARTY_PROPIO = """
  <ext:Header xmlns:ext="urn:proveedor:ext:GeneralAggregateComponents-1">
    <ext:AccountingSupplierParty><ext:Party><ext:PartyIdentificationID>900123456</ext:PartyIdentificationID></ext:Party></ext:AccountingSupplierParty>
    <ext:AccountingCustomerParty><ext:Party><ext:PartyIdentificationID>800765432</ext:PartyIdentificationID></ext:Party></ext:AccountingCustomerParty>
  </ext:Header>
"""


def _party(rol: str, nit: str, nombre: str) -> str:
    return f"""
  <cac:{rol}><cac:Party>
    <cac:PartyTaxScheme>
      <cbc:RegistrationName>{nombre}</cbc:RegistrationName>
      <cbc:CompanyID schemeID="1">{nit}</cbc:CompanyID>
    </cac:PartyTaxScheme>
    <cac:PartyLegalEntity><cbc:RegistrationName>{nombre}</cbc:RegistrationName></cac:PartyLegalEntity>
  </cac:Party></cac:{rol}>"""


def _factura(prefacio: str) -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
  xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
  xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:UBLVersionID>UBL 2.1</cbc:UBLVersionID>
  <cbc:ID>FE1001</cbc:ID>
  <cbc:IssueDate>2026-10-20</cbc:IssueDate>
  <cbc:IssueTime>10:00:00-05:00</cbc:IssueTime>
  <cbc:InvoiceTypeCode>01</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>COP</cbc:DocumentCurrencyCode>
  {prefacio}
  {_party("AccountingSupplierParty", "900123456", "PROVEEDOR SAS")}
  {_party("AccountingCustomerParty", "800765432", "CLIENTE SAS")}
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="COP">100.00</cbc:LineExtensionAmount>
    <cbc:PayableAmount currencyID="COP">100.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
</Invoice>""".encode()


class PartyConNamespacePropioTests(SimpleTestCase):
    def test_estandar_solo(self):
        dto = parse_to_dto(_factura(""), "f.xml")
        self.assertEqual(dto["emisor"]["nit"], "900123456")
        self.assertEqual(dto["receptor"]["nit"], "800765432")

    def test_homonimo_propio_antes_del_estandar(self):
        dto = parse_to_dto(_factura(_PARTY_PROPIO), "f.xml")
        self.assertEqual(dto["emisor"]["nit"], "900123456")
        self.assertEqual(dto["emisor"]["razon_social"], "PROVEEDOR SAS")
        self.assertEqual(dto["receptor"]["nit"], "800765432")
        self.assertEqual(dto["receptor"]["razon_social"], "CLIENTE SAS")
