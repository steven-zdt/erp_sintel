"""Fase 5: una propuesta confirmada se aplica a Cartera una sola vez, por las aplicaciones de Bancos."""

import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest import mock

from rest_framework.exceptions import ValidationError

from apps.bancos.models import (
    CorrelacionEvento,
    CorrelacionPropuesta,
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    SincronizacionBancaria,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.correlacion_aplicacion_service import (
    CorrelacionAplicacionService as Aplicacion,
)
from apps.bancos.services.correlacion_revision_service import (
    CorrelacionRevisionService as Revision,
)
from apps.bancos.services.correlacion_revision_service import EstadoNoPermitido
from apps.bancos.services.crud_service import MovimientoBancarioAplicacionCRUDService
from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.facturas.models import Factura
from apps.perfil.services.crud_service import PerfilCRUDService
from tests.base import SintelTestCase

URL = "/api/v1/bancos/correlacion-pagos/propuestas/"
EA = CorrelacionPropuesta.EstadoAplicacion


class AplicacionCarteraTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.perfil = PerfilCRUDService.perfil_de(self.user)
        self.cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="DAVIVIENDA", tipo="AHORROS", numero="0000003469"
        )
        extracto = ExtractoBancario.objects.create(
            cuenta=self.cuenta, mes=5, anio=2026, saldo_inicial=0, saldo_final=0
        )
        self.cliente = self._cliente("900860947", "Focus electronic security sistem S.A.S")
        self.f1, self.c1 = self._factura("FST381", "600000.00")
        self.f2, self.c2 = self._factura("FST382", "500000.00")
        self.tx = TransaccionBancaria.objects.create(
            extracto=extracto,
            fecha=date(2026, 5, 20),
            descripcion="PAGO INTERBANC FOCUS ELECTRONI",
            valor=Decimal("900000.00"),
            saldo=Decimal("0"),
        )
        self.soporte = SoportePagoCorreo.objects.create(
            sha256=hashlib.sha256(b"aplicar").hexdigest(),
            clase="COMPROBANTE_PAGO",
            remitente="tesoreria@focuselectronic.com.co",
            asunto="SOPORTE PAGO FST381 FST382",
            recibido_en=datetime(2026, 5, 21, tzinfo=UTC),
            sentido="ENTRADA",
            monto=Decimal("900000.00"),
            fecha_pago=date(2026, 5, 20),
            cuenta_bancaria=self.cuenta,
        )

    def _cliente(self, nit, nombre):
        return Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento=nit,
            razon_social=nombre,
            regimen_tributario="ORDINARIO",
            activo=True,
        )

    def _factura(self, numero, total, cliente=None):
        cliente = cliente or self.cliente
        f = Factura.objects.create(
            numero=numero,
            consecutivo=int(numero[3:]),
            naturaleza=Factura.Naturaleza.VENTA,
            fecha_emision="2026-05-01T00:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=cliente.numero_documento,
            receptor_razon_social=cliente.razon_social,
            cliente_uuid=cliente.uuid,
            subtotal=Decimal(total),
            total=Decimal(total),
        )
        c = Cartera.objects.create(
            cliente=cliente,
            numero_factura=numero,
            factura_uuid=f.uuid,
            fecha_emision=date(2026, 5, 1),
            fecha_vencimiento=date(2026, 6, 1),
            valor_total=Decimal(total),
        )
        return f, c

    def _confirmada(self, asignaciones=None):
        if asignaciones is None:
            asignaciones = [
                {"factura_uuid": str(self.f1.uuid), "monto": "600000.00", "numero": "FST381"},
                {"factura_uuid": str(self.f2.uuid), "monto": "300000.00", "numero": "FST382"},
            ]
        p = CorrelacionPropuesta.objects.create(
            transaccion=self.tx,
            soporte=self.soporte,
            resultado="RESUELTO_CON_SOPORTE",
            cliente_uuid=self.cliente.uuid,
            valor_movimiento=self.tx.valor,
            asignaciones=asignaciones,
            reglas_version="t",
            huella=hashlib.sha256(b"h").hexdigest(),
        )
        return Revision.confirmar(p, self.perfil, "Coincide con el comprobante")

    def test_aplica_el_reparto_en_cartera_una_sola_vez_y_queda_rastreable(self):
        p = Aplicacion.aplicar(self._confirmada(), self.perfil)
        self.assertEqual(p.estado_aplicacion, EA.APLICADA)
        self.assertEqual(p.aplicado_por, self.perfil)
        self.c1.refresh_from_db()
        self.c2.refresh_from_db()
        self.assertEqual(self.c1.saldo, Decimal("0.00"))  # pagada completa
        self.assertEqual(self.c2.saldo, Decimal("200000.00"))  # abono parcial
        apls = MovimientoBancarioAplicacion.objects.filter(transaccion=self.tx)
        self.assertEqual(apls.count(), 2)
        for a in apls:
            self.assertEqual(a.propuesta_correlacion, p)
            self.assertEqual(a.origen_matching, "CORRELACION")
            self.assertEqual((a.tercero_tipo, a.tercero_uuid), ("CLIENTE", self.cliente.uuid))
            self.assertEqual(a.fecha_aplicacion, self.tx.fecha)
        pagos = PagoCliente.objects.filter(origen="BANCOS")
        self.assertEqual(pagos.count(), 2)
        self.assertEqual({pg.fecha for pg in pagos}, {date(2026, 5, 20)})  # fecha del movimiento
        self.tx.refresh_from_db()
        self.assertTrue(self.tx.conciliado)
        ev = p.eventos.get(accion="APLICAR")
        self.assertEqual(len(ev.detalle["aplicaciones"]), 2)
        self.assertEqual(
            set(ev.detalle["pagos_cliente"]), {str(u) for u in pagos.values_list("uuid", flat=True)}
        )
        # Segunda vez: 409, sin crear nada
        with self.assertRaises(EstadoNoPermitido):
            Aplicacion.aplicar(p, self.perfil)
        self.assertEqual(PagoCliente.objects.count(), 2)
        self.assertEqual(MovimientoBancarioAplicacion.objects.count(), 2)

    def test_solo_se_aplica_una_confirmada(self):
        p = self._confirmada()
        CorrelacionPropuesta.objects.filter(pk=p.pk).update(estado="PROPUESTA")
        with self.assertRaises(EstadoNoPermitido):
            Aplicacion.aplicar(p, self.perfil)
        self.assertFalse(MovimientoBancarioAplicacion.objects.exists())

    def test_sin_reparto_no_hay_nada_que_aplicar(self):
        p = self._confirmada(asignaciones=[])
        with self.assertRaises(ValidationError) as e:
            Aplicacion.aplicar(p, self.perfil)
        self.assertIn("saldo inicial", str(e.exception.detail))

    def test_factura_de_otro_cliente_se_rechaza_sin_aplicar_nada(self):
        otro = self._cliente("890312749", "Otro SAS")
        f3, _ = self._factura("FST390", "300000.00", cliente=otro)
        p = self._confirmada(
            asignaciones=[
                {"factura_uuid": str(self.f1.uuid), "monto": "600000.00", "numero": "FST381"},
                {"factura_uuid": str(f3.uuid), "monto": "300000.00", "numero": "FST390"},
            ]
        )
        with self.assertRaises(ValidationError) as e:
            Aplicacion.aplicar(p, self.perfil)
        self.assertIn("no es del cliente", str(e.exception.detail))
        self.assertFalse(MovimientoBancarioAplicacion.objects.exists())
        self.assertFalse(PagoCliente.objects.exists())

    def test_saldo_cambiado_desde_la_confirmacion_revierte_todo_el_lote(self):
        p = self._confirmada()
        # Entre la confirmacion y la aplicacion alguien abono FST382: ya no caben 300.000.
        self.c2.valor_pagado = Decimal("400000.00")
        self.c2.save()
        with self.assertRaises(ValidationError):
            Aplicacion.aplicar(p, self.perfil)
        self.assertFalse(MovimientoBancarioAplicacion.objects.exists())  # tampoco la de FST381
        p.refresh_from_db()
        self.assertEqual(p.estado_aplicacion, EA.SIN_APLICAR)

    def test_soporte_ya_pagado_desde_el_correo_no_se_aplica_otra_vez(self):
        p = self._confirmada()
        PagoCliente.objects.create(
            cartera=self.c1,
            fecha=date(2026, 5, 20),
            monto=Decimal("600000.00"),
            origen="CORREO",
            soporte_correo_uuid=self.soporte.uuid,
        )
        with self.assertRaises(ValidationError) as e:
            Aplicacion.aplicar(p, self.perfil)
        self.assertIn("doble_pago", str(e.exception.detail))
        self.assertFalse(MovimientoBancarioAplicacion.objects.exists())

    def test_cartera_falla_queda_pendiente_y_reintentar_no_duplica(self):
        p = self._confirmada()
        destino = "apps.clientes.services.business_service.CarteraBusinessService"
        with mock.patch(
            f"{destino}.registrar_abono_desde_conciliacion_bancaria",
            side_effect=RuntimeError("Cartera caida"),
        ):
            p = Aplicacion.aplicar(p, self.perfil)
        self.assertEqual(p.estado_aplicacion, EA.PENDIENTE_APLICACION)
        self.assertEqual(MovimientoBancarioAplicacion.objects.count(), 2)
        self.assertFalse(PagoCliente.objects.exists())
        self.assertEqual(SincronizacionBancaria.objects.filter(estado="PENDIENTE").count(), 2)
        # Reintento que vuelve a fallar: sigue pendiente
        with mock.patch(
            f"{destino}.registrar_abono_desde_conciliacion_bancaria",
            side_effect=RuntimeError("Cartera caida"),
        ):
            p = Aplicacion.reintentar(p, self.perfil)
        self.assertEqual(p.estado_aplicacion, EA.PENDIENTE_APLICACION)
        # Cartera vuelve: el reintento resuelve sin crear aplicaciones nuevas
        p = Aplicacion.reintentar(p, self.perfil)
        self.assertEqual(p.estado_aplicacion, EA.APLICADA)
        self.assertEqual(MovimientoBancarioAplicacion.objects.count(), 2)
        self.assertEqual(PagoCliente.objects.filter(origen="BANCOS").count(), 2)
        self.c1.refresh_from_db()
        self.assertEqual(self.c1.saldo, Decimal("0.00"))
        self.assertFalse(SincronizacionBancaria.objects.filter(estado="PENDIENTE").exists())
        with self.assertRaises(EstadoNoPermitido):
            Aplicacion.reintentar(p, self.perfil)
        self.assertEqual(
            list(p.eventos.values_list("accion", flat=True)),
            ["CONFIRMAR", "APLICAR", "REINTENTAR", "REINTENTAR"],
        )

    def test_revertir_tras_reversar_las_aplicaciones_vuelve_a_sin_aplicar(self):
        p = Aplicacion.aplicar(self._confirmada(), self.perfil)
        with self.assertRaises(ValidationError):  # con aplicaciones vivas no se revierte
            Revision.revertir(p, self.perfil, "Reabrir la revision")
        for a in MovimientoBancarioAplicacion.objects.filter(propuesta_correlacion=p):
            MovimientoBancarioAplicacionCRUDService.eliminar_aplicacion(a)
        self.c1.refresh_from_db()
        self.assertEqual(self.c1.saldo, Decimal("600000.00"))  # Cartera reversada por Bancos
        p = Revision.revertir(p, self.perfil, "Reabrir la revision")
        self.assertEqual((p.estado, p.estado_aplicacion), ("PROPUESTA", EA.SIN_APLICAR))
        self.assertTrue(CorrelacionEvento.objects.filter(propuesta=p, accion="APLICAR").exists())

    def test_api_aplicar_permisos_y_conflicto(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient

        p = self._confirmada()
        visor = APIClient()
        visor.force_authenticate(
            get_user_model().objects.create_user(
                email="visor@test.sintel.local", username="visor", password="x", rol="VISOR"
            )
        )
        r = visor.post(f"{URL}{p.uuid}/aplicar/", {}, format="json")
        self.assertEqual(r.status_code, 403)
        r = self.api_client.post(f"{URL}{p.uuid}/aplicar/", {}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["estado_aplicacion"], "APLICADA")
        self.assertEqual(len(r.json()["aplicaciones"]), 2)
        self.assertEqual(r.json()["eventos"][-1]["accion"], "APLICAR")
        r = self.api_client.post(f"{URL}{p.uuid}/aplicar/", {}, format="json")
        self.assertEqual(r.status_code, 409)
        r = self.api_client.get(f"{URL}?estado=TODAS&aplicacion=APLICADA")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["count"], 1)
        r = self.api_client.post(f"{URL}{p.uuid}/reintentar-aplicacion/", {}, format="json")
        self.assertEqual(r.status_code, 409)
