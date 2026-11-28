"""Conciliaciones internas (plan post-auditoria, Fase 11): el saldo de cada modulo contra el mayor al corte."""

import itertools
from datetime import date
from decimal import Decimal as D

import pytest

from apps.bancos.models import CuentaBancaria, ExtractoBancario
from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.contabilidad.models import AsientoContable, MovimientoContable
from apps.contabilidad.services.conciliaciones_service import conciliaciones
from apps.proveedores.models import CuentasPagar, PagoProveedor, Proveedor

pytestmark = pytest.mark.django_db
_contador = itertools.count(1)
CORTE = date(2026, 3, 31)


def _asiento(fecha, lineas, estado="APROBADO"):
    asiento = AsientoContable.objects.create(
        numero=f"CON-{next(_contador)}", fecha=fecha, descripcion="conciliacion", estado=estado
    )
    for cuenta, debe, haber, nit in lineas:
        MovimientoContable.objects.create(
            asiento=asiento, cuenta_codigo=cuenta, debe=D(debe), haber=D(haber), tercero_nit=nit
        )


def _partida(corte, clave):
    return next(p for p in conciliaciones(corte)["partidas"] if p["clave"] == clave)


def _tercero(modelo, nit, nombre):
    return modelo.objects.create(
        tipo_persona="JURIDICA", tipo_documento="NIT", numero_documento=nit, razon_social=nombre
    )


def test_la_cartera_al_corte_devuelve_los_cobros_posteriores():
    cartera = Cartera.objects.create(
        cliente=_tercero(Cliente, "900111222", "Cliente Uno"),
        numero_factura="FV-1",
        fecha_emision=date(2026, 3, 1),
        fecha_vencimiento=date(2026, 4, 1),
        valor_total=D("100"),
        valor_pagado=D("60"),
    )
    PagoCliente.objects.create(cartera=cartera, fecha=date(2026, 4, 5), monto=D("60"))
    # El libro escribe el NIT con digito de verificacion; ademas hay una linea sin tercero.
    _asiento(date(2026, 3, 1), [("130505", 100, 0, "900111222-7"), ("413501", 0, 100, "")])
    _asiento(date(2026, 3, 2), [("130505", 5, 0, ""), ("413501", 0, 5, "")])
    _asiento(date(2026, 3, 3), [("130505", 999, 0, ""), ("413501", 0, 999, "")], "BORRADOR")

    al_corte = _partida(CORTE, "cartera")
    assert (al_corte["libro"], al_corte["modulo"], al_corte["diferencia"]) == (105, 100, 5)
    assert al_corte["cuadra"] is False
    assert [(d["nombre"], d["diferencia"]) for d in al_corte["detalle"]] == [("Sin tercero", 5)]

    _asiento(date(2026, 4, 5), [("111005", 60, 0, ""), ("130505", 0, 60, "900111222")])
    despues = _partida(date(2026, 4, 30), "cartera")
    assert (despues["libro"], despues["modulo"]) == (45, 40)
    assert [d["referencia"] for d in despues["detalle"]] == [""]


def test_cuentas_por_pagar_que_cuadran_no_traen_detalle():
    cuenta = CuentasPagar.objects.create(
        proveedor=_tercero(Proveedor, "800222333", "Proveedor Uno"),
        numero_factura="FC-1",
        fecha_emision=date(2026, 2, 1),
        fecha_vencimiento=date(2026, 3, 1),
        valor_total=D("80"),
        valor_pagado=D("30"),
    )
    PagoProveedor.objects.create(cuenta_pagar=cuenta, fecha=date(2026, 2, 10), monto=D("30"))
    _asiento(date(2026, 2, 1), [("519505", 80, 0, ""), ("220505", 0, 80, "800222333")])
    _asiento(date(2026, 2, 10), [("220505", 30, 0, "800222333"), ("111005", 0, 30, "")])
    _asiento(
        date(2026, 2, 11), [("519505", 7, 0, ""), ("236540", 0, 7, "")]
    )  # retencion: no es CxP

    partida = _partida(CORTE, "cuentas_por_pagar")

    assert (partida["libro"], partida["modulo"], partida["cuadra"]) == (50, 50, True)
    assert partida["detalle"] == []


def test_bancos_solo_se_compara_al_fin_de_un_mes_con_extracto():
    _asiento(date(2026, 3, 1), [("111005", 500, 0, ""), ("310505", 0, 500, "")])
    sin_extracto = _partida(CORTE, "bancos")
    assert sin_extracto["libro"] == 500 and sin_extracto["modulo"] is None
    assert sin_extracto["cuadra"] is None and "No hay extracto" in sin_extracto["nota"]
    cuenta = CuentaBancaria.objects.create(nombre="Principal", banco="BANCOLOMBIA", numero="1")
    ExtractoBancario.objects.create(cuenta=cuenta, anio=2026, mes=3, saldo_final=D("450"))
    assert "último día" in _partida(date(2026, 3, 15), "bancos")["nota"]
    comparado = _partida(CORTE, "bancos")
    assert (comparado["modulo"], comparado["diferencia"]) == (450, 50)
    assert "diferencia 50.00" in comparado["nota"]


def test_activos_y_depreciacion_vienen_del_auxiliar():
    _asiento(date(2026, 1, 5), [("152405", 300, 0, ""), ("310505", 0, 300, "")])
    activos = _partida(CORTE, "activos_fijos")
    assert (activos["libro"], activos["modulo"], activos["diferencia"]) == (300, 0, 300)
    assert [d["referencia"] for d in activos["detalle"]] == ["152405"]
    assert _partida(CORTE, "depreciacion")["cuadra"] is True


def test_la_api_exige_el_corte(api_admin):
    url = "/api/v1/contabilidad/asientos-contables/reporte-conciliaciones/"
    assert api_admin.get(url).status_code == 400
    respuesta = api_admin.get(url, {"corte": "2026-03-31"})
    assert respuesta.status_code == 200
    claves = [p["clave"] for p in respuesta.json()["partidas"]]
    assert claves == ["bancos", "cartera", "cuentas_por_pagar", "activos_fijos", "depreciacion"]
