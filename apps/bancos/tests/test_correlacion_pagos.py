"""Correlacion de soportes del correo con movimientos del extracto: motor en simulacion (no escribe)."""

import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.correlacion_pagos_service import (
    CONTRADICTORIA,
    DEBIL,
    FUERTE,
)
from apps.bancos.services.correlacion_pagos_service import (
    CorrelacionPagosService as Servicio,
)
from tests.base import SintelTestCase

URL_REPORTE = "/api/v1/bancos/correlacion-pagos/reporte/"
URL_EJECUTAR = "/api/v1/bancos/correlacion-pagos/ejecutar/"


class CorrelacionPagosTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="DAVIVIENDA", tipo="AHORROS", numero="0000003469"
        )
        self.otra_cuenta = CuentaBancaria.objects.create(
            nombre="Secundaria", banco="BANCOLOMBIA", tipo="AHORROS", numero="0000009999"
        )
        self.extracto = ExtractoBancario.objects.create(
            cuenta=self.cuenta, mes=5, anio=2026, saldo_inicial=0, saldo_final=0
        )
        self._n = 0

    def _tx(self, valor, dia=10, descripcion="ABONO TRANSFERENCIA", dcto=""):
        return TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=date(2026, 5, dia),
            descripcion=descripcion,
            dcto=dcto,
            valor=Decimal(valor),
            saldo=Decimal("0"),
        )

    def _soporte(self, clave, **kw):
        self._n += 1
        datos = {
            "sha256": hashlib.sha256(clave.encode()).hexdigest(),
            "clase": "COMPROBANTE_PAGO",
            "remitente": "notificaciones@banco.test",
            "asunto": f"Comprobante {clave}",
            "recibido_en": datetime(2026, 5, 11, tzinfo=UTC),
            "nombre_adjunto": "c.pdf",
            "sentido": "ENTRADA",
            "message_uid": 1000 + self._n,
        }
        datos.update(kw)
        return SoportePagoCorreo.objects.create(**datos)

    def test_referencia_exacta_y_valor_exacto_es_fuerte(self):
        tx = self._tx("1500000.00", descripcion="PAGO REF 8841234 ACME")
        self._soporte("a", monto=Decimal("1500000.00"), referencia="8841234")
        r = Servicio.simular()
        self.assertEqual(r["modo"], "dry_run")
        self.assertEqual(r["propuestas"][0]["banda"], FUERTE)
        self.assertEqual(r["propuestas"][0]["candidatos"][0]["movimiento"]["uuid"], str(tx.uuid))

    def test_valor_y_fecha_sin_identificar_pagador_es_debil(self):
        self._tx("700000.00", dia=10)
        self._soporte("b", monto=Decimal("700000.00"), fecha_pago=date(2026, 5, 9))
        self.assertEqual(Servicio.simular()["propuestas"][0]["banda"], DEBIL)

    def test_valor_fecha_y_cuenta_con_pagador_es_fuerte(self):
        self._tx("700000.00", dia=10, descripcion="TRANSF DE 900123456 ACME")
        self._soporte(
            "c",
            monto=Decimal("700000.00"),
            fecha_pago=date(2026, 5, 9),
            cuenta_bancaria=self.cuenta,
            documento_tercero="900123456",
        )
        self.assertEqual(Servicio.simular()["propuestas"][0]["banda"], FUERTE)

    def test_cuenta_destino_distinta_es_contradictoria(self):
        self._tx("700000.00", dia=10)
        self._soporte(
            "d",
            monto=Decimal("700000.00"),
            fecha_pago=date(2026, 5, 10),
            cuenta_bancaria=self.otra_cuenta,
        )
        p = Servicio.simular()["propuestas"][0]
        self.assertEqual(p["banda"], CONTRADICTORIA)
        self.assertTrue(p["candidatos"][0]["contradicciones"])

    def test_referencia_con_valor_distinto_muestra_diferencia_exacta(self):
        self._tx("1500000.00", descripcion="PAGO REF 8841234")
        self._soporte("e", monto=Decimal("1499000.00"), referencia="8841234")
        c = Servicio.simular()["propuestas"][0]["candidatos"][0]
        self.assertEqual(c["banda"], CONTRADICTORIA)
        self.assertEqual(c["diferencias"]["diferencia_valor"], "1000.00")

    def test_sin_fecha_del_soporte_la_fecha_no_cuenta_como_evidencia(self):
        self._tx("400000.00", descripcion="REF 7777777")
        self._soporte("f", monto=Decimal("400000.00"), referencia="7777777")
        c = Servicio.simular()["propuestas"][0]["candidatos"][0]
        self.assertIsNone(c["diferencias"]["dias_entre_fechas"])
        self.assertNotIn("FECHA", [s["codigo"] for s in c["senales"]])

    def test_salientes_e_ignorados_no_se_evaluan(self):
        self._tx("100000.00")
        self._soporte("g", monto=Decimal("100000.00"), sentido="SALIDA")
        self._soporte("h", monto=Decimal("100000.00"), estado="IGNORADO")
        self.assertEqual(Servicio.simular()["resumen"]["soportes_evaluados"], 0)

    def test_ambiguedad_con_dos_movimientos_iguales(self):
        self._tx("300000.00", dia=10, descripcion="TRANSF 900123456")
        self._tx("300000.00", dia=11, descripcion="TRANSF 900123456")
        self._soporte(
            "i",
            monto=Decimal("300000.00"),
            fecha_pago=date(2026, 5, 10),
            documento_tercero="900123456",
            cuenta_bancaria=self.cuenta,
        )
        self.assertTrue(Servicio.simular()["propuestas"][0]["ambigua"])

    def test_soportes_duplicados_se_senalan(self):
        self._soporte("j1", monto=Decimal("50000.00"), referencia="ABC12345")
        self._soporte("j2", monto=Decimal("50000.00"), referencia="ABC12345")
        tipos = [i["tipo"] for i in Servicio.simular()["inconsistencias"]]
        self.assertIn("SOPORTE_DUPLICADO", tipos)

    def test_huerfanos_en_ambos_sentidos(self):
        self._tx("999000.00")
        self._soporte("k", monto=Decimal("123000.00"), referencia="ZZZ99999")
        r = Servicio.simular()
        self.assertEqual(r["resumen"]["soportes_sin_movimiento"], 1)
        self.assertEqual(r["resumen"]["movimientos_sin_soporte"], 1)

    def test_movimiento_ya_aplicado_no_esta_disponible(self):
        tx = self._tx("200000.00", descripcion="REF 5555555")
        MovimientoBancarioAplicacion.objects.create(
            transaccion=tx,
            tipo_referencia="FACTURA_VENTA",
            referencia_uuid=tx.uuid,
            monto_aplicado=Decimal("200000.00"),
            fecha_aplicacion=tx.fecha,
        )
        self._soporte("l", monto=Decimal("200000.00"), referencia="5555555")
        c = Servicio.simular()["propuestas"][0]["candidatos"][0]
        self.assertEqual(c["banda"], CONTRADICTORIA)
        self.assertEqual(c["disponible_movimiento"], "0.00")

    def test_soporte_ya_vinculado_a_su_movimiento_aplicado_no_es_contradictorio(self):
        tx = self._tx("200000.00", descripcion="REF 5555555")
        MovimientoBancarioAplicacion.objects.create(
            transaccion=tx,
            tipo_referencia="FACTURA_VENTA",
            referencia_uuid=tx.uuid,
            monto_aplicado=Decimal("200000.00"),
            fecha_aplicacion=tx.fecha,
        )
        self._soporte("v", monto=Decimal("200000.00"), transaccion=tx, estado="VINCULADO")
        self.assertEqual(Servicio.simular()["propuestas"][0]["banda"], FUERTE)

    def test_simular_no_escribe_y_es_repetible(self):
        self._tx("1500000.00", descripcion="PAGO REF 8841234")
        s = self._soporte("m", monto=Decimal("1500000.00"), referencia="8841234")

        def foto():
            return (
                SoportePagoCorreo.objects.count(),
                MovimientoBancarioAplicacion.objects.count(),
                TransaccionBancaria.objects.filter(conciliado=True).count(),
            )

        antes = foto()
        a, b = Servicio.simular(), Servicio.simular()
        self.assertEqual(antes, foto())
        self.assertEqual(a, b)
        s.refresh_from_db()
        self.assertEqual(s.estado, "PENDIENTE")
        self.assertIsNone(s.transaccion_id)


