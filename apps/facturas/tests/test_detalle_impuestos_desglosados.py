"""
Regresion: FacturaImpuestoSerializer declaraba `uuid`, campo que FacturaImpuesto
no tiene, asi que el detalle de cualquier factura con impuestos desglosados
respondia 500 (heredado del CRM; lo detecto `spectacular --validate`).
"""

from decimal import Decimal

from django.urls import reverse
from django.utils import timezone as _tz

from apps.facturas.models import Factura, FacturaImpuesto
from tests.base import SintelTestCase


def _ahora():
    return _tz.now()


class DetalleImpuestosDesglosadosTests(SintelTestCase):
    def test_detalle_con_impuestos_desglosados_responde_200(self):
        factura = Factura.objects.create(
            fecha_emision=_ahora(),
            numero="IMP-001",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit="900000000",
            receptor_razon_social="Cliente Test",
            naturaleza=Factura.Naturaleza.VENTA,
            subtotal=Decimal("100000.00"),
            impuestos=Decimal("19000.00"),
            total=Decimal("119000.00"),
        )
        FacturaImpuesto.objects.create(
            factura=factura,
            tipo_impuesto=FacturaImpuesto.TipoImpuesto.IVA,
            porcentaje=Decimal("19.00"),
            base_imponible=Decimal("100000.00"),
            valor_impuesto=Decimal("19000.00"),
        )

        resp = self.api_client.get(reverse("v1:factura-detail", args=[factura.uuid]))

        self.assertEqual(resp.status_code, 200, resp.content)
        impuestos = resp.json()["impuestos_desglosados"]
        self.assertEqual(len(impuestos), 1)
        self.assertEqual(impuestos[0]["tipo_impuesto"], "IVA")
        self.assertNotIn("uuid", impuestos[0])
