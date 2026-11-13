"""Fase 3: bandeja persistente e idempotente de propuestas de correlacion (no crea pagos)."""

import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest import mock

import pytest
from django.db import connection

from apps.bancos.models import (
    CorrelacionLote,
    CorrelacionPropuesta,
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.correlacion_propuestas_service import (
    CorrelacionPropuestasService as Servicio,
)
from apps.bancos.services.correlacion_propuestas_service import LoteEnCurso
from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.facturas.models import Factura
from tests.base import SintelTestCase

URL_EJECUTAR = "/api/v1/bancos/correlacion-pagos/ejecutar/"
URL_PROPUESTAS = "/api/v1/bancos/correlacion-pagos/propuestas/"


class PropuestasTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="DAVIVIENDA", tipo="AHORROS", numero="0000003469"
        )
        self.extracto = ExtractoBancario.objects.create(
            cuenta=self.cuenta, mes=5, anio=2026, saldo_inicial=0, saldo_final=0
        )
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="890312749",
            razon_social="SEGURIDAD ATLAS LTDA",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        factura = Factura.objects.create(
            numero="FV101",
            consecutivo=101,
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
            numero_factura="FV101",
            factura_uuid=factura.uuid,
            fecha_emision=date(2026, 5, 1),
            fecha_vencimiento=date(2026, 6, 1),
            valor_total=Decimal("1000000.00"),
        )
        self.claro = self._tx("1000000.00", "TRANSF 890312749 SEGURIDAD ATLAS")
        self.dudoso = self._tx("123456.00", "ABONO ACH 0099887766")
        self._tx("37.00", "ABONO INTERESES AHORROS")  # no es cobro: no genera propuesta

    def _tx(self, valor, descripcion, dia=20):
        return TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=date(2026, 5, dia),
            descripcion=descripcion,
            valor=Decimal(valor),
            saldo=Decimal("0"),
        )

    def _propuesta(self, tx):
        return CorrelacionPropuesta.objects.get(
            transaccion=tx, estado=CorrelacionPropuesta.Estado.PROPUESTA
        )

    def test_genera_una_propuesta_por_cobro_y_no_toca_saldos(self):
        lote = Servicio.proponer()
        self.assertEqual(lote.estado, CorrelacionLote.Estado.TERMINADO)
        self.assertEqual(lote.resumen["creadas"], 2)
        self.assertEqual(self._propuesta(self.claro).resultado, "CLARO_POR_EXTRACTO")
        self.assertEqual(self._propuesta(self.claro).asignaciones[0]["numero"], "FV101")
        self.assertEqual(self._propuesta(self.dudoso).resultado, "REVISION_MANUAL")
        self.cartera.refresh_from_db()
        self.assertEqual(self.cartera.saldo, Decimal("1000000.00"))
        self.assertFalse(MovimientoBancarioAplicacion.objects.exists())
        self.assertFalse(PagoCliente.objects.exists())
        self.assertFalse(TransaccionBancaria.objects.filter(conciliado=True).exists())

    def test_reejecutar_no_duplica(self):
        Servicio.proponer()
        segundo = Servicio.proponer()
        self.assertEqual(segundo.resumen["creadas"], 0)
        self.assertEqual(segundo.resumen["sin_cambio"], 2)
        self.assertEqual(CorrelacionPropuesta.objects.count(), 2)

    def test_si_cambia_la_evidencia_la_vieja_queda_obsoleta(self):
        Servicio.proponer()
        vieja = self._propuesta(self.dudoso)
        SoportePagoCorreo.objects.create(
            sha256=hashlib.sha256(b"nuevo").hexdigest(),
            clase="COMPROBANTE_PAGO",
            remitente="tesoreria@atlas.test",
            asunto="Pago",
            recibido_en=datetime(2026, 5, 20, tzinfo=UTC),
            sentido="ENTRADA",
            message_uid=9,
            monto=Decimal("123456.00"),
            fecha_pago=date(2026, 5, 20),
            cuenta_bancaria=self.cuenta,
            documento_tercero="890312749",
        )
        lote = Servicio.proponer()
        vieja.refresh_from_db()
        self.assertEqual(vieja.estado, CorrelacionPropuesta.Estado.OBSOLETA)
        self.assertIn("evidencia cambio", vieja.motivo_estado)
        nueva = self._propuesta(self.dudoso)
        self.assertIsNotNone(nueva.soporte_id)
        self.assertEqual(lote.resumen["obsoletas"], 1)

    def test_lo_rechazado_con_la_misma_evidencia_no_reaparece(self):
        Servicio.proponer()
        p = self._propuesta(self.dudoso)
        p.estado = CorrelacionPropuesta.Estado.RECHAZADA
        p.save(update_fields=["estado"])
        lote = Servicio.proponer()
        self.assertEqual(lote.resumen["ya_revisadas"], 1)
        self.assertFalse(
            CorrelacionPropuesta.objects.filter(
                transaccion=self.dudoso, estado=CorrelacionPropuesta.Estado.PROPUESTA
            ).exists()
        )

    def test_lo_rechazado_no_reaparece_al_cambiar_la_version_de_reglas(self):
        from dataclasses import replace

        from apps.bancos.services import correlacion_propuestas_service as mod

        Servicio.proponer()
        p = self._propuesta(self.dudoso)
        p.estado = CorrelacionPropuesta.Estado.RECHAZADA
        p.save(update_fields=["estado"])
        v_otra = replace(mod.ReglasCorrelacion(), version="2099-01-vX")
        with mock.patch.object(mod, "ReglasCorrelacion", return_value=v_otra):
            lote = Servicio.proponer()
        self.assertEqual(lote.reglas_version, "2099-01-vX")
        self.assertEqual(lote.resumen["ya_revisadas"], 1)
        self.assertFalse(
            CorrelacionPropuesta.objects.filter(
                transaccion=self.dudoso, estado=CorrelacionPropuesta.Estado.PROPUESTA
            ).exists()
        )

    def test_movimiento_aplicado_cierra_su_propuesta(self):
        Servicio.proponer()
        MovimientoBancarioAplicacion.objects.create(
            transaccion=self.dudoso,
            tipo_referencia="OTRO",
            monto_aplicado=Decimal("123456.00"),
            fecha_aplicacion=self.dudoso.fecha,
        )
        Servicio.proponer()
        p = CorrelacionPropuesta.objects.get(transaccion=self.dudoso)
        self.assertEqual(p.estado, CorrelacionPropuesta.Estado.OBSOLETA)
        self.assertIn("ya no esta pendiente", p.motivo_estado)

    def test_un_solo_lote_a_la_vez(self):
        with mock.patch.object(connection, "cursor") as cursor:
            cursor.return_value.__enter__.return_value.fetchone.return_value = (False,)
            with self.assertRaises(LoteEnCurso):
                Servicio.proponer()
        self.assertFalse(CorrelacionLote.objects.exists())