@pytest.mark.django_db
def test_api_reporte_y_permisos(api_admin, api_operador, api_visor):
    cuenta = CuentaBancaria.objects.create(
        nombre="Principal", banco="DAVIVIENDA", tipo="AHORROS", numero="0000003469"
    )
    extracto = ExtractoBancario.objects.create(
        cuenta=cuenta, mes=5, anio=2026, saldo_inicial=0, saldo_final=0
    )
    TransaccionBancaria.objects.create(
        extracto=extracto,
        fecha=date(2026, 5, 10),
        descripcion="PAGO REF 8841234",
        valor=Decimal("1500000.00"),
        saldo=Decimal("0"),
    )
    SoportePagoCorreo.objects.create(
        sha256=hashlib.sha256(b"api").hexdigest(),
        clase="COMPROBANTE_PAGO",
        remitente="n@banco.test",
        asunto="Comprobante api",
        recibido_en=datetime(2026, 5, 11, tzinfo=UTC),
        nombre_adjunto="c.pdf",
        sentido="ENTRADA",
        message_uid=1,
        monto=Decimal("1500000.00"),
        referencia="8841234",
    )
    assert api_visor.get(URL_REPORTE).status_code == 200
    r = api_admin.get(URL_REPORTE, {"desde": "2026-05-01", "enfoque": "soportes"})
    assert r.status_code == 200
    assert r.json()["resumen"]["por_banda"]["FUERTE"] == 1
    assert api_visor.post(URL_EJECUTAR, {}, format="json").status_code == 403
    ok = api_operador.post(URL_EJECUTAR, {}, format="json")
    assert ok.status_code == 200 and ok.json()["modo"] == "dry_run"
    assert api_admin.post(URL_EJECUTAR, {"modo": "confirmar"}, format="json").status_code == 422
    ext = api_visor.get(URL_REPORTE)
    assert ext.status_code == 200 and ext.json()["enfoque"] == "extracto"
    assert api_visor.get(URL_REPORTE, {"enfoque": "otro"}).status_code == 422
