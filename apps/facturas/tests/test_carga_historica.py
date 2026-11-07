"""Carga historica por lotes (PLAN_CARGA_HISTORICA_2025.md): ensayo, carga, idempotencia y reversion."""

from apps.clientes.models import Cartera
from apps.contabilidad.models import AsientoContable
from apps.facturas.models import Factura, FacturaImportBatch
from apps.facturas.services import carga_historica as ch
from tests.base import SintelTestCase

NS = (
    'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
    'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"'
)


def _xml(numero, cufe, fecha):
    return (
        f'<?xml version="1.0"?><Invoice {NS}><cbc:ID>{numero}</cbc:ID>'
        f"<cbc:UUID>{cufe}</cbc:UUID><cbc:IssueDate>{fecha}</cbc:IssueDate>"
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


class CargaHistoricaTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.empresa = self.set_empresa(razon_social="SINTEL", nit="901123299", dv="1")

    def _nuevos(self, *docs):
        vistos, items = {}, []
        for numero, cufe, fecha in docs:
            contenido = _xml(numero, cufe, fecha)
            fila = ch.clasificar(contenido, f"{numero}.xml", 2025, "901123299", vistos)
            items.append((f"{numero}.xml", contenido, fila))
        return items

    def test_ensayo_no_escribe_y_carga_deja_no_pagada_sin_efectos_contables(self):
        items = self._nuevos(("HIS-001", "CUFEHISTORICO000000001", "2025-03-10"))
        self.assertEqual(items[0][2]["resultado"], "NUEVO")

        r = ch.cargar_lote(items, anio=2025, mes=3, ejecutar=False)
        self.assertEqual(r["creados"], 0)
        self.assertFalse(Factura.objects.filter(numero="HIS-001").exists())

        r = ch.cargar_lote(items, anio=2025, mes=3, ejecutar=True)
        self.assertEqual((r["creados"], r["fallidos"]), (1, 0), r)
        f = Factura.objects.get(numero="HIS-001")
        self.assertEqual(f.estado_pago, "NO_PAGADA")
        self.assertEqual(f.fecha_emision.date().isoformat(), "2025-03-10")
        self.assertEqual(Cartera.objects.count(), 0)
        self.assertEqual(AsientoContable.objects.count(), 0)
        batch = FacturaImportBatch.objects.get(uuid=r["batch"])
        self.assertEqual(batch.status, "COMPLETED")
        self.assertEqual(batch.metadata["ejercicio"], 2025)

        # Una segunda pasada ya no lo ve como NUEVO (idempotente por CUFE).
        otra = self._nuevos(("HIS-001", "CUFEHISTORICO000000001", "2025-03-10"))
        self.assertEqual(otra[0][2]["resultado"], "YA_EXISTE")

    def test_revertir_lote_borra_lo_creado_y_lo_marca(self):
        items = self._nuevos(("HIS-002", "CUFEHISTORICO000000002", "2025-04-02"))
        r = ch.cargar_lote(items, anio=2025, mes=4, ejecutar=True)
        self.assertEqual(r["creados"], 1)

        previo = ch.revertir_lote(r["batch"], ejecutar=False)
        self.assertEqual(previo["por_revertir"], 1)
        self.assertTrue(Factura.objects.filter(numero="HIS-002").exists())

        hecho = ch.revertir_lote(r["batch"], ejecutar=True)
        self.assertEqual(hecho["revertidas"], 1)
        self.assertFalse(Factura.objects.filter(numero="HIS-002").exists())
        self.assertEqual(FacturaImportBatch.objects.get(uuid=r["batch"]).status, "CANCELED")
        self.assertIn("ya estaba revertido", ch.revertir_lote(r["batch"], ejecutar=True)["error"])

        # Tras revertir se puede volver a cargar el mismo mes.
        r2 = ch.cargar_lote(
            self._nuevos(("HIS-002", "CUFEHISTORICO000000002", "2025-04-02")),
            anio=2025,
            mes=4,
            ejecutar=True,
        )
        self.assertEqual(r2["creados"], 1)