@pytest.mark.django_db
def test_api_proponer_bandeja_y_permisos(api_admin, api_operador, api_visor):
    cuenta = CuentaBancaria.objects.create(
        nombre="Principal", banco="DAVIVIENDA", tipo="AHORROS", numero="0000003469"
    )
    extracto = ExtractoBancario.objects.create(
        cuenta=cuenta, mes=5, anio=2026, saldo_inicial=0, saldo_final=0
    )
    TransaccionBancaria.objects.create(
        extracto=extracto,
        fecha=date(2026, 5, 10),
        descripcion="PAGO INTERBANC DESCONOCIDO",
        valor=Decimal("1500000.00"),
        saldo=Decimal("0"),
    )
    assert api_visor.post(URL_EJECUTAR, {"modo": "proponer"}, format="json").status_code == 403
    r = api_operador.post(URL_EJECUTAR, {"modo": "proponer"}, format="json")
    assert r.status_code == 200 and r.json()["resumen"]["creadas"] == 1
    assert api_admin.post(URL_EJECUTAR, {"modo": "aplicar"}, format="json").status_code == 422
    lista = api_visor.get(URL_PROPUESTAS)
    assert lista.status_code == 200
    filas = lista.json()["results"]
    assert len(filas) == 1 and filas[0]["resultado"] == "REVISION_MANUAL"
    detalle = api_visor.get(f"{URL_PROPUESTAS}{filas[0]['uuid']}/")
    assert detalle.status_code == 200 and "evidencia" in detalle.json()
    assert api_visor.get(URL_PROPUESTAS, {"cliente": "no-es-uuid"}).status_code == 400
    assert api_admin.post(URL_PROPUESTAS, {}, format="json").status_code == 405
    assert api_visor.get(URL_PROPUESTAS, {"estado": "TODAS"}).json()["count"] == 1
