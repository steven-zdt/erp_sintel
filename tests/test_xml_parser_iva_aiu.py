"""Regresion: el IVA de cada linea sale del TaxAmount del XML, no de subtotal x tarifa.

Hallado con FST355 (Conjunto Cerrado Primavera, 2026-01-21): factura con AIU, IVA 19 % solo sobre la utilidad
del 5 % ($36.285,10). El parser recalculaba 19 % sobre todo el bruto ($725.701,96) y el desglose por tarifa de la
liquidacion del F-2593 no cuadraba con la cabecera.
"""

from decimal import Decimal

import pytest
from django.test import SimpleTestCase

from apps.facturas.models import Factura, ItemFactura
from services.document_parser.xml_parser.parser import parse_to_dto


def _impuesto(
    base: str, valor: str, tarifa: str = "19.00", esquema: str = "01", codigo_exencion: str = ""
) -> str:
    exencion_xml = (
        f"<cbc:TaxExemptionReasonCode>{codigo_exencion}</cbc:TaxExemptionReasonCode>"
        if codigo_exencion
        else ""
    )
    return f"""
      <cac:TaxTotal>
        <cbc:TaxAmount currencyID="COP">{valor}</cbc:TaxAmount>
        <cac:TaxSubtotal>
          <cbc:TaxableAmount currencyID="COP">{base}</cbc:TaxableAmount>
          <cbc:TaxAmount currencyID="COP">{valor}</cbc:TaxAmount>
          <cac:TaxCategory><cbc:Percent>{tarifa}</cbc:Percent>{exencion_xml}
            <cac:TaxScheme><cbc:ID>{esquema}</cbc:ID><cbc:Name>IVA</cbc:Name></cac:TaxScheme>
          </cac:TaxCategory>
        </cac:TaxSubtotal>
      </cac:TaxTotal>"""


def _linea(n: int, precio: str, impuestos: str) -> str:
    return f"""
  <cac:InvoiceLine>
    <cbc:ID>{n}</cbc:ID>
    <cbc:InvoicedQuantity unitCode="ZZ">1</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="COP">{precio}</cbc:LineExtensionAmount>
    {impuestos}
    <cac:Item><cbc:Description>Linea {n}</cbc:Description></cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="COP">{precio}</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>"""


def _linea_con_descuento_de_linea(
    n: int, precio_lista: str, linea_extension: str, impuestos: str
) -> str:
    """Patron real 395A231913 (2026-11-03): Price (precio de lista) distinto de
    LineExtensionAmount por un AllowanceCharge de linea -- el nodo AllowanceCharge en si no se
    parsea (el parser confia directo en LineExtensionAmount, igual que confia en el TaxAmount
    para el IVA), asi que no hace falta incluirlo en el fixture."""
    return f"""
  <cac:InvoiceLine>
    <cbc:ID>{n}</cbc:ID>
    <cbc:InvoicedQuantity unitCode="94">1</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="COP">{linea_extension}</cbc:LineExtensionAmount>
    {impuestos}
    <cac:Item><cbc:Description>Linea {n}</cbc:Description></cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="COP">{precio_lista}</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>"""


def _factura(lineas: str) -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
  xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
  xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:UBLVersionID>UBL 2.1</cbc:UBLVersionID>
  <cbc:ID>FST355</cbc:ID>
  <cbc:IssueDate>2026-01-21</cbc:IssueDate>
  <cbc:InvoiceTypeCode>01</cbc:InvoiceTypeCode>
  <cac:AccountingSupplierParty><cac:Party><cac:PartyTaxScheme>
    <cbc:RegistrationName>SINTEL</cbc:RegistrationName><cbc:CompanyID>901123299</cbc:CompanyID>
  </cac:PartyTaxScheme></cac:Party></cac:AccountingSupplierParty>
  <cac:AccountingCustomerParty><cac:Party><cac:PartyTaxScheme>
    <cbc:RegistrationName>CLIENTE</cbc:RegistrationName><cbc:CompanyID>901761387</cbc:CompanyID>
  </cac:PartyTaxScheme></cac:Party></cac:AccountingCustomerParty>
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="COP">3819484.00</cbc:LineExtensionAmount>
    <cbc:PayableAmount currencyID="COP">3855769.10</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
  {lineas}
