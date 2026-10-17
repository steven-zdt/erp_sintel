"""Fase 8-12 y Fase 33 (mision Bancos v3.0): BankTransactionMatchingService
-- motor de sugerencias, solo lectura, nunca escribe.

PLAN_IDENTIFICACION_CLIENTE_CONSIGNACIONES_BANCOS_LOOP.md (LOOP 5): agrega cobertura del
cruce monto+fecha contra Cartera en _sugerir_clientes() y de calificar_cliente()."""

from datetime import date
from decimal import Decimal

from apps.bancos.models import CuentaBancaria, ExtractoBancario, TransaccionBancaria
from apps.bancos.services.matching_service import BankTransactionMatchingService
from apps.clientes.models import Cartera, Cliente
from apps.facturas.models import Factura
from apps.proveedores.models import Proveedor
from tests.base import SintelTestCase


class MatchingServiceTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.cuenta = CuentaBancaria.objects.create(
            nombre="Cuenta Matching",
            banco="Banco Test",
            tipo="AHORROS",
            numero="MAT-1",
        )
        self.extracto = ExtractoBancario.objects.create(
            cuenta=self.cuenta,
            mes=1,
            anio=2026,
            saldo_inicial=Decimal("0"),
            saldo_final=Decimal("0"),
        )

    def _tx(self, valor, descripcion, fecha=date(2026, 1, 15)):
        return TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=fecha,
            descripcion=descripcion,
            valor=valor,
            saldo=valor,
        )

    def test_suggest_sale_invoice_for_credit(self):
        cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900111222",
            razon_social="ACME COLOMBIA SAS",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        factura = Factura.objects.create(
            numero="FV-1001",
            consecutivo=1,
            naturaleza=Factura.Naturaleza.VENTA,
            fecha_emision="2026-01-14T00:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=cliente.numero_documento,
            receptor_razon_social=cliente.razon_social,
            cliente_uuid=cliente.uuid,
            subtotal=Decimal("1400000.00"),
            total=Decimal("1400000.00"),
        )
        tx = self._tx(Decimal("1400000.00"), "PAGO INTERBANC ACME COLOMBIA SAS")

        candidatos = BankTransactionMatchingService.sugerir(tx)
        tipos = {c["tipo"] for c in candidatos}
        assert "FACTURA_VENTA" in tipos
        mejor = max(
            (c for c in candidatos if c["tipo"] == "FACTURA_VENTA"), key=lambda c: c["score"]
        )
        assert mejor["uuid"] == str(factura.uuid)
        assert mejor["score"] > 0.5
        assert any("monto" in r for r in mejor["reason"])

    def test_suggest_purchase_invoice_for_debit(self):
        proveedor = Proveedor.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900333444",
            razon_social="MOVISTAR COLOMBIA SA",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        factura = Factura.objects.create(
            numero="FC-2001",
            consecutivo=1,
            naturaleza=Factura.Naturaleza.COMPRA,
            fecha_emision="2026-01-13T00:00:00Z",
            emisor_nit=proveedor.numero_documento,
            emisor_razon_social=proveedor.razon_social,
            receptor_nit=self.empresa.nit,
            receptor_razon_social=self.empresa.razon_social,
            subtotal=Decimal("192844.00"),
            total=Decimal("192844.00"),
        )
        tx = self._tx(Decimal("-192844.00"), "PAGO SV MOVISTAR COLOMBIA SA")

        candidatos = BankTransactionMatchingService.sugerir(tx)
        tipos = {c["tipo"] for c in candidatos}
        assert "FACTURA_COMPRA" in tipos
        mejor = max(
            (c for c in candidatos if c["tipo"] == "FACTURA_COMPRA"), key=lambda c: c["score"]
        )
        assert mejor["uuid"] == str(factura.uuid)

    def test_suggest_client_for_credit(self):
        cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900555666",
            razon_social="FOCUS ELECTRONICA SAS",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        tx = self._tx(Decimal("500000.00"), "PAGO INTERBANC FOCUS ELECTRONICA SAS")

        candidatos = BankTransactionMatchingService.sugerir(tx)
        clientes = [c for c in candidatos if c["tipo"] == "CLIENTE"]
        assert any(c["uuid"] == str(cliente.uuid) for c in clientes)

    def test_suggest_supplier_for_debit(self):
        proveedor = Proveedor.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900777888",
            razon_social="BODYTECH PLAZA SAS",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        tx = self._tx(Decimal("-139800.00"), "COMPRA EN BODYTECH PLAZA SAS")

        candidatos = BankTransactionMatchingService.sugerir(tx)
        proveedores = [c for c in candidatos if c["tipo"] == "PROVEEDOR"]
        assert any(c["uuid"] == str(proveedor.uuid) for c in proveedores)

    def test_sugerencias_nunca_escriben_datos(self):
        from apps.bancos.models import MovimientoBancarioAplicacion

        tx = self._tx(Decimal("100000.00"), "TRANSFERENCIA VIRTUAL")
        BankTransactionMatchingService.sugerir(tx)
        assert not MovimientoBancarioAplicacion.objects.filter(transaccion=tx).exists()
        tx.refresh_from_db()
        assert tx.conciliado is False

    def test_sin_candidatos_no_rompe(self):
        tx = self._tx(Decimal("-9999999.99"), "MOVIMIENTO SIN NINGUNA COINCIDENCIA POSIBLE")
        candidatos = BankTransactionMatchingService.sugerir(tx)
        assert isinstance(candidatos, list)

    def test_suggest_client_via_cartera_monto_fecha_sin_texto(self):
        """Gap real cerrado por este plan: el banco no incluye NIT ni razon social en la
        descripcion, pero el monto y la fecha de vencimiento coinciden exactamente con un
        saldo pendiente en Cartera -- antes de este cambio, _sugerir_clientes() no
        encontraba nada en este caso."""
        cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900222333",
            razon_social="TRANSPORTES DEL NORTE SAS",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        Cartera.objects.create(
            cliente=cliente,
            numero_factura="FV-5001",
            fecha_emision=date(2026, 1, 1),
            fecha_vencimiento=date(2026, 1, 15),
            valor_total=Decimal("750000.00"),
        )
        tx = self._tx(Decimal("750000.00"), "TRANSFERENCIA VIRTUAL", fecha=date(2026, 1, 15))

        candidatos = BankTransactionMatchingService.sugerir(tx)
        clientes = [c for c in candidatos if c["tipo"] == "CLIENTE"]
        assert any(c["uuid"] == str(cliente.uuid) for c in clientes)
        mejor = next(c for c in clientes if c["uuid"] == str(cliente.uuid))
        assert any("saldo pendiente" in r for r in mejor["reason"])

    def test_suggest_client_fusiona_texto_y_cartera(self):
        """La señal de Cartera se SUMA a la de texto para el mismo cliente, nunca la
        reemplaza."""
        cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900444555",
            razon_social="DISTRIBUCIONES EL FARO SAS",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        Cartera.objects.create(
            cliente=cliente,
            numero_factura="FV-5002",
            fecha_emision=date(2026, 1, 1),
            fecha_vencimiento=date(2026, 1, 15),
            valor_total=Decimal("300000.00"),
        )
        tx_solo_texto = self._tx(
            Decimal("999999.00"),
            "PAGO INTERBANC DISTRIBUCIONES EL FARO SAS",
            fecha=date(2026, 6, 1),
        )
        tx_texto_y_cartera = self._tx(
            Decimal("300000.00"),
            "PAGO INTERBANC DISTRIBUCIONES EL FARO SAS",
            fecha=date(2026, 1, 15),
        )

        score_solo_texto = next(
            c["score"]
            for c in BankTransactionMatchingService.sugerir(tx_solo_texto)
            if c["tipo"] == "CLIENTE" and c["uuid"] == str(cliente.uuid)
        )
        score_combinado = next(
            c["score"]
            for c in BankTransactionMatchingService.sugerir(tx_texto_y_cartera)
            if c["tipo"] == "CLIENTE" and c["uuid"] == str(cliente.uuid)
        )
        assert score_combinado > score_solo_texto

    def test_calificar_cliente_fuerte_debil_ambiguo_sin_candidatos(self):
        assert BankTransactionMatchingService.calificar_cliente([]) == "SIN_CANDIDATOS"
        assert (
            BankTransactionMatchingService.calificar_cliente([{"score": 0.10}]) == "SIN_CANDIDATOS"
        )
        assert BankTransactionMatchingService.calificar_cliente([{"score": 0.40}]) == "DEBIL"
        assert BankTransactionMatchingService.calificar_cliente([{"score": 0.75}]) == "FUERTE"
        assert (
            BankTransactionMatchingService.calificar_cliente([{"score": 0.70}, {"score": 0.65}])
            == "AMBIGUO"
        )
        assert (
            BankTransactionMatchingService.calificar_cliente([{"score": 0.80}, {"score": 0.20}])
            == "FUERTE"
        )
