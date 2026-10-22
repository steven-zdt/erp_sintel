"""
Regresiones de la pasada de flujos de Facturas:

- Un numero ya usado con OTRO CUFE no es el mismo documento: 409, no 500 por la unique de numero.
- `cambiar-estado` con un `estado` que no es texto (lista/objeto) responde 400, no 500.
"""

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.facturas.models import Factura
from tests.base import SintelTestCase

NS = (
    'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
    'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"'
)


def _xml(numero, cufe):
    return (
        f'<?xml version="1.0"?><Invoice {NS}><cbc:ID>{numero}</cbc:ID>'
        f"<cbc:UUID>{cufe}</cbc:UUID><cbc:IssueDate>2026-01-30</cbc:IssueDate>"
        "<cac:AccountingSupplierParty><cac:Party><cac:PartyTaxScheme>"
        "<cbc:CompanyID>901123299</cbc:CompanyID><cbc:RegistrationName>SINTEL</cbc:RegistrationName>"
        "</cac:PartyTaxScheme></cac:Party></cac:AccountingSupplierParty>"
        "<cac:AccountingCustomerParty><cac:Party><cac:PartyTaxScheme>"
        "<cbc:CompanyID>900298074</cbc:CompanyID><cbc:RegistrationName>GVS</cbc:RegistrationName>"
        "</cac:PartyTaxScheme></cac:Party></cac:AccountingCustomerParty>"
        "<cac:LegalMonetaryTotal><cbc:TaxExclusiveAmount>1000.00</cbc:TaxExclusiveAmount>"
        "<cbc:TaxInclusiveAmount>1190.00</cbc:TaxInclusiveAmount>"
        "<cbc:PayableAmount>1190.00</cbc:PayableAmount></cac:LegalMonetaryTotal></Invoice>"
    ).encode()


class NumeroDuplicadoYEstadoTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.set_empresa(razon_social="SINTEL", nit="901123299", dv="1")

    def _subir(self, xml):
        url = reverse("v1:factura-upload-ubl")
        f = SimpleUploadedFile("f.xml", xml, content_type="text/xml")
        return self.api_client.post(f"{url}?async=false", {"file": f}, format="multipart")

    def test_mismo_numero_con_otro_cufe_es_409(self):
        r1 = self._subir(_xml("RG-001", "CUFEREGRESIONUNO0001"))
        self.assertIn(r1.status_code, (200, 201))
        r2 = self._subir(_xml("RG-001", "CUFEREGRESIONDOS0002"))
        self.assertEqual(r2.status_code, 409, r2.content)
        self.assertEqual(Factura.objects.filter(numero="RG-001").count(), 1)
        self.assertEqual(Factura.objects.get(numero="RG-001").cufe, "CUFEREGRESIONUNO0001")

    def test_mismo_cufe_sigue_siendo_idempotente(self):
        self._subir(_xml("RG-002", "CUFEREGRESIONTRES0003"))
        r = self._subir(_xml("RG-002", "CUFEREGRESIONTRES0003"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Factura.objects.filter(numero="RG-002").count(), 1)

    def test_cambiar_estado_con_valor_no_texto_es_400(self):
        self._subir(_xml("RG-003", "CUFEREGRESIONCUATRO0004"))
        factura = Factura.objects.get(numero="RG-003")
        url = reverse("v1:factura-cambiar-estado", kwargs={"uuid": factura.uuid})
        for valor in (["ENVIADA"], {"a": 1}, 5):
            r = self.api_client.post(url, {"estado": valor}, format="json")
            self.assertEqual(r.status_code, 400, (valor, r.content))
        factura.refresh_from_db()
        self.assertEqual(factura.estado, Factura.Estado.ACEPTADA)
