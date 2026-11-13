"""Fase 4: revision humana de las propuestas (confirmar, rechazar, revertir) con actor, motivo y eventos."""

import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from rest_framework.exceptions import ValidationError

from apps.bancos.models import (
    CorrelacionEvento,
    CorrelacionPropuesta,
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.correlacion_propuestas_service import CorrelacionPropuestasService
from apps.bancos.services.correlacion_revision_service import (
    CorrelacionRevisionService as Revision,
)
from apps.bancos.services.correlacion_revision_service import EstadoNoPermitido
from apps.clientes.models import Cartera, PagoCliente
from apps.perfil.services.crud_service import PerfilCRUDService
from tests.base import SintelTestCase

URL = "/api/v1/bancos/correlacion-pagos/propuestas/"


def _soporte(cuenta, monto, clave=b"s1", tx=None):
    return SoportePagoCorreo.objects.create(
        sha256=hashlib.sha256(clave).hexdigest(),
        clase="COMPROBANTE_PAGO",
        remitente="tesoreria@atlas.test",
        asunto="Pago",
        recibido_en=datetime(2026, 5, 20, tzinfo=UTC),
        sentido="ENTRADA",
        monto=Decimal(monto) if monto is not None else None,
        fecha_pago=date(2026, 5, 20),
        cuenta_bancaria=cuenta,
        transaccion=tx,
        estado="VINCULADO" if tx else "PENDIENTE",
    )


class RevisionTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.perfil = PerfilCRUDService.perfil_de(self.user)
        self.cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="DAVIVIENDA", tipo="AHORROS", numero="0000003469"
        )
        extracto = ExtractoBancario.objects.create(
            cuenta=self.cuenta, mes=5, anio=2026, saldo_inicial=0, saldo_final=0
        )
        self.tx = TransaccionBancaria.objects.create(
            extracto=extracto,
            fecha=date(2026, 5, 20),
            descripcion="ABONO ACH 0099887766",
            valor=Decimal("123456.00"),
            saldo=Decimal("0"),
        )
        self.extracto = extracto

    def _propuesta(self, soporte=None, resultado="REVISION_MANUAL", asignaciones=None):
        return CorrelacionPropuesta.objects.create(
            transaccion=self.tx,
            soporte=soporte,
            resultado=resultado,
            valor_movimiento=self.tx.valor,
            asignaciones=asignaciones or [],
            reglas_version="t",
            huella=hashlib.sha256(str(soporte and soporte.pk).encode()).hexdigest(),
        )

    def test_confirmar_vincula_el_soporte_y_deja_evento(self):
        s = _soporte(self.cuenta, "123456.00")
        p = Revision.confirmar(self._propuesta(s), self.perfil, "Coincide con el comprobante")
        s.refresh_from_db()
        self.assertEqual(p.estado, CorrelacionPropuesta.Estado.CONFIRMADA)
        self.assertEqual(p.revisado_por, self.perfil)
        self.assertIsNotNone(p.revisado_en)
        self.assertEqual(s.transaccion, self.tx)
        self.assertEqual(s.estado, SoportePagoCorreo.Estado.VINCULADO)
        ev = CorrelacionEvento.objects.get(propuesta=p)
        self.assertEqual(
            (ev.accion, ev.estado_anterior, ev.estado_posterior),
            ("CONFIRMAR", "PROPUESTA", "CONFIRMADA"),
        )
        self.assertTrue(ev.detalle["soporte_vinculado_por_esta_confirmacion"])
        # no crea pagos ni aplicaciones
        self.assertFalse(MovimientoBancarioAplicacion.objects.exists())
        self.assertFalse(PagoCliente.objects.exists())

    def test_no_consume_mas_que_el_disponible(self):
        _soporte(self.cuenta, "100000.00", b"otro", tx=self.tx)  # ya cubre 100.000 del movimiento
        s = _soporte(self.cuenta, "123456.00")
        with self.assertRaises(ValidationError) as e:
            Revision.confirmar(self._propuesta(s), self.perfil)
        self.assertIn("disponibles", str(e.exception.detail["soporte"]))
        s.refresh_from_db()
        self.assertIsNone(s.transaccion)
        self.assertFalse(CorrelacionEvento.objects.exists())

    def test_soporte_de_otro_movimiento_no_se_mueve(self):
        otro = TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=date(2026, 5, 21),
            descripcion="OTRO",
            valor=Decimal("123456.00"),
            saldo=Decimal("0"),
        )
        s = _soporte(self.cuenta, "123456.00", tx=otro)
        with self.assertRaises(ValidationError):
            Revision.confirmar(self._propuesta(s), self.perfil)

    def test_sin_soporte_solo_se_confirma_si_el_extracto_basta(self):
        with self.assertRaises(ValidationError):
            Revision.confirmar(self._propuesta(), self.perfil)
        CorrelacionPropuesta.objects.all().delete()
        p = Revision.confirmar(self._propuesta(resultado="CLARO_POR_EXTRACTO"), self.perfil)
        self.assertEqual(p.estado, "CONFIRMADA")

    def test_asignaciones_mayores_al_disponible(self):
        MovimientoBancarioAplicacion.objects.create(
            transaccion=self.tx,
            tipo_referencia="OTRO",
            monto_aplicado=Decimal("100000.00"),
            fecha_aplicacion=self.tx.fecha,
        )
        p = self._propuesta(
            resultado="CLARO_POR_EXTRACTO",
            asignaciones=[{"factura_uuid": "x", "monto": "123456.00", "numero": "FV1"}],
        )
        with self.assertRaises(ValidationError) as e:
            Revision.confirmar(p, self.perfil)
        self.assertIn("asignaciones", e.exception.detail)

    def test_rechazar_exige_motivo_y_solo_abiertas(self):
        p = self._propuesta()
        with self.assertRaises(ValidationError):
            Revision.rechazar(p, self.perfil, "  ")
        p = Revision.rechazar(p, self.perfil, "No es un cobro de cliente")
        self.assertEqual(p.estado, "RECHAZADA")
        self.assertEqual(p.motivo_estado, "No es un cobro de cliente")
        with self.assertRaises(EstadoNoPermitido):
            Revision.confirmar(p, self.perfil)
        with self.assertRaises(EstadoNoPermitido):
            Revision.rechazar(p, self.perfil, "otra vez")

    def test_revertir_desvincula_y_vuelve_a_la_bandeja(self):
        s = _soporte(self.cuenta, "123456.00")
        p = Revision.confirmar(self._propuesta(s), self.perfil)
        p = Revision.revertir(p, self.perfil, "Me equivoque de soporte")
        s.refresh_from_db()
        self.assertEqual(p.estado, "PROPUESTA")
        self.assertIsNone(s.transaccion)
        self.assertEqual(s.estado, "PENDIENTE")
        self.assertEqual(
            list(p.eventos.values_list("accion", flat=True)), ["CONFIRMAR", "REVERTIR"]
        )
        self.assertTrue(CorrelacionPropuesta.objects.filter(pk=p.pk).exists())  # nada se borra

    def test_revertir_no_desvincula_un_vinculo_previo(self):
        s = _soporte(self.cuenta, "123456.00", tx=self.tx)  # vinculado a mano antes de la propuesta
        p = Revision.confirmar(self._propuesta(s), self.perfil)
        Revision.revertir(p, self.perfil, "Reabrir la revision")
        s.refresh_from_db()
        self.assertEqual(s.transaccion, self.tx)

    def test_revertir_bloqueado_si_hay_aplicaciones(self):
        p = Revision.confirmar(self._propuesta(resultado="CLARO_POR_EXTRACTO"), self.perfil)
        MovimientoBancarioAplicacion.objects.create(
            transaccion=self.tx,
            tipo_referencia="OTRO",
            monto_aplicado=Decimal("1000.00"),
            fecha_aplicacion=self.tx.fecha,
        )
        with self.assertRaises(ValidationError):
            Revision.revertir(p, self.perfil, "Reabrir la revision")

    def test_el_motor_no_reabre_otra_propuesta_sobre_un_movimiento_confirmado(self):
        CorrelacionPropuestasService.proponer()  # sin soporte: huella H1
        vieja = CorrelacionPropuesta.objects.get(transaccion=self.tx, estado="PROPUESTA")
        s = _soporte(self.cuenta, "123456.00")
        s.documento_tercero = "890312749"
        s.save(update_fields=["documento_tercero"])
        CorrelacionPropuestasService.proponer()  # con soporte: H2, la vieja queda obsoleta
        nueva = CorrelacionPropuesta.objects.get(transaccion=self.tx, estado="PROPUESTA")
        self.assertEqual(nueva.soporte, s)
        Revision.confirmar(nueva, self.perfil)
        # el soporte deja de explicar el movimiento: la evidencia vuelve a H1
        SoportePagoCorreo.objects.filter(pk=s.pk).update(monto=Decimal("1.00"), transaccion=None)
        lote = CorrelacionPropuestasService.proponer()
        vieja.refresh_from_db()
        self.assertEqual(vieja.estado, "OBSOLETA")  # no se reabre con otra ya confirmada
        self.assertGreaterEqual(lote.resumen["ya_revisadas"], 1)
        self.assertFalse(
            CorrelacionPropuesta.objects.filter(transaccion=self.tx, estado="PROPUESTA").exists()
        )


