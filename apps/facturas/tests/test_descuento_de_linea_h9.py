"""H9 (causa raiz): una linea con descuento (AllowanceCharge: Price 200, descuento 100, LineExtension 100) no debe
dar un subtotal de linea de 200 ni totales x2. El valor neto de la linea es su LineExtensionAmount."""

from decimal import Decimal

from django.test import SimpleTestCase

from apps.facturas.tests.test_parsers_ubl_equivalencia import factura
from services.document_parser.xml_parser.parser import parse_to_dto


class DescuentoDeLineaTests(SimpleTestCase):
    def _con_descuento(self) -> bytes:
        xml = factura().decode()
        xml = xml.replace(
            '<cac:Price><cbc:PriceAmount currencyID="COP">100.00</cbc:PriceAmount></cac:Price>',
            '<cac:AllowanceCharge><cbc:ChargeIndicator>false</cbc:ChargeIndicator>'
            '<cbc:Amount currencyID="COP">100.00</cbc:Amount>'
            '<cbc:BaseAmount currencyID="COP">200.00</cbc:BaseAmount></cac:AllowanceCharge>'
            '<cac:Price><cbc:PriceAmount currencyID="COP">200.00</cbc:PriceAmount></cac:Price>',
        )
        return xml.encode()

    def test_totales_de_cabecera_son_los_del_xml(self):
        t = parse_to_dto(self._con_descuento(), "f.xml")["totales"]
        self.assertEqual(Decimal(str(t["subtotal"])), Decimal("100.00"))
        self.assertEqual(Decimal(str(t["total"])), Decimal("119.00"))

    def test_el_subtotal_de_la_linea_es_el_neto_no_el_precio_lleno(self):
        items = parse_to_dto(self._con_descuento(), "f.xml")["items"]
        self.assertEqual(Decimal(str(items[0]["subtotal"])), Decimal("100.00"))
