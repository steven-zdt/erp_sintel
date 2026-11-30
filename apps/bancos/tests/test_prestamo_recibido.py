"""Prestamo de un socio a la empresa: entra por el extracto, queda la deuda en CxP y su asiento contra 235510."""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    TransaccionBancaria,
)
from apps.bancos.services.crud_service import MovimientoBancarioAplicacionCRUDService as Apl
from apps.bancos.services.prestamo_recibido_service import PrestamoRecibidoService
from apps.contabilidad.integracion.extractores.pagos_proveedor import ExtractorPagosProveedor
from apps.contabilidad.integracion.extractores.prestamos_recibidos import (
    ExtractorPrestamosRecibidos,
)
from apps.contabilidad.models import AsientoContable
from apps.proveedores.models import CuentasPagar, Proveedor
from apps.proveedores.services.business_service import CuentasPagarBusinessService
from tests.base import SintelTestCase

D = Decimal


class PrestamoRecibidoTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        for cmd in ("seed_cuentas_puc_pymes", "seed_tipos_comprobante", "seed_reglas_contables"):
            call_command(cmd, verbosity=0)
        call_command("seed_periodos_contables", year=str(date.today().year), verbosity=0)
        self.hoy = date.today()
        cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="BANCOLOMBIA", tipo="AHORROS", numero="0000008888"
        )
        self.ext = ExtractoBancario.objects.create(
            cuenta=cuenta, mes=self.hoy.month, anio=self.hoy.year
        )
        self.socio = Proveedor.objects.create(
            tipo_persona="NATURAL",
            tipo_documento="CC",
            numero_documento="80812739",
            razon_social="Socio de Prueba",
            regimen_tributario="NO_RESP",
            activo=True,
        )

    def tx(self, valor, desc="PAGO INTERBANC NU BANK"):
        return TransaccionBancaria.objects.create(
            extracto=self.ext, fecha=self.hoy, descripcion=desc, valor=D(valor), saldo=0
        )

    def test_registra_la_deuda_concilia_y_contabiliza_contra_socios(self):
        tx = self.tx("1400000")
        apl = PrestamoRecibidoService.registrar(tx, self.socio)
        cxp = CuentasPagar.objects.get(uuid=apl.referencia_uuid)
        assert (cxp.tipo_deuda, cxp.valor_total, cxp.saldo, cxp.estado_pago) == (
            "PRESTAMO_SOCIO",
            D("1400000.00"),
            D("1400000.00"),
            "SIN_PAGO",
        )
        assert (cxp.fecha_emision, cxp.fecha_vencimiento) == (
            self.hoy,
            self.hoy + timedelta(days=365),
        )
        tx.refresh_from_db()
        assert tx.conciliado
        r = ExtractorPrestamosRecibidos().contabilizar_pendientes()
        assert not r["errores"], r
        asiento = AsientoContable.objects.get(
            documento_origen_app="bancos",
            documento_origen_modelo="MovimientoBancarioAplicacion",
            documento_origen_id=apl.id,
        )
        lados = {
            (m.cuenta_codigo or m.cuenta.codigo, m.debe, m.haber)
            for m in asiento.movimientos.select_related("cuenta")
        }
        assert lados == {("111005", D("1400000.00"), D("0")), ("235510", D("0"), D("1400000.00"))}
        # idempotente
        assert ExtractorPrestamosRecibidos().extraer_pendientes() == []

        # Devolverle al socio: el abono cancela la deuda con socios, no la de proveedores.
        CuentasPagarBusinessService.registrar_abono(
            str(cxp.uuid), D("400000"), "Devolucion parcial", fecha=self.hoy
        )
        dto = ExtractorPagosProveedor().extraer_pendientes()[0]
        assert {(linea.concepto, linea.lado) for linea in dto.lineas} == {
            ("DEUDA_SOCIOS", "DEBE"),
            ("BANCOS_PAGO_PROVEEDOR", "HABER"),
        }

    def test_reglas_del_movimiento(self):
        with self.assertRaises(ValidationError):
            PrestamoRecibidoService.registrar(self.tx("-50000", "TRANSFERENCIA"), self.socio)
        tx = self.tx("2000000")
        PrestamoRecibidoService.registrar(tx, self.socio)
        with self.assertRaises(ValidationError):  # ya aplicado
            PrestamoRecibidoService.registrar(tx, self.socio)
        otro = self.tx("90000")
        with self.assertRaises(ValidationError):  # sin deuda de socio detras
            Apl.crear_aplicacion(
                otro,
                {"tipo_referencia": "PRESTAMO_RECIBIDO", "monto_aplicado": D("90000")},
            )
        apl = MovimientoBancarioAplicacion.objects.get(transaccion=tx)
        with self.assertRaises(ValidationError):
            Apl.editar_aplicacion(apl, {"monto_aplicado": D("1000")})

    def test_quitar_la_aplicacion_borra_la_deuda_sin_abonos(self):
        pagado = PrestamoRecibidoService.registrar(self.tx("500000"), self.socio)
        CuentasPagarBusinessService.registrar_abono(
            str(pagado.referencia_uuid), D("1000"), "x", fecha=self.hoy
        )
        with self.assertRaises(ValidationError):  # ya se le devolvio algo al socio
            Apl.eliminar_aplicacion(pagado)
        assert CuentasPagar.objects.filter(uuid=pagado.referencia_uuid).exists()

        tx = self.tx("2000000")
        apl = PrestamoRecibidoService.registrar(tx, self.socio)
        cxp_uuid = apl.referencia_uuid
        Apl.eliminar_aplicacion(apl)
        assert not CuentasPagar.objects.filter(uuid=cxp_uuid).exists()
        tx.refresh_from_db()
        assert not tx.conciliado

    def test_api_y_lista_de_cuentas_por_pagar(self):
        tx = self.tx("1400000")
        url = f"/api/v1/bancos/transacciones/{tx.uuid}/registrar-prestamo/"
        visor = APIClient()
        visor.force_authenticate(
            get_user_model().objects.create_user(
                email="vp@t.co", username="visorp", password="x", rol="VISOR"
            )
        )
        assert (
            visor.post(url, {"proveedor_uuid": str(self.socio.uuid)}, format="json").status_code
            == 403
        )
        r = self.api_client.post(url, {"proveedor_uuid": str(self.socio.uuid)}, format="json")
        assert r.status_code == 201, r.content
        assert r.json()["tipo_referencia"] == "PRESTAMO_RECIBIDO"
        filas = self.api_client.post(
            "/api/v1/proveedores/cuentas-pagar/dt/",
            {"draw": 1, "start": 0, "length": 50},
            format="json",
        ).json()["data"]
        fila = next(f for f in filas if f["tipo_deuda"] == "PRESTAMO_SOCIO")
        assert fila["proveedor_nombre"] == "Socio de Prueba"
        assert fila["fecha_emision"][:10] == self.hoy.isoformat()
        assert fila["puede_eliminar"] is False

    def test_solo_un_admin_quita_un_prestamo_contabilizado(self):
        """H13-7: quitarlo borra su asiento; sin contabilizar tambien lo quita un OPERADOR."""
        operador = APIClient()
        operador.force_authenticate(
            get_user_model().objects.create_user(
                email="op@t.co", username="operadorp", password="x", rol="OPERADOR"
            )
        )
        sin_asiento = PrestamoRecibidoService.registrar(self.tx("300000"), self.socio)
        r = operador.delete(f"/api/v1/bancos/aplicaciones/{sin_asiento.uuid}/")
        assert r.status_code == 204, r.content

        apl = PrestamoRecibidoService.registrar(self.tx("700000"), self.socio)
        assert not ExtractorPrestamosRecibidos().contabilizar_pendientes()["errores"]
        url = f"/api/v1/bancos/aplicaciones/{apl.uuid}/"
        r = operador.delete(url)
        assert r.status_code == 403, r.content
        assert r.json()["error"] == "prestamo_contabilizado_requiere_admin"
        assert CuentasPagar.objects.filter(uuid=apl.referencia_uuid).exists()
        assert MovimientoBancarioAplicacion.objects.filter(pk=apl.pk).exists()
        assert self.api_client.delete(url).status_code == 204

    def test_un_prestamo_sin_su_deuda_queda_para_revision(self):
        apl = PrestamoRecibidoService.registrar(self.tx("700000"), self.socio)
        assert ExtractorPrestamosRecibidos().revision_manual() == []
        CuentasPagar.objects.filter(uuid=apl.referencia_uuid).delete()

        (caso,) = ExtractorPrestamosRecibidos().revision_manual()

        assert (caso.fecha, caso.documento) == (self.hoy, "Prestamo recibido 700,000.00")
        assert ExtractorPrestamosRecibidos().extraer_pendientes() == []
