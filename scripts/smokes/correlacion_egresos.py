"""
Correlacion de egresos por la API (Entrega 2 del plan de CxP):

    debito del extracto + factura de compra con saldo igual -> ejecutar (dry_run y proponer) -> bandeja ->
    confirmar -> aplicar (abona la CxP con la fecha del movimiento) -> no se aplica dos veces ->
    reversar la aplicacion en Bancos (reverso enlazado, factura liberada) -> permisos por rol.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\correlacion_egresos.py

Todo lo creado lleva EGRSMK (cuenta, numero de factura) y se borra por ORM al final. El motor mira TODOS los
debitos sin aplicar de la BD: el smoke solo valida lo propio (su transaccion) y no confirma nada ajeno.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from django.apps import apps

TAG = "EGRSMK"
BAN = "/api/v1/bancos/"
EGR = BAN + "correlacion-egresos/"
HOY = dt.date.today()
CERO = "00000000-0000-0000-0000-000000000000"
VALOR = Decimal("1234567.89")  # improbable en datos reales: la explicacion debe ser unica


def _m(label):
    return apps.get_model(label)._default_manager


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def _limpiar():
    consultas = [
        lambda: _m("bancos.MovimientoBancarioAplicacion").filter(
            transaccion__extracto__cuenta__nombre__startswith=TAG
        ),
        lambda: _m("bancos.PropuestaPagoProveedor").filter(
            transaccion__extracto__cuenta__nombre__startswith=TAG
        ),
        lambda: _m("bancos.SincronizacionBancaria").filter(motivo__startswith=TAG),
        lambda: _m("bancos.TransaccionBancaria").filter(extracto__cuenta__nombre__startswith=TAG),
        lambda: _m("bancos.ExtractoBancario").filter(cuenta__nombre__startswith=TAG),
        lambda: _m("bancos.CuentaBancaria").filter(nombre__startswith=TAG),
        lambda: _m("proveedores.PagoProveedor").filter(
            cuenta_pagar__numero_factura__startswith=TAG, reversa_de__isnull=False
        ),
        lambda: _m("proveedores.PagoProveedor").filter(
            cuenta_pagar__numero_factura__startswith=TAG
        ),
        lambda: _m("proveedores.CuentasPagar").filter(numero_factura__startswith=TAG),
        lambda: _m("facturas.Factura").filter(numero__startswith=TAG),
        lambda: _m("proveedores.Proveedor").filter(razon_social__startswith=TAG),
    ]
    for _ in range(4):
        pendientes = []
        for consulta in consultas:
            try:
                consulta().delete()
            except Exception as exc:  # noqa: BLE001 - PROTECT: reintento en otra vuelta
                pendientes.append((consulta, exc))
        if not pendientes:
            return
        consultas = [c for c, _exc in pendientes]
    for _c, exc in pendientes:
        print(f"   limpieza incompleta: {exc}")


def run(ctx):
    ctx.cleanup(_limpiar)
    _limpiar()
    chk, api = ctx.check, ctx.api
    admin, visor, operador = ctx.admin, ctx.visor, ctx.operador

    cuenta = _m("bancos.CuentaBancaria").create(
        nombre=f"{TAG} cuenta", banco="BANCO SMOKE", tipo="AHORROS", numero=f"{TAG}-1"
    )
    extracto = _m("bancos.ExtractoBancario").create(
        cuenta=cuenta, mes=HOY.month, anio=HOY.year, saldo_inicial=0, saldo_final=0
    )
    fecha_mov = HOY if HOY.year > 2025 else dt.date(2026, 1, 15)
    tx = _m("bancos.TransaccionBancaria").create(
        extracto=extracto,
        fecha=fecha_mov,
        descripcion="TRANSFERENCIA VIRTUAL",
        valor=-VALOR,
        saldo=0,
    )
    factura = _m("facturas.Factura").create(
        numero=f"{TAG}-F1",
        consecutivo=1,
        naturaleza="COMPRA",
        estado="ACEPTADA",
        fecha_emision=dt.datetime.combine(fecha_mov, dt.time(), tzinfo=dt.UTC)
        - dt.timedelta(days=5),
        emisor_nit="963888001",
        emisor_razon_social=f"{TAG} Proveedor",
        receptor_nit="800000001",
        receptor_razon_social="Receptor",
        subtotal=VALOR,
        total=VALOR,
    )

    # ------------------------------------------------------------------ permisos y validaciones
    chk("anonimo -> 401", api("POST", EGR + "ejecutar/", None, json={}).status_code == 401)
    chk("VISOR ejecutar -> 403", api("POST", EGR + "ejecutar/", visor, json={}).status_code == 403)
    chk(
        "modo invalido -> 422",
        api("POST", EGR + "ejecutar/", admin, json={"modo": "aplicar"}).status_code == 422,
    )
    chk("VISOR lista -> 200", api("GET", EGR + "propuestas/", visor).status_code == 200)
    chk("propuesta 404", api("GET", f"{EGR}propuestas/{CERO}/", admin).status_code == 404)
    r = api("GET", f"{EGR}propuestas/zz/", admin)
    chk("uuid basura: sin 5xx", r.status_code < 500, f"{r.status_code}")

    # ------------------------------------------------------------------ motor
    r = api("POST", EGR + "ejecutar/", operador, json={"modo": "dry_run"})
    chk("dry_run -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    chk(
        "dry_run no guarda propuestas",
        not _m("bancos.PropuestaPagoProveedor").filter(transaccion=tx).exists(),
    )
    r = api("POST", EGR + "ejecutar/", operador, json={"modo": "proponer"})
    chk("proponer -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    p = _m("bancos.PropuestaPagoProveedor").filter(transaccion=tx).first()
    chk(
        "el debito propio queda propuesto (valor unico)",
        p is not None and p.resultado == "VALOR_UNICO",
    )
    if p is None:
        return
    uuid = str(p.uuid)
    n1 = _m("bancos.PropuestaPagoProveedor").filter(transaccion=tx).count()
    api("POST", EGR + "ejecutar/", operador, json={"modo": "proponer"})
    chk(
        "proponer de nuevo no duplica",
        _m("bancos.PropuestaPagoProveedor").filter(transaccion=tx).count() == n1,
    )

    # ------------------------------------------------------------------ revision y aplicacion
    chk(
        "VISOR confirmar -> 403",
        api("POST", f"{EGR}propuestas/{uuid}/confirmar/", visor, json={}).status_code == 403,
    )
    chk(
        "aplicar sin confirmar -> 409",
        api("POST", f"{EGR}propuestas/{uuid}/aplicar/", admin, json={}).status_code == 409,
    )
    r = api("POST", f"{EGR}propuestas/{uuid}/confirmar/", operador, json={})
    chk("OPERADOR confirmar -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    chk(
        "OPERADOR aplicar -> 403 (D-P2: pagar a un proveedor lo aplica un ADMIN)",
        api("POST", f"{EGR}propuestas/{uuid}/aplicar/", operador, json={}).status_code == 403,
    )
    r = api("POST", f"{EGR}propuestas/{uuid}/aplicar/", admin, json={})
    chk(
        "aplicar -> 200 APLICADA",
        r.status_code == 200 and _json(r).get("estado_aplicacion") == "APLICADA",
        f"{r.status_code} {r.text[:200]}",
    )
    chk(
        "aplicar dos veces -> 409",
        api("POST", f"{EGR}propuestas/{uuid}/aplicar/", admin, json={}).status_code == 409,
    )
    factura.refresh_from_db()
    chk("la factura queda pagada", factura.saldo == 0 and factura.estado_pago == "PAGADA")
    pago = (
        _m("proveedores.PagoProveedor")
        .filter(cuenta_pagar__numero_factura=factura.numero, monto__gt=0)
        .first()
    )
    chk(
        "el pago es BANCOS con la fecha del movimiento",
        pago is not None and pago.origen == "BANCOS" and pago.fecha == tx.fecha,
        f"{getattr(pago, 'origen', None)} {getattr(pago, 'fecha', None)}",
    )
    r = api("GET", f"{EGR}propuestas/{uuid}/", visor)
    chk(
        "detalle con historial (proponer, confirmar, aplicar)",
        r.status_code == 200 and len(_json(r).get("historial", [])) == 3,
        f"{r.status_code}",
    )
    r = api("POST", f"{EGR}propuestas/{uuid}/revertir/", admin, json={"motivo": "prueba de smoke"})
    chk("revertir con aplicaciones -> 4xx", 400 <= r.status_code < 500, f"{r.status_code}")

    # ------------------------------------------------------------------ reverso desde Bancos
    ap = _m("bancos.MovimientoBancarioAplicacion").filter(transaccion=tx).first()
    r = api("DELETE", f"{BAN}aplicaciones/{ap.uuid}/", admin)
    chk("quitar la aplicacion -> 204", r.status_code == 204, f"{r.status_code} {r.text[:150]}")
    factura.refresh_from_db()
    chk("la factura vuelve a tener saldo", factura.saldo == VALOR)
    original = (
        _m("proveedores.PagoProveedor")
        .filter(cuenta_pagar__numero_factura=factura.numero, monto__gt=0)
        .first()
    )
    reverso = (
        _m("proveedores.PagoProveedor")
        .filter(cuenta_pagar__numero_factura=factura.numero, monto__lt=0)
        .first()
    )
    chk(
        "reverso enlazado y original REVERSADO",
        original is not None
        and reverso is not None
        and original.estado == "REVERSADO"
        and reverso.reversa_de_id == original.pk,
    )
