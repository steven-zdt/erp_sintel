"""Auditoria bancos (2026-10-24): un abono que no se refleja en Cartera/CxP queda PENDIENTE y se puede reintentar, y el
OPERADOR sube y procesa extractos (borrarlos sigue siendo de ADMIN)."""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APIClient

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    SincronizacionBancaria,
    TransaccionBancaria,
)
from apps.bancos.services.payment_application_service import PaymentApplicationService
from apps.facturas.models import Factura
from apps.proveedores.models import CuentasPagar, Proveedor
from tests.base import SintelTestCase

SYNC = "/api/v1/bancos/sincronizaciones/"


def _cliente(rol, email):
    usuario = get_user_model().objects.create_user(email=email, password="x-Clave-123", rol=rol)
    cliente = APIClient()
    cliente.force_authenticate(user=usuario)
    return cliente


class _Roto:
    """Reemplaza PaymentApplicationService._ejecutar por una version que falla (y lo restaura al salir)."""

    def __init__(self, mensaje):
        self.mensaje = mensaje

    def __enter__(self):
        self.original = PaymentApplicationService.__dict__["_ejecutar"]
        mensaje = self.mensaje

        def roto(*args, **kwargs):
            raise RuntimeError(mensaje)

        PaymentApplicationService._ejecutar = staticmethod(roto)

    def __exit__(self, *exc):
        PaymentApplicationService._ejecutar = self.original


class SincronizacionPendienteTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        cuenta = CuentaBancaria.objects.create(
            nombre="Cuenta Sync", banco="Banco Test", tipo="AHORROS", numero="SYNC-1"
        )
        self.extracto = ExtractoBancario.objects.create(
            cuenta=cuenta, mes=6, anio=2026, saldo_inicial=Decimal("0"), saldo_final=Decimal("0")
        )
        self.proveedor = Proveedor.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900111222",
            razon_social="Proveedor Sync",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        self.factura = Factura.objects.create(
            numero="FC-SYNC-1",
            consecutivo=1,
            naturaleza=Factura.Naturaleza.COMPRA,
            fecha_emision="2026-06-01T00:00:00Z",
            emisor_nit=self.proveedor.numero_documento,
            emisor_razon_social=self.proveedor.razon_social,
            receptor_nit=self.empresa.nit,
            receptor_razon_social=self.empresa.razon_social,
            proveedor_uuid=self.proveedor.uuid,
            subtotal=Decimal("500000.00"),
            total=Decimal("500000.00"),
        )
        self.transaccion = TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=date(2026, 6, 20),
            descripcion="Pago sync",
            valor=Decimal("-300000.00"),
            saldo=Decimal("-300000.00"),
        )

    def _conciliar(self):
        return self.api_client.patch(
            f"/api/v1/bancos/transacciones/{self.transaccion.uuid}/conciliar/",
            {"factura_uuid": str(self.factura.uuid), "conciliado": True},
            format="json",
        )

    def test_un_fallo_de_cxp_deja_la_sincronizacion_pendiente_sin_revertir_el_banco(self):
        with _Roto("CxP caida"):
            resp = self._conciliar()
        self.assertEqual(
            resp.status_code, status.HTTP_200_OK, resp.content
        )  # el banco no se revierte
        self.transaccion.refresh_from_db()
        self.assertTrue(self.transaccion.conciliado)
        self.assertFalse(CuentasPagar.objects.filter(factura_uuid=self.factura.uuid).exists())

        pendiente = SincronizacionBancaria.objects.get()
        self.assertEqual(
            (pendiente.estado, pendiente.operacion, pendiente.monto, pendiente.intentos),
            ("PENDIENTE", "ABONO", Decimal("300000.00"), 1),
        )
        self.assertIn("CxP caida", pendiente.ultimo_error)

        # La API lo muestra (con el numero de la factura) para el aviso de la UI.
        lista = self.api_client.get(SYNC + "?estado=PENDIENTE").json()
        self.assertEqual(lista["count"], 1)
        self.assertEqual(lista["results"][0]["factura_numero"], "FC-SYNC-1")

    def test_reintentar_lo_resuelve_y_abona_en_cxp(self):
        sync = SincronizacionBancaria.objects.create(
            operacion="ABONO",
            factura_uuid=self.factura.uuid,
            monto=Decimal("300000.00"),
            fecha=date(2026, 6, 20),
            ultimo_error="x",
        )
        resp = self.api_client.post(f"{SYNC}{sync.uuid}/reintentar/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertTrue(resp.json()["resuelta"])
        sync.refresh_from_db()
        self.assertEqual(sync.estado, "RESUELTA")
        self.assertIsNotNone(sync.resuelta_en)
        cxp = CuentasPagar.objects.get(factura_uuid=self.factura.uuid)
        self.assertEqual(cxp.valor_pagado, Decimal("300000.00"))

    def test_si_el_reintento_vuelve_a_fallar_cuenta_el_intento(self):
        sync = SincronizacionBancaria.objects.create(
            operacion="ABONO", factura_uuid=self.factura.uuid, monto=Decimal("1.00")
        )
        with _Roto("sigue caida"):
            resp = self.api_client.post(f"{SYNC}{sync.uuid}/reintentar/")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["resuelta"])
        sync.refresh_from_db()
        self.assertEqual((sync.estado, sync.intentos), ("PENDIENTE", 2))

    def test_reintentar_todas_y_permisos(self):
        for monto in ("100.00", "200.00"):
            SincronizacionBancaria.objects.create(
                operacion="ABONO", factura_uuid=self.factura.uuid, monto=Decimal(monto)
            )
        visor = _cliente("VISOR", "visor-sync@sintel.co")
        self.assertEqual(visor.get(SYNC).status_code, 200)  # el VISOR ve el aviso
        self.assertEqual(visor.post(SYNC + "reintentar-todas/").status_code, 403)
        # Nadie crea sincronizaciones a mano: solo el sistema al fallar un abono.
        self.assertEqual(self.api_client.post(SYNC, {}, format="json").status_code, 405)
        resp = self.api_client.post(SYNC + "reintentar-todas/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["intentadas"], 2)
        self.assertEqual(SincronizacionBancaria.objects.filter(estado="PENDIENTE").count(), 0)


class ExtractosOperadorTests(SintelTestCase):
    def test_el_operador_sube_extractos_pero_no_los_borra(self):
        cuenta = CuentaBancaria.objects.create(
            nombre="Cuenta Op", banco="Banco Test", tipo="AHORROS", numero="OP-1"
        )
        operador = _cliente("OPERADOR", "operador-banco@sintel.co")
        visor = _cliente("VISOR", "visor-banco@sintel.co")
        extracto = ExtractoBancario.objects.create(
            cuenta=cuenta, mes=7, anio=2026, saldo_inicial=Decimal("0"), saldo_final=Decimal("0")
        )
        base = "/api/v1/bancos/extractos/"
        cuerpo = {
            "cuenta": str(cuenta.uuid),
            "mes": 8,
            "anio": 2026,
            "saldo_inicial": "0",
            "saldo_final": "0",
        }
        self.assertEqual(visor.post(base, cuerpo, format="json").status_code, 403)
        self.assertNotEqual(operador.post(base, cuerpo, format="json").status_code, 403)
        self.assertNotEqual(operador.post(f"{base}{extracto.uuid}/procesar/").status_code, 403)
        self.assertEqual(operador.delete(f"{base}{extracto.uuid}/").status_code, 403)
        # Las cuentas siguen siendo de ADMIN
        cuerpo_cuenta = {"nombre": "X", "banco": "B", "tipo": "AHORROS", "numero": "9"}
        self.assertEqual(
            operador.post("/api/v1/bancos/cuentas/", cuerpo_cuenta, format="json").status_code, 403
        )
