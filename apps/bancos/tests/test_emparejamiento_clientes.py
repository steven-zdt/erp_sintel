"""Emparejamiento de abonos del extracto con pagos de clientes (cliente, factura, soporte del correo)."""

from datetime import date
from decimal import Decimal

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.emparejamiento_service import (
    EXACTA,
    PROBABLE,
    REVISAR,
    SIN_CLIENTE,
)
from apps.bancos.services.emparejamiento_service import (
    EmparejamientoClientesService as Servicio,
)
from apps.clientes.models import Cartera, Cliente
from apps.facturas.models import Factura
from tests.base import SintelTestCase

URL = "/api/v1/bancos/transacciones/emparejar/"


class EmparejamientoClientesTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="DAVIVIENDA", tipo="AHORROS", numero="0000003469"
        )
        self.extracto = ExtractoBancario.objects.create(
            cuenta=cuenta, mes=5, anio=2026, saldo_inicial=0, saldo_final=0
        )
        self.atlas = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="890312749",
            razon_social="SEGURIDAD ATLAS LTDA",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        self.otro = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="800555111",
            razon_social="Focus Electronic SAS",
            regimen_tributario="ORDINARIO",
            activo=True,
        )

    def _cartera(self, cliente, numero, total, dia=1):
        n = Cartera.objects.count() + 1
        factura = Factura.objects.create(
            numero=numero,
            consecutivo=n,
            naturaleza=Factura.Naturaleza.VENTA,
            fecha_emision=f"2026-05-{dia:02d}T00:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=cliente.numero_documento,
            receptor_razon_social=cliente.razon_social,
            cliente_uuid=cliente.uuid,
            subtotal=Decimal(total),
            total=Decimal(total),
        )
        return Cartera.objects.create(
            cliente=cliente,
            numero_factura=numero,
            factura_uuid=factura.uuid,
            fecha_emision=date(2026, 5, dia),
            fecha_vencimiento=date(2026, 6, dia),
            valor_total=Decimal(total),
        )

    def _tx(self, valor, descripcion="ABONO", dia=27):
        return TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=date(2026, 5, dia),
            descripcion=descripcion,
            valor=Decimal(valor),
            saldo=Decimal(valor),
        )

    def _soporte(self, monto, pagador="SEGURIDAD ATLAS LTDA", nit="890312749", facturas="FST366"):
        return SoportePagoCorreo.objects.create(
            sha256=f"s{SoportePagoCorreo.objects.count()}",
            clase="COMPROBANTE_PAGO",
            sentido="ENTRADA",
            monto=Decimal(monto),
            fecha_pago=date(2026, 5, 27),
            pagador=pagador,
            documento_tercero=nit,
            facturas_referidas=facturas,
        )

    def _proponer(self):
        return Servicio.proponer(Servicio.movimientos_pendientes())

    def test_soporte_del_correo_identifica_cliente_y_factura(self):
        self._cartera(self.atlas, "FST366", "1890128")
        self._cartera(self.atlas, "FST367", "500000", dia=3)
        self._tx("1890128")
        self._soporte("1890128")
        (p,) = self._proponer()
        assert p["confianza"] == EXACTA
        assert p["cliente"]["documento"] == "890312749"
        assert [a["numero"] for a in p["asignaciones"]] == ["FST366"]
        assert p["soporte_uuid"]

    def test_nombre_en_la_descripcion_y_saldo_exacto(self):
        self._cartera(self.otro, "FST400", "750000")
        self._tx("750000", "TRANSF DE FOCUS ELECTRONIC SAS")
        (p,) = self._proponer()
        assert p["confianza"] == EXACTA and p["cliente"]["nombre"] == "Focus Electronic SAS"

    def test_combinacion_de_facturas_que_suma_el_abono(self):
        self._cartera(self.atlas, "FST1", "300000")
        self._cartera(self.atlas, "FST2", "200000", dia=2)
        self._cartera(self.atlas, "FST3", "999999", dia=3)
        self._tx("500000", "PAGO SEGURIDAD ATLAS LTDA")
        (p,) = self._proponer()
        assert p["confianza"] == EXACTA
        assert {a["numero"] for a in p["asignaciones"]} == {"FST1", "FST2"}

    def test_abono_menor_por_retencion_es_probable(self):
        self._cartera(self.atlas, "FST9", "1000000")
        self._tx("960000", "PAGO SEGURIDAD ATLAS LTDA")
        (p,) = self._proponer()
        assert p["confianza"] == PROBABLE
        assert p["asignaciones"][0]["monto"] == "960000.00"

    def test_cliente_sin_factura_clara_queda_para_revision(self):
        self._cartera(self.atlas, "FST9", "1000000")
        self._tx("123456", "PAGO SEGURIDAD ATLAS LTDA")
        (p,) = self._proponer()
        assert p["confianza"] == REVISAR and p["asignaciones"] == []

    def test_sin_senales_no_inventa_cliente(self):
        self._cartera(self.atlas, "FST9", "1000000")
        self._tx("55555", "CONSIGNACION EFECTIVO")
        (p,) = self._proponer()
        assert p["confianza"] == SIN_CLIENTE and p["cliente"] is None

    def test_simular_no_escribe_y_aplicar_solo_lo_exacto(self):
        c1 = self._cartera(self.atlas, "FST366", "1890128")
        self._cartera(self.atlas, "FST400", "1000000", dia=2)
        self._tx("1890128")
        self._tx("960000", "PAGO SEGURIDAD ATLAS LTDA", dia=28)
        self._soporte("1890128")

        r = self.client.post(URL, {"modo": "simular"}, format="json")
        assert r.status_code == 200, r.content
        assert r.json()["resumen"] == {"EXACTA": 1, "PROBABLE": 1}
        assert MovimientoBancarioAplicacion.objects.count() == 0

        r = self.client.post(URL, {"modo": "aplicar"}, format="json")
        assert r.status_code == 200, r.content
        resultado = r.json()["resultado"]
        assert len(resultado["aplicadas"]) == 1 and resultado["errores"] == []
        c1.refresh_from_db()
        assert c1.estado_pago == "PAGADA"
        assert MovimientoBancarioAplicacion.objects.count() == 1
        assert SoportePagoCorreo.objects.get().estado == "VINCULADO"
        # lo ya aplicado no vuelve a aparecer como pendiente
        assert len(self._proponer()) == 1

    def test_visor_no_puede_emparejar(self):
        from rest_framework.test import APIClient

        from apps.usuarios.models import User

        visor = User.objects.create_user(
            username="visor_emp", email="visor_emp@test.co", password="x", rol="VISOR"
        )
        cliente = APIClient()
        cliente.force_authenticate(user=visor)
        assert cliente.post(URL, {"modo": "aplicar"}, format="json").status_code == 403

    def test_nombre_truncado_por_el_banco(self):
        self._cartera(self.otro, "FST500", "750000")
        self._tx("750000", "PAGO INTERBANC FOCUS ELECTRONI")
        (p,) = self._proponer()
        assert p["confianza"] == EXACTA and p["cliente"]["documento"] == "800555111"

    def test_nombre_cortado_a_20_letras_por_el_banco(self):
        largo = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="811222333",
            razon_social="Focus electronic security sistem S.A.S",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        self._cartera(largo, "FST600", "1200000")
        self._tx("1200000", "PAGO INTERBANC FOCUS ELECTRONI")
        (p,) = self._proponer()
        assert p["confianza"] == EXACTA and p["cliente"]["documento"] == "811222333"
