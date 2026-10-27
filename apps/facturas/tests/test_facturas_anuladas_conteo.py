"""Las facturas ANULADAS (p. ej. por una nota credito total) no cuentan en el resumen ni en el listado."""

from decimal import Decimal

from django.utils import timezone

from apps.facturas.models import Factura, NotaCredito
from tests.base import APITestCase

D = Decimal


class FacturasAnuladasConteoTests(APITestCase):
    def setUp(self):
        super().setUp()
        self.n = 0
        self.ahora = timezone.now()

    def _factura(self, naturaleza="COMPRA", estado="ACEPTADA", total="1190.00"):
        self.n += 1
        return Factura.objects.create(
            numero=f"CNT{self.n}",
            prefijo="CNT",
            consecutivo=self.n,
            tipo="FE",
            estado=estado,
            naturaleza=naturaleza,
            fecha_emision=self.ahora,
            emisor_nit="900777001",
            emisor_razon_social="Emisor",
            receptor_nit="800777001",
            receptor_razon_social="Receptor",
            subtotal=D(total) / D("1.19"),
            impuestos=D(total) - D(total) / D("1.19"),
            total=D(total),
        )

    def _nota(self, factura, total):
        return NotaCredito.objects.create(
            factura=factura,
            numero=f"NC-{factura.numero}",
            fecha_emision=self.ahora,
            subtotal=D(total) / D("1.19"),
            impuestos=D(total) - D(total) / D("1.19"),
            total=D(total),
        )

    def _resumen(self):
        resp = self.api_client.get("/api/v1/facturas/summary/")
        self.assertEqual(resp.status_code, 200)
        return resp.json()

    def _dt(self, naturaleza, columnas=None):
        cuerpo = {"draw": 1, "start": 0, "length": 50, "columns": columnas or []}
        resp = self.api_client.post(
            f"/api/v1/facturas/dt/?naturaleza={naturaleza}", cuerpo, format="json"
        )
        self.assertEqual(resp.status_code, 200)
        return resp.json()

    def test_resumen_no_cuenta_la_factura_anulada_ni_resta_su_nota(self):
        self._factura()  # vigente, 1.190
        anulada = self._factura(estado="ANULADA")
        self._nota(anulada, "1190.00")
        parcial = self._factura(total="2380.00")
        self._nota(parcial, "1190.00")

        compras = self._resumen()["compras"]
        self.assertEqual(compras["cantidad"], 2)
        self.assertEqual(compras["anuladas"], 1)
        # 1.190 + (2.380 - 1.190): la anulada y su nota no suman ni restan
        self.assertEqual(D(compras["total_neto"]), D("2380.00"))

    def test_resumen_separa_ventas_y_compras(self):
        self._factura("VENTA")
        self._factura("VENTA", estado="ANULADA")
        resumen = self._resumen()
        self.assertEqual((resumen["ventas"]["cantidad"], resumen["ventas"]["anuladas"]), (1, 1))
        self.assertEqual((resumen["compras"]["cantidad"], resumen["compras"]["anuladas"]), (0, 0))

    def test_listado_excluye_las_anuladas_y_las_muestra_al_filtrar_por_estado(self):
        self._factura()
        self._factura(estado="ANULADA")
        self.assertEqual(self._dt("compra")["recordsTotal"], 1)

        columnas = [{}, {}, {}, {}, {"search": {"value": "ANULADA"}}]
        filtrado = self._dt("compra", columnas)
        self.assertEqual([f["estado"] for f in filtrado["data"]], ["ANULADA"])
