"""Lote 5, B-06: borrar un extracto con conciliaciones/aplicaciones exige forzar=true."""

import pytest

from apps.bancos.models import CuentaBancaria, ExtractoBancario, TransaccionBancaria

EXT = "/api/v1/bancos/extractos/"


@pytest.fixture
def extracto(db):
    cuenta = CuentaBancaria.objects.create(nombre="C", banco="B", tipo="AHORROS", numero="L5-1")
    return ExtractoBancario.objects.create(cuenta=cuenta, mes=1, anio=2026)


def _tx(extracto, conciliado):
    return TransaccionBancaria.objects.create(
        extracto=extracto,
        fecha="2026-01-05",
        descripcion="x",
        valor=100,
        saldo=100,
        conciliado=conciliado,
    )


@pytest.mark.django_db
def test_extracto_sin_conciliaciones_se_borra_normal(api_admin, extracto):
    _tx(extracto, False)
    assert api_admin.delete(f"{EXT}{extracto.uuid}/").status_code == 204


@pytest.mark.django_db
def test_extracto_con_conciliadas_exige_forzar(api_admin, extracto):
    _tx(extracto, True)
    resp = api_admin.delete(f"{EXT}{extracto.uuid}/")
    assert resp.status_code in (400, 422), resp.content
    assert "forzar" in resp.content.decode()
    assert ExtractoBancario.objects.filter(pk=extracto.pk).exists()

    resp = api_admin.delete(f"{EXT}{extracto.uuid}/?forzar=true")
    assert resp.status_code == 204
    assert not ExtractoBancario.objects.filter(pk=extracto.pk).exists()


# --- 2026-11-28: la advertencia dice cuantos asientos quedan sin su movimiento ------------------


def _asiento_del_movimiento(tx):
    from apps.contabilidad.models import AsientoContable

    return AsientoContable.objects.create(
        numero=f"ASI-L5-{tx.pk}",
        fecha=tx.fecha,
        descripcion="x",
        estado="APROBADO",
        documento_origen_app="bancos",
        documento_origen_modelo="TransaccionBancaria",
        documento_origen_id=tx.pk,
    )


def _pedir(api, accion, extracto, **datos):
    if accion == "eliminar":
        sufijo = "?forzar=true" if datos.get("forzar") else ""
        return api.delete(f"{EXT}{extracto.uuid}/{sufijo}")
    ExtractoBancario.objects.filter(pk=extracto.pk).update(archivo_s3="extracto.csv")
    return api.post(f"{EXT}{extracto.uuid}/procesar/")


@pytest.mark.django_db
@pytest.mark.parametrize("accion", ["eliminar", "reprocesar"])
def test_la_advertencia_cuenta_los_asientos_enlazados(api_admin, extracto, accion):
    for conciliado in (True, True, False):
        tx = _tx(extracto, conciliado)
        if conciliado:
            _asiento_del_movimiento(tx)

    resp = _pedir(api_admin, accion, extracto)

    assert resp.status_code == 422, resp.content
    texto = resp.content.decode()
    assert "2 asiento(s) contable(s)" in texto and "forzar=true" in texto


@pytest.mark.django_db
@pytest.mark.parametrize("accion", ["eliminar", "reprocesar"])
def test_sin_asientos_la_advertencia_no_los_menciona(api_admin, extracto, accion):
    _tx(extracto, True)

    resp = _pedir(api_admin, accion, extracto)

    assert resp.status_code == 422, resp.content
    assert "asiento" not in resp.content.decode()


@pytest.mark.django_db
def test_forzar_el_borrado_conserva_los_asientos(api_admin, extracto):
    asiento = _asiento_del_movimiento(_tx(extracto, True))

    assert _pedir(api_admin, "eliminar", extracto, forzar=True).status_code == 204
    asiento.refresh_from_db()
    assert asiento.documento_origen_id


# --- 2026-11-12: eliminar un extracto ya trabajado deshace lo que dependia de el ---------------


