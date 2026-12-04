"""Conciliaciones internas (plan post-auditoria, Fase 11): el saldo de cada modulo contra el mayor al corte."""

import itertools
from datetime import UTC, date, datetime
from decimal import Decimal as D
from uuid import uuid4

import pytest

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    TransaccionBancaria,
)
from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.contabilidad.models import AsientoContable, MovimientoContable, Retencion
from apps.contabilidad.services.conciliaciones_service import conciliaciones
from apps.empleados.models import Devengo, PeriodoNomina
from apps.empleados.tests.test_lote5_anular_pagada import _devengo
from apps.facturas.models import Factura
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


def _aplicar(transaccion, tipo, referencia, monto):
    MovimientoBancarioAplicacion.objects.create(
        transaccion=transaccion,
        tipo_referencia=tipo,
        referencia_uuid=referencia,
        monto_aplicado=D(monto),
        fecha_aplicacion=transaccion.fecha,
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


def test_cuentas_por_pagar_se_comparan_netas_de_retenciones():
    factura = _factura_compra("RC-1", date(2026, 2, 1))
    _retencion(factura, 25)  # el libro causa 975 al proveedor y 25 a retenciones por pagar
    CuentasPagar.objects.create(
        proveedor=_tercero(Proveedor, "900700700", "Proveedor Retenido"),
        numero_factura="RC-1",
        factura_uuid=factura.uuid,
        fecha_emision=date(2026, 2, 1),
        fecha_vencimiento=date(2026, 3, 1),
        valor_total=D("1000"),
    )
    _asiento(
        date(2026, 2, 1),
        [("519595", 1000, 0, ""), ("233595", 0, 975, "900700700"), ("236540", 0, 25, "")],
    )

    partida = _partida(CORTE, "cuentas_por_pagar")

    assert (partida["libro"], partida["modulo"], partida["cuadra"]) == (975, 975, True)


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


def _con_origen(fecha, lineas, app, modelo, pk):
    _asiento(fecha, lineas)
    ultimo = AsientoContable.objects.latest("id")
    AsientoContable.objects.filter(id=ultimo.id).update(
        documento_origen_app=app, documento_origen_modelo=modelo, documento_origen_id=pk
    )


def test_la_nomina_por_pagar_es_la_aprobada_sin_pagar_al_corte():
    pagada = _devengo("PAGADO")
    pagada.periodo = PeriodoNomina.objects.create(
        periodo_mes="2026-01",
        fecha_inicio=date(2026, 1, 1),
        fecha_fin=date(2026, 1, 31),
        fecha_pago=date(2026, 1, 20),
        fecha_pago_real=date(2026, 4, 2),
        estado="PAGADO",
    )
    pagada.save()
    sin_aprobar = Devengo.objects.create(
        empleado=pagada.empleado,
        contrato=pagada.contrato,
        periodo_mes="2026-02",
        fecha_pago=date(2026, 2, 20),
        salario_base=D("10"),
        salud_empleado=D("0"),
        pension_empleado=D("0"),
        neto_pagar=D("10"),
        estado_pago="PENDIENTE",
    )
    neto = pagada.neto_pagar
    _con_origen(
        date(2026, 1, 20),
        [("510506", neto, 0, ""), ("250505", 0, neto, "")],
        "empleados",
        "Devengo",
        pagada.id,
    )

    # Al corte aun no se habia pagado (el pago real es de abril).
    antes = _partida(CORTE, "nomina")
    assert (antes["libro"], antes["modulo"], antes["cuadra"]) == (neto, neto, True)

    _con_origen(
        date(2026, 4, 2),
        [("250505", neto, 0, ""), ("111005", 0, neto, "")],
        "empleados",
        "PeriodoNomina",
        pagada.periodo_id,
    )
    pagado = _partida(date(2026, 4, 30), "nomina")
    assert (pagado["libro"], pagado["modulo"], pagado["detalle"]) == (0, 0, [])

    _asiento(date(2026, 3, 5), [("510506", 7, 0, ""), ("250505", 0, 7, "")])
    con_manual = _partida(CORTE, "nomina")
    assert [(d["nombre"], d["diferencia"]) for d in con_manual["detalle"]] == [
        ("Asientos sin documento de origen", 7)
    ]
    assert sin_aprobar.neto_pagar == 10  # una nomina sin aprobar no es deuda


def _factura_compra(numero, emision):
    return Factura.objects.create(
        numero=numero,
        consecutivo=next(_contador),
        naturaleza="COMPRA",
        fecha_emision=datetime(emision.year, emision.month, emision.day, 12, tzinfo=UTC),
        emisor_nit="900700700",
        emisor_razon_social="Proveedor Retenido",
        receptor_nit="901000000",
        receptor_razon_social="Empresa",
        subtotal=D("1000"),
        total=D("1000"),
    )


def _retencion(factura, monto, tipo="RETEFUENTE", **campos):
    return Retencion.objects.create(
        tipo=tipo,
        porcentaje=D("2.5"),
        base=D("1000"),
        monto=D(monto),
        naturaleza="COMPRA",
        documento_origen_app="facturas",
        documento_origen_modelo="Factura",
        documento_origen_id=factura.id,
        **campos,
    )


def test_las_retenciones_se_comparan_por_documento():
    contabilizada = _factura_compra("R-1", date(2026, 2, 1))
    _retencion(contabilizada, 25)
    _retencion(contabilizada, 99, "RETEICA", reversada=True)  # anulada: nunca existio
    sin_asiento = _factura_compra("R-2", date(2026, 2, 2))
    _retencion(sin_asiento, 11)
    _retencion(_factura_compra("R-VIEJA", date(2025, 6, 1)), 500)  # ya esta en la apertura
    _retencion(_factura_compra("R-ABRIL", date(2026, 4, 1)), 600)  # despues del corte
    _con_origen(
        date(2026, 2, 1),
        [("519595", 25, 0, ""), ("236540", 0, 25, "")],
        "facturas",
        "Factura",
        contabilizada.id,
    )

    partida = _partida(CORTE, "retenciones_por_pagar")

    assert (partida["libro"], partida["modulo"], partida["diferencia"]) == (25, 36, -11)
    assert [(d["referencia"], d["nombre"], d["diferencia"]) for d in partida["detalle"]] == [
        ("R-2", "Proveedor Retenido", -11)
    ]


def test_el_ajuste_de_una_retencion_posterior_cuenta_en_su_factura():
    factura = _factura_compra("R-3", date(2026, 2, 3))
    retencion = _retencion(factura, 8)
    _con_origen(
        date(2026, 3, 1),
        [("519595", 8, 0, ""), ("236540", 0, 8, "")],
        "contabilidad",
        "Retencion",
        retencion.id,
    )
    assert _partida(CORTE, "retenciones_por_pagar")["cuadra"] is True


def test_seguridad_social_y_prestaciones_se_listan_sin_comparar():
    _asiento(date(2026, 2, 1), [("510570", 40, 0, ""), ("237005", 0, 40, "")])
    _asiento(date(2026, 2, 2), [("510530", 30, 0, ""), ("251005", 0, 30, "")])

    partida = _partida(CORTE, "seguridad_social_prestaciones")

    assert (partida["libro"], partida["modulo"], partida["cuadra"]) == (70, None, None)
    assert [(d["referencia"], d["libro"]) for d in partida["detalle"]] == [
        ("237005", 40),
        ("251005", 30),
    ]


def test_la_api_exige_el_corte(api_admin):
    url = "/api/v1/contabilidad/asientos-contables/reporte-conciliaciones/"
    assert api_admin.get(url).status_code == 400
    respuesta = api_admin.get(url, {"corte": "2026-03-31"})
    assert respuesta.status_code == 200
    claves = [p["clave"] for p in respuesta.json()["partidas"]]
    assert claves == [
        "bancos",
        "cartera",
        "cuentas_por_pagar",
        "activos_fijos",
        "depreciacion",
        "nomina",
        "retenciones_por_pagar",
        "retenciones_a_favor",
        "seguridad_social_prestaciones",
    ]


def _extracto(saldo_inicial, saldo_final, movimientos, mes=3, numero="1"):
    cuenta, _ = CuentaBancaria.objects.get_or_create(
        numero=numero, defaults={"nombre": f"Cuenta {numero}", "banco": "BANCOLOMBIA"}
    )
    extracto = ExtractoBancario.objects.create(
        cuenta=cuenta,
        anio=2026,
        mes=mes,
        saldo_inicial=D(saldo_inicial),
        saldo_final=D(saldo_final),
    )
    return [
        TransaccionBancaria.objects.create(
            extracto=extracto,
            fecha=date(2026, mes, dia),
            descripcion=nombre,
            valor=D(valor),
            saldo=0,
        )
        for dia, nombre, valor in movimientos
    ]


def _banco(fecha, valor, descripcion="conciliacion", origen=None):
    """Asiento que mueve el banco en `valor` (negativo = sale plata)."""
    debe, haber = (valor, 0) if valor > 0 else (0, -valor)
    _asiento(fecha, [("111005", debe, haber, ""), ("519505", haber, debe, "")])
    ultimo = AsientoContable.objects.latest("id")
    cambios = {"descripcion": descripcion}
    if origen:
        campos = ("documento_origen_app", "documento_origen_modelo", "documento_origen_id")
        cambios.update(zip(campos, origen, strict=True))
    AsientoContable.objects.filter(id=ultimo.id).update(**cambios)


def _partidas_banco(corte=CORTE):
    partida = _partida(corte, "bancos")
    assert sum(d["diferencia"] for d in partida["detalle"]) == (partida["diferencia"] or 0)
    return {d["nombre"]: d["diferencia"] for d in partida["detalle"]}


def test_las_partidas_de_bancos_suman_la_diferencia():
    # El saldo inicial del extracto es 1.000 y el libro traia 990.
    _banco(date(2025, 12, 31), 990, "Saldos iniciales")
    _extracto("1000", "5710", [(2, "ABONO", "5000"), (5, "CUOTA", "-290")])
    _banco(date(2026, 3, 2), 5000, "Cobro registrado")
    _banco(date(2026, 3, 9), -4000, "Pago que el banco no muestra")

    partidas = _partidas_banco()

    assert sorted(partidas.values()) == [-4000, -10, 290]
    nombres = " | ".join(partidas)
    assert "anterior al primer extracto" in nombres
    assert "sin movimiento en el extracto: Pago que el banco no muestra" in nombres
    assert "sin asiento: CUOTA" in nombres
    assert "Cobro registrado" not in nombres


def test_la_referencia_del_asiento_solo_enlaza_el_movimiento_de_su_fecha():
    uno, dos = _extracto("0", "-3000", [(4, "SALIDA UNO", "-2000"), (6, "SALIDA DOS", "-1000")])
    _banco(date(2026, 3, 4), -1500, f"TX-{uno.id} parte pagada")
    _banco(date(2026, 3, 20), -700, f"TX-{dos.id} otra fecha")

    partidas = _partidas_banco()

    enlazada = next(n for n in partidas if n.startswith("Relacionados"))
    assert "(1 asiento(s), 1 movimiento(s))" in enlazada and partidas[enlazada] == 500
    assert sorted(partidas.values()) == [-700, 500, 1000]


def test_el_origen_del_asiento_enlaza_el_movimiento():
    (tx,) = _extracto("0", "-2000", [(4, "SALIDA", "-2000")])
    origen = ("bancos", "TransaccionBancaria", tx.id)
    _banco(date(2026, 3, 10), -2000, "Registrado otro dia", origen)

    assert _partidas_banco() == {}


def test_un_movimiento_que_paga_dos_facturas_queda_emparejado():
    (tx,) = _extracto("0", "3000", [(4, "ABONO DOS FACTURAS", "3000")])
    cliente = _tercero(Cliente, "900111222", "Cliente Uno")
    for numero, valor in (("FV-1", 1000), ("FV-2", 2000)):
        cartera = Cartera.objects.create(
            cliente=cliente,
            numero_factura=numero,
            factura_uuid=uuid4(),
            fecha_emision=date(2026, 3, 1),
            fecha_vencimiento=date(2026, 4, 1),
            valor_total=D(valor),
        )
        pago = PagoCliente.objects.create(cartera=cartera, fecha=tx.fecha, monto=D(valor))
        _aplicar(tx, "FACTURA_VENTA", cartera.factura_uuid, valor)
        _banco(tx.fecha, valor, numero, ("clientes", "PagoCliente", pago.id))

    assert _partidas_banco() == {}


def test_la_nomina_aplicada_en_parte_se_muestra_junta():
    (tx,) = _extracto("0", "-1500", [(15, "TRANSFERENCIA", "-1500")])
    devengo = _devengo("PAGADO")
    devengo.periodo = PeriodoNomina.objects.create(
        periodo_mes="2026-03",
        fecha_inicio=date(2026, 3, 1),
        fecha_fin=date(2026, 3, 15),
        fecha_pago=date(2026, 3, 15),
        estado="PAGADO",
    )
    devengo.save()
    _aplicar(tx, "NOMINA", devengo.uuid, 1500)
    origen = ("empleados", "PeriodoNomina", devengo.periodo_id)
    _banco(date(2026, 3, 16), -4000, "Pago de nomina", origen)

    partidas = _partidas_banco()

    (nombre,) = partidas
    assert nombre.startswith("Relacionados") and partidas[nombre] == -2500


def test_los_movimientos_pequenos_se_suman_y_la_cuenta_sin_extracto_se_nombra():
    _extracto("0", "12", [(1, "INTERESES", "5"), (2, "INTERESES", "7")])
    _extracto("800", "800", [], mes=2, numero="2")

    partidas = _partidas_banco()

    agrupada = next(n for n in partidas if "2 movimientos de menos de 1,000" in n)
    assert partidas[agrupada] == -12
    assert partidas["Falta el extracto de 03/2026: Cuenta 2"] == 800


def _sugerencias(corte=CORTE):
    _partidas_banco(corte)
    return _partida(corte, "bancos")["sugerencias"]


def test_sugiere_la_pareja_del_mismo_valor_sin_conciliarla():
    _extracto("0", "-5000", [(20, "TRANSFERENCIA", "-5000")])
    _banco(date(2026, 3, 8), D("-4999.60"), "Pago registrado antes")

    (pareja,) = _sugerencias()

    assert (pareja["dias"], pareja["alternativas"]) == (12, 0)
    assert (pareja["libro"], pareja["extracto"]) == (D("-4999.60"), -5000)
    assert pareja["descripcion_extracto"] == "TRANSFERENCIA"
    assert len(_partidas_banco()) == 2


def test_entre_varias_opciones_sugiere_la_mas_cercana_y_lo_dice():
    _extracto("0", "-3000", [(20, "TRANSFERENCIA", "-3000")])
    _banco(date(2026, 3, 2), -3000, "Lejano")
    _banco(date(2026, 3, 18), -3000, "Cercano")

    (pareja,) = _sugerencias()

    assert (pareja["descripcion_libro"], pareja["alternativas"]) == ("Cercano", 1)


def test_no_sugiere_valores_lejanos_de_signo_contrario_ni_menores():
    _extracto("0", "0", [(2, "VIEJO", "-7000")], mes=2)
    _extracto("0", "0", [(5, "ENTRADA", "8000"), (6, "OTRO VALOR", "-9002"), (7, "CHICO", "-500")])
    _banco(date(2026, 3, 20), -7000, "A mas de un mes")
    _banco(date(2026, 3, 5), -8000, "Signo contrario")
    _banco(date(2026, 3, 6), -9000, "Dos pesos de diferencia")
    _banco(date(2026, 3, 8), -500, "Menor")

    assert _sugerencias() == []


def test_cada_partida_con_asiento_lleva_como_abrirlo():
    _extracto("0", "-290", [(5, "CUOTA", "-290")])
    _banco(date(2026, 3, 9), -4000, "Pago que el banco no muestra")

    partida = _partida(CORTE, "bancos")

    asiento = AsientoContable.objects.get(descripcion="Pago que el banco no muestra")
    uuids = {d["nombre"].split(":")[0]: d["asiento_uuid"] for d in partida["detalle"]}
    assert uuids["En el libro y sin movimiento en el extracto"] == str(asiento.uuid)
    assert uuids["En el extracto y sin asiento"] is None


def test_las_relacionadas_y_las_parejas_sugeridas_tambien_llevan_el_asiento():
    uno, _ = _extracto("0", "-3700", [(4, "SALIDA UNO", "-2000"), (6, "SALIDA DOS", "-1700")])
    _banco(date(2026, 3, 4), -1500, f"TX-{uno.id} parte pagada")
    _banco(date(2026, 3, 20), -1700, "Registrado otro dia")

    partida = _partida(CORTE, "bancos")

    enlazada = next(d for d in partida["detalle"] if d["nombre"].startswith("Relacionados"))
    parte = AsientoContable.objects.get(descripcion=f"TX-{uno.id} parte pagada")
    assert enlazada["asiento_uuid"] == str(parte.uuid)
    (pareja,) = _partida(CORTE, "bancos")["sugerencias"]
    otro = AsientoContable.objects.get(descripcion="Registrado otro dia")
    assert pareja["asiento_uuid"] == str(otro.uuid)