</Invoice>""".encode()


class IvaDeLineaTests(SimpleTestCase):
    def test_aiu_toma_el_iva_del_xml(self):
        dto = parse_to_dto(
            _factura(_linea(1, "3819484.00", _impuesto("190974.20", "36285.10"))), "f.xml"
        )
        item = dto["items"][0]
        self.assertEqual(item["porcentaje_iva"], Decimal("19.00"))
        self.assertEqual(item["valor_iva"], Decimal("36285.10"))
        self.assertEqual(item["total"], Decimal("3855769.10"))

    def test_sin_monto_en_la_linea_calcula_subtotal_por_tarifa(self):
        sin_monto = _impuesto("1000.00", "").replace(
            '<cbc:TaxAmount currencyID="COP"></cbc:TaxAmount>', ""
        )
        dto = parse_to_dto(_factura(_linea(1, "1000.00", sin_monto)), "f.xml")
        self.assertEqual(dto["items"][0]["valor_iva"], Decimal("190.0000"))

    def test_linea_excluida_sin_iva(self):
        dto = parse_to_dto(
            _factura(_linea(1, "500.00", _impuesto("500.00", "40.00", "8.00", "04"))), "f.xml"
        )
        self.assertEqual(dto["items"][0]["valor_iva"], Decimal("0"))
        self.assertEqual(dto["items"][0]["porcentaje_iva"], Decimal("0.00"))

    def test_captura_codigo_exencion_crudo_sin_interpretar(self):
        """PLAN_ACCION_AUDITORIA_FACTURAS.md Fase 2: el codigo de TaxExemptionReasonCode se
        guarda tal cual, el parser nunca lo clasifica (EXENTA/EXCLUIDA/NO_GRAVADA)."""
        dto = parse_to_dto(
            _factura(
                _linea(1, "100.00", _impuesto("100.00", "0.00", "0.00", "01", codigo_exencion="02"))
            ),
            "f.xml",
        )
        self.assertEqual(dto["items"][0]["codigo_exencion_iva"], "02")

    def test_sin_codigo_de_exencion_en_el_xml_queda_vacio(self):
        dto = parse_to_dto(
            _factura(_linea(1, "3819484.00", _impuesto("190974.20", "36285.10"))), "f.xml"
        )
        self.assertEqual(dto["items"][0]["codigo_exencion_iva"], "")

    def test_descuento_de_linea_usa_lineextensionamount_no_precio_lista(self):
        """Hallazgo real 395A231913 (2026-11-03, usando facturas ya procesadas como ejemplo):
        Price=24990.00 (precio de lista) pero LineExtensionAmount=17129.46 por un AllowanceCharge
        de linea -- 43 de 215 facturas reales (20%) tenian este mismo patron. El subtotal debe
        salir de LineExtensionAmount, igual principio que ya se usa para el IVA."""
        linea = _linea_con_descuento_de_linea(
            1, "24990.00", "17129.46", _impuesto("15055.46", "2860.54")
        )
        dto = parse_to_dto(_factura(linea), "f.xml")
        item = dto["items"][0]
        self.assertEqual(item["subtotal"], Decimal("17129.46"))
        self.assertEqual(item["valor_unitario"], Decimal("17129.46"))
        self.assertEqual(item["valor_iva"], Decimal("2860.54"))
        self.assertEqual(item["total"], Decimal("17129.46") + Decimal("2860.54"))

    def test_sin_lineextensionamount_sigue_usando_cantidad_por_precio(self):
        """Compatibilidad: XML sin LineExtensionAmount en la linea no debe romperse -- se mantiene
        el calculo anterior (cantidad x precio de lista)."""
        linea = """
  <cac:InvoiceLine>
    <cbc:ID>1</cbc:ID>
    <cbc:InvoicedQuantity unitCode="ZZ">2</cbc:InvoicedQuantity>
    <cac:Item><cbc:Description>Linea sin LineExtensionAmount</cbc:Description></cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="COP">500.00</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>"""
        dto = parse_to_dto(_factura(linea), "f.xml")
        self.assertEqual(dto["items"][0]["subtotal"], Decimal("1000.00"))
        self.assertEqual(dto["items"][0]["valor_unitario"], Decimal("500.00"))


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("valor_iva", "esperado"),
    [(Decimal("36285.10"), Decimal("36285.10")), (None, Decimal("725701.96"))],
)
def test_item_factura_save_respeta_el_iva_del_documento(valor_iva, esperado):
    factura = Factura.objects.create(
        numero="AIU-1",
        prefijo="AIU",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="VENTA",
        fecha_emision="2026-01-21T10:00:00Z",
        emisor_nit="901123299",
        emisor_razon_social="SINTEL",
        receptor_nit="901761387",
        receptor_razon_social="CLIENTE",
        subtotal=Decimal("3819484"),
        impuestos=Decimal("36285.10"),
        total=Decimal("3855769.10"),
        cufe="CUFE-AIU-1-" + "X" * 20,
    )
    extra = {} if valor_iva is None else {"valor_iva": valor_iva}
    item = ItemFactura.objects.create(
        factura=factura,
        descripcion="Obra",
        cantidad=Decimal("1"),
        valor_unitario=Decimal("3819484"),
        porcentaje_iva=Decimal("19"),
        **extra,
    )
    item.refresh_from_db()
    assert item.valor_iva == esperado
    assert item.total == Decimal("3819484") + esperado


@pytest.mark.django_db
def test_item_factura_guarda_codigo_exencion_iva_crudo():
    factura = Factura.objects.create(
        numero="AIU-EXENCION-1",
        prefijo="AIU",
        consecutivo=2,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="VENTA",
        fecha_emision="2026-01-21T10:00:00Z",
        emisor_nit="901123299",
        emisor_razon_social="SINTEL",
        receptor_nit="901761387",
        receptor_razon_social="CLIENTE",
        subtotal=Decimal("100.00"),
        impuestos=Decimal("0.00"),
        total=Decimal("100.00"),
        cufe="CUFE-AIU-EXENCION-1-" + "X" * 20,
    )
    item = ItemFactura.objects.create(
        factura=factura,
        descripcion="Producto excluido",
        cantidad=Decimal("1"),
        valor_unitario=Decimal("100.00"),
        porcentaje_iva=Decimal("0.00"),
        valor_iva=Decimal("0.00"),
        codigo_exencion_iva="04",
    )
    item.refresh_from_db()
    assert item.codigo_exencion_iva == "04"