def _venta_con_cartera(total="1000000.00"):
    from datetime import date
    from decimal import Decimal

    from apps.clientes.models import Cartera, Cliente
    from apps.empresa.models import Empresa
    from apps.facturas.models import Factura

    empresa = Empresa.objects.first()
    cliente = Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900777001",
        razon_social="Cliente Borrar Extracto",
        regimen_tributario="ORDINARIO",
    )
    factura = Factura.objects.create(
        numero="FBX1",
        consecutivo=1,
        naturaleza="VENTA",
        tipo="FE",
        emisor_nit=empresa.nit,
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid,
        fecha_emision="2026-01-02T00:00:00Z",
        subtotal=Decimal(total),
        total=Decimal(total),
    )
    cartera = Cartera.objects.create(
        cliente=cliente,
        numero_factura="FBX1",
        factura_uuid=factura.uuid,
        fecha_emision=date(2026, 1, 2),
        fecha_vencimiento=date(2026, 2, 1),
        valor_total=Decimal(total),
    )
    return cliente, factura, cartera


@pytest.mark.django_db
def test_forzar_reversa_abonos_libera_soportes_y_quita_propuestas(api_admin, empresa, extracto):
    import hashlib
    from datetime import UTC, date, datetime
    from decimal import Decimal

    from apps.bancos.models import (
        CorrelacionEvento,
        CorrelacionPropuesta,
        MovimientoBancarioAplicacion,
        SoportePagoCorreo,
    )
    from apps.bancos.services.crud_service import MovimientoBancarioAplicacionCRUDService
    from apps.clientes.models import PagoCliente

    cliente, factura, cartera = _venta_con_cartera()
    tx = TransaccionBancaria.objects.create(
        extracto=extracto, fecha=date(2026, 1, 10), descripcion="PAGO", valor=Decimal("400000"),
        saldo=0,
    )  # fmt: skip
    MovimientoBancarioAplicacionCRUDService.crear_aplicacion(
        tx,
        {"tipo_referencia": "FACTURA_VENTA", "referencia_uuid": factura.uuid,
         "monto_aplicado": Decimal("400000.00")},
    )  # fmt: skip
    cartera.refresh_from_db()
    assert cartera.valor_pagado == Decimal("400000.00")
    soporte = SoportePagoCorreo.objects.create(
        sha256=hashlib.sha256(b"bx").hexdigest(), clase="COMPROBANTE_PAGO", remitente="a@b.co",
        asunto="Pago", recibido_en=datetime(2026, 1, 10, tzinfo=UTC), sentido="ENTRADA",
        monto=Decimal("400000"), transaccion=tx, estado="VINCULADO",
    )  # fmt: skip
    p = CorrelacionPropuesta.objects.create(
        transaccion=tx, soporte=soporte, resultado="RESUELTO_CON_SOPORTE", estado="CONFIRMADA",
        valor_movimiento=tx.valor, reglas_version="t", huella="h",
    )  # fmt: skip
    CorrelacionEvento.objects.create(
        propuesta=p, accion="CONFIRMAR", estado_anterior="PROPUESTA", estado_posterior="CONFIRMADA"
    )

    resp = api_admin.delete(f"{EXT}{extracto.uuid}/")
    assert resp.status_code == 422, resp.content
    texto = resp.content.decode()
    assert "$400.000" in texto and "soporte" in texto and "propuesta" in texto
    assert MovimientoBancarioAplicacion.objects.exists()  # nada cambio

    assert api_admin.delete(f"{EXT}{extracto.uuid}/?forzar=true").status_code == 204
    cartera.refresh_from_db()
    soporte.refresh_from_db()
    assert cartera.valor_pagado == Decimal("0.00")  # abono reversado
    assert sorted(PagoCliente.objects.values_list("monto", flat=True)) == [
        Decimal("-400000.00"),
        Decimal("400000.00"),
    ]
    assert (soporte.transaccion_id, soporte.estado) == (None, "PENDIENTE")
    assert not CorrelacionPropuesta.objects.exists()
    assert not ExtractoBancario.objects.filter(pk=extracto.pk).exists()


@pytest.mark.django_db
def test_operador_no_borra_extractos(api_operador, extracto):
    assert api_operador.delete(f"{EXT}{extracto.uuid}/").status_code == 403
