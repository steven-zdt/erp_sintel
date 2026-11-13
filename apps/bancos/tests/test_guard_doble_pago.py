"""Guard contra el doble pago: Bancos es la autoridad del pago (decision del usuario 2026-11-11)."""

import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal

from rest_framework.exceptions import ValidationError

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.crud_service import MovimientoBancarioAplicacionCRUDService
from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.clientes.services.cartera_mail_service import CarteraMailService
from apps.facturas.models import Factura
from apps.perfil.services.crud_service import PerfilCRUDService
from tests.base import SintelTestCase


class GuardDoblePagoTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="DAVIVIENDA", tipo="AHORROS", numero="0000003469"
        )
        extracto = ExtractoBancario.objects.create(
            cuenta=cuenta, mes=5, anio=2026, saldo_inicial=0, saldo_final=0
        )
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900860947",
            razon_social="Focus electronic security sistem S.A.S",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        self.factura = Factura.objects.create(
            numero="FST381",
            consecutivo=381,
            naturaleza=Factura.Naturaleza.VENTA,
            fecha_emision="2026-05-01T00:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=self.cliente.numero_documento,
            receptor_razon_social=self.cliente.razon_social,
            cliente_uuid=self.cliente.uuid,
            subtotal=Decimal("1000000.00"),
            total=Decimal("1000000.00"),
        )
        self.cartera = Cartera.objects.create(
            cliente=self.cliente,
            numero_factura="FST381",
            factura_uuid=self.factura.uuid,
            fecha_emision=date(2026, 5, 1),
            fecha_vencimiento=date(2026, 6, 1),
            valor_total=Decimal("1000000.00"),
        )
        self.tx = TransaccionBancaria.objects.create(
            extracto=extracto,
            fecha=date(2026, 5, 20),
            descripcion="PAGO INTERBANC FOCUS ELECTRONI",
            valor=Decimal("400000.00"),
            saldo=Decimal("0"),
        )
        self.soporte = SoportePagoCorreo.objects.create(
            sha256=hashlib.sha256(b"guard").hexdigest(),
            clase="COMPROBANTE_PAGO",
            remitente="tesoreria@focuselectronic.com.co",
            asunto="SOPORTE PAGO",
            recibido_en=datetime(2026, 5, 20, tzinfo=UTC),
            sentido="ENTRADA",
            message_uid=1,
            monto=Decimal("400000.00"),
            fecha_pago=date(2026, 5, 20),
        )
        self.perfil = PerfilCRUDService.perfil_de(self.user)

    def _confirmar_en_cartera(self):
        return CarteraMailService.confirmar(
            soporte_uuid=self.soporte.uuid,
            aplicaciones=[{"cartera_uuid": self.cartera.uuid, "valor": Decimal("400000")}],
            medio="TRANSFERENCIA",
            perfil=self.perfil,
        )

    def _aplicar_en_bancos(self):
        return MovimientoBancarioAplicacionCRUDService.crear_aplicacion(
            self.tx,
            {
                "monto_aplicado": Decimal("400000.00"),
                "tipo_referencia": "FACTURA_VENTA",
                "referencia_uuid": self.factura.uuid,
                "tercero_tipo": "CLIENTE",
                "tercero_uuid": self.cliente.uuid,
            },
        )

    def test_cartera_no_confirma_desde_el_correo_si_ya_hay_movimiento_en_el_extracto(self):
        self.soporte.transaccion = self.tx
        self.soporte.save(update_fields=["transaccion"])
        with self.assertRaises(ValidationError) as err:
            self._confirmar_en_cartera()
        self.assertIn("registrelo desde Bancos", str(err.exception.detail))
        self.assertIn("$400.000", str(err.exception.detail))
        self.assertFalse(PagoCliente.objects.filter(soporte_correo_uuid=self.soporte.uuid).exists())

    def test_cartera_ya_no_ofrece_ese_soporte_como_candidato(self):
        self.soporte.transaccion = self.tx
        self.soporte.save(update_fields=["transaccion"])
        uuids = [c["uuid"] for c in CarteraMailService.candidatos(self.cartera.uuid)]
        self.assertNotIn(self.soporte.uuid, uuids)

    def test_bancos_no_aplica_un_cobro_ya_registrado_en_cartera_por_correo(self):
        self._confirmar_en_cartera()  # sin movimiento aun: Cartera lo registra desde el correo
        self.soporte.transaccion = self.tx  # luego llega el extracto y se vincula
        self.soporte.save(update_fields=["transaccion"])
        with self.assertRaises(ValidationError) as err:
            self._aplicar_en_bancos()
        self.assertIn("doble_pago", str(err.exception.detail))
        self.assertFalse(MovimientoBancarioAplicacion.objects.filter(transaccion=self.tx).exists())

    def test_reversado_en_cartera_bancos_ya_puede_aplicarlo(self):
        self._confirmar_en_cartera()
        PagoCliente.objects.filter(soporte_correo_uuid=self.soporte.uuid).update(estado="REVERSADO")
        self.soporte.transaccion = self.tx
        self.soporte.save(update_fields=["transaccion"])
        self._aplicar_en_bancos()
        self.assertEqual(
            MovimientoBancarioAplicacion.objects.filter(transaccion=self.tx).count(), 1
        )
