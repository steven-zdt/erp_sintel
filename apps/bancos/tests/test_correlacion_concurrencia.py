"""Fase 7 (DoD): dos personas aplicando a la vez la misma propuesta confirmada -> Cartera recibe el pago UNA sola vez.

Hilos reales con `transaction=True` (cada hilo, su conexion); un test dentro de la transaccion normal de
pytest-django no detectaria un `select_for_update()` mal usado.
"""

import hashlib
import threading
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from django.db import connection

from apps.bancos.models import (
    CorrelacionPropuesta,
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.correlacion_aplicacion_service import CorrelacionAplicacionService
from apps.bancos.services.correlacion_revision_service import CorrelacionRevisionService
from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.facturas.models import Factura
from apps.perfil.services.crud_service import PerfilCRUDService


@pytest.mark.django_db(transaction=True)
def test_dos_aplicaciones_simultaneas_de_la_misma_propuesta_pagan_una_sola_vez(
    empresa, usuario_admin
):
    perfil = PerfilCRUDService.perfil_de(usuario_admin)
    cuenta = CuentaBancaria.objects.create(
        nombre="Principal", banco="DAVIVIENDA", tipo="AHORROS", numero="0000003469"
    )
    extracto = ExtractoBancario.objects.create(
        cuenta=cuenta, mes=5, anio=2026, saldo_inicial=0, saldo_final=0
    )
    cliente = Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900860947",
        razon_social="Cliente Concurrencia",
        regimen_tributario="ORDINARIO",
        activo=True,
    )
    factura = Factura.objects.create(
        numero="FST381",
        consecutivo=381,
        naturaleza=Factura.Naturaleza.VENTA,
        fecha_emision="2026-05-01T00:00:00Z",
        emisor_nit=empresa.nit,
        emisor_razon_social=empresa.razon_social,
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid,
        subtotal=Decimal("600000.00"),
        total=Decimal("600000.00"),
    )
    cartera = Cartera.objects.create(
        cliente=cliente,
        numero_factura="FST381",
        factura_uuid=factura.uuid,
        fecha_emision=date(2026, 5, 1),
        fecha_vencimiento=date(2026, 6, 1),
        valor_total=Decimal("600000.00"),
    )
    tx = TransaccionBancaria.objects.create(
        extracto=extracto,
        fecha=date(2026, 5, 20),
        descripcion="PAGO INTERBANC",
        valor=Decimal("600000.00"),
        saldo=Decimal("0"),
    )
    soporte = SoportePagoCorreo.objects.create(
        sha256=hashlib.sha256(b"conc").hexdigest(),
        clase="COMPROBANTE_PAGO",
        remitente="t@x.co",
        asunto="PAGO FST381",
        recibido_en=datetime(2026, 5, 21, tzinfo=UTC),
        sentido="ENTRADA",
        monto=Decimal("600000.00"),
        fecha_pago=date(2026, 5, 20),
        cuenta_bancaria=cuenta,
    )
    propuesta = CorrelacionPropuesta.objects.create(
        transaccion=tx,
        soporte=soporte,
        resultado="RESUELTO_CON_SOPORTE",
        cliente_uuid=cliente.uuid,
        valor_movimiento=tx.valor,
        asignaciones=[
            {"factura_uuid": str(factura.uuid), "monto": "600000.00", "numero": "FST381"}
        ],
        reglas_version="t",
        huella=hashlib.sha256(b"h").hexdigest(),
    )
    CorrelacionRevisionService.confirmar(propuesta, perfil, "Coincide")

    resultados = {}
    barrera = threading.Barrier(2)

    def _aplicar(nombre):
        try:
            barrera.wait(timeout=5)
            CorrelacionAplicacionService.aplicar(propuesta, perfil)
            resultados[nombre] = "OK"
        except Exception as exc:
            resultados[nombre] = f"RECHAZADO: {type(exc).__name__}"
        finally:
            connection.close()

    hilos = [threading.Thread(target=_aplicar, args=(n,)) for n in ("A", "B")]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(timeout=20)

    assert sorted(r[:2] for r in resultados.values()) == ["OK", "RE"], resultados
    cartera.refresh_from_db()
    assert (cartera.valor_pagado, cartera.saldo) == (Decimal("600000.00"), Decimal("0.00"))
    assert PagoCliente.objects.filter(origen="BANCOS").count() == 1
    assert MovimientoBancarioAplicacion.objects.filter(transaccion=tx).count() == 1