@pytest.mark.django_db
def test_api_revision_permisos_y_codigos(api_admin, api_operador, api_visor):
    cuenta = CuentaBancaria.objects.create(
        nombre="Principal", banco="DAVIVIENDA", tipo="AHORROS", numero="0000003469"
    )
    extracto = ExtractoBancario.objects.create(
        cuenta=cuenta, mes=5, anio=2026, saldo_inicial=0, saldo_final=0
    )
    tx = TransaccionBancaria.objects.create(
        extracto=extracto,
        fecha=date(2026, 5, 10),
        descripcion="PAGO INTERBANC DESCONOCIDO",
        valor=Decimal("1500000.00"),
        saldo=Decimal("0"),
    )
    s = _soporte(cuenta, "1500000.00")
    p = CorrelacionPropuesta.objects.create(
        transaccion=tx,
        soporte=s,
        resultado="RESUELTO_CON_SOPORTE",
        valor_movimiento=tx.valor,
        reglas_version="t",
        huella="h1",
    )
    url = f"{URL}{p.uuid}/"
    assert api_visor.post(url + "confirmar/", {}, format="json").status_code == 403
    assert api_operador.post(url + "rechazar/", {"motivo": ""}, format="json").status_code == 422
    r = api_operador.post(url + "confirmar/", {"motivo": "ok"}, format="json")
    assert r.status_code == 200, r.content
    cuerpo = r.json()
    assert cuerpo["estado"] == "CONFIRMADA" and cuerpo["revisado_por"]
    assert cuerpo["eventos"][0]["accion"] == "CONFIRMAR" and cuerpo["eventos"][0]["actor"]
    assert api_admin.post(url + "confirmar/", {}, format="json").status_code == 409
    r = api_admin.post(url + "revertir/", {"motivo": "Revisar otra vez"}, format="json")
    assert r.status_code == 200 and r.json()["estado"] == "PROPUESTA"
    detalle = api_visor.get(url).json()
    assert [e["accion"] for e in detalle["eventos"]] == ["CONFIRMAR", "REVERTIR"]
    assert Cartera.objects.count() == 0
