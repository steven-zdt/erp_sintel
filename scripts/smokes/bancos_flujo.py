"""
CRUD y flujo secuencial de Bancos por la API:

    cuenta (alta con validaciones, duplicado, desactivar/activar, borrado) -> extracto (alta,
    duplicado, archivo CSV) -> procesar (balance, reproceso) -> transacciones (filtros, busquedas)
    -> conciliar -> aplicaciones (split, sobreaplicacion, naturaleza) -> asignar-pago -> exportar
    -> borrado.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\bancos_flujo.py

Todo lo creado lleva BNKSMK en el nombre/numero y se borra por ORM al final.
"""

from __future__ import annotations

import datetime as dt

from django.apps import apps

TAG = "BNKSMK"
BAN = "/api/v1/bancos/"
CUENTAS = BAN + "cuentas/"
EXTRACTOS = BAN + "extractos/"
TXS = BAN + "transacciones/"
APLIC = BAN + "aplicaciones/"
HOY = dt.date.today()
CERO = "00000000-0000-0000-0000-000000000000"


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
        lambda: _m("bancos.TransaccionBancaria").filter(extracto__cuenta__nombre__startswith=TAG),
        lambda: _m("bancos.ExtractoBancario").filter(cuenta__nombre__startswith=TAG),
        lambda: _m("bancos.CuentaBancaria").filter(nombre__startswith=TAG),
        # El detalle de pagos (Cartera/CxP) protege su factura: primero los reversos, luego los pagos.
        lambda: _m("clientes.PagoCliente").filter(
            cartera__numero_factura__startswith=TAG, reversa_de__isnull=False
        ),
        lambda: _m("clientes.PagoCliente").filter(cartera__numero_factura__startswith=TAG),
        lambda: _m("proveedores.PagoProveedor").filter(
            cuenta_pagar__numero_factura__startswith=TAG, reversa_de__isnull=False
        ),
        lambda: _m("proveedores.PagoProveedor").filter(
            cuenta_pagar__numero_factura__startswith=TAG
        ),
        lambda: _m("clientes.Cartera").filter(numero_factura__startswith=TAG),
        lambda: _m("proveedores.CuentasPagar").filter(numero_factura__startswith=TAG),
        lambda: _m("facturas.Factura").filter(numero__startswith=TAG),
        lambda: _m("clientes.Cliente").filter(razon_social__startswith=TAG),
        # La factura de compra de prueba deja creado su emisor como proveedor.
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


def _csv(filas, nombre="mov.csv"):
    cuerpo = "FECHA;DESCRIPCION;VALOR;SALDO\n" + "".join(filas)
    return {"archivo_s3": (nombre, cuerpo.encode("utf-8-sig"), "text/csv")}


def run(ctx):
    ctx.cleanup(_limpiar)
    _limpiar()

    api = ctx.api
    chk = ctx.check
    admin, visor = ctx.admin, ctx.visor
    Factura = _m("facturas.Factura")

    # ------------------------------------------------------------------ cuentas
    chk("anonimo cuentas -> 401", api("GET", CUENTAS).status_code == 401)
    chk("VISOR lista cuentas -> 200", api("GET", CUENTAS, visor).status_code == 200)
    cuerpo = {"nombre": f"{TAG} Principal", "banco": "BANCOLOMBIA", "tipo": "AHORROS"}
    chk(
        "VISOR crear cuenta -> 403",
        api("POST", CUENTAS, visor, json={**cuerpo, "numero": f"{TAG}-1"}).status_code == 403,
    )
    for etiqueta, malo in (
        ("sin numero", {"numero": ""}),
        ("sin nombre", {"nombre": "", "numero": f"{TAG}-x"}),
        ("nombre lista", {"nombre": ["a"], "numero": f"{TAG}-x"}),
        ("numero largo", {"numero": "9" * 80}),
        ("numero no texto", {"numero": {"a": 1}}),
    ):
        r = api("POST", CUENTAS, admin, json={**cuerpo, **malo})
        chk(
            f"cuenta {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    r = api("POST", CUENTAS, admin, json={**cuerpo, "numero": f"{TAG}-1"})
    chk("crear cuenta -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    cta = _json(r)
    cta_uuid = cta.get("uuid")
    chk("cuenta nace activa", cta.get("activo") is True)
    r = api("POST", CUENTAS, admin, json={**cuerpo, "nombre": f"{TAG} Dup", "numero": f"{TAG}-1"})
    chk("cuenta con numero duplicado -> 4xx", 400 <= r.status_code < 500, f"{r.status_code}")
    r = api("POST", CUENTAS, admin, json={**cuerpo, "nombre": f"{TAG} Dos", "numero": f"{TAG}-2"})
    cta2_uuid = _json(r).get("uuid")
    chk("segunda cuenta -> 201", r.status_code == 201)

    # editar
    r = api("PATCH", f"{CUENTAS}{cta_uuid}/", admin, json={"nombre": f"{TAG} Renombrada"})
    chk(
        "PATCH nombre -> 200",
        r.status_code == 200 and _json(r).get("nombre") == f"{TAG} Renombrada",
    )
    chk("PATCH no altera numero", _json(r).get("numero") == f"{TAG}-1")
    r = api("PATCH", f"{CUENTAS}{cta_uuid}/", admin, json={"numero": f"{TAG}-2"})
    chk(
        "PATCH numero duplicado -> 4xx (no se acepta)",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("PATCH", f"{CUENTAS}{cta_uuid}/", admin, json={"activo": False})
    chk(
        "PATCH activo no desactiva",
        _json(api("GET", f"{CUENTAS}{cta_uuid}/", admin)).get("activo") is True,
    )
    chk(
        "VISOR PATCH cuenta -> 403",
        api("PATCH", f"{CUENTAS}{cta_uuid}/", visor, json={}).status_code == 403,
    )
    chk("cuenta 404", api("GET", f"{CUENTAS}{CERO}/", admin).status_code == 404)
    chk("cuenta uuid basura -> 4xx", 400 <= api("GET", f"{CUENTAS}zz/", admin).status_code < 500)
    chk("busqueda ?search", api("GET", CUENTAS + f"?search={TAG}", admin).status_code == 200)
    chk(
        "VISOR DELETE cuenta -> 403",
        api("DELETE", f"{CUENTAS}{cta2_uuid}/", visor).status_code == 403,
    )
    r = api("GET", f"{CUENTAS}{cta2_uuid}/vista-previa-eliminacion/", admin)
    chk(
        "cuenta activa: la vista previa 200 y no borra",
        r.status_code == 200 and _json(api("GET", f"{CUENTAS}{cta2_uuid}/", admin)).get("uuid"),
        f"{r.status_code} {r.text[:150]}",
    )

    # ------------------------------------------------------------------ extractos
    anio = HOY.year
    ext_body = {"cuenta": cta_uuid, "mes": 1, "anio": anio}
    chk("anonimo extractos -> 401", api("GET", EXTRACTOS).status_code == 401)
    chk(
        "VISOR crear extracto -> 403",
        api("POST", EXTRACTOS, visor, json=ext_body).status_code == 403,
    )
    for etiqueta, malo in (
        ("mes 13", {"mes": 13}),
        ("mes 0", {"mes": 0}),
        ("anio 1900", {"anio": 1900}),
        ("cuenta inexistente", {"cuenta": CERO}),
        ("cuenta basura", {"cuenta": "zz"}),
        ("cuenta lista", {"cuenta": ["a"]}),
        ("sin cuenta", {"cuenta": None}),
        ("saldo texto", {"saldo_inicial": "abc"}),
        ("saldo enorme", {"saldo_final": "9" * 30}),
    ):
        r = api("POST", EXTRACTOS, admin, json={**ext_body, **malo})
        chk(
            f"extracto {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    r = api("POST", EXTRACTOS, admin, json={**ext_body, "sede": CERO})
    chk(
        "extracto sede inexistente -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )

    filas = [
        f"05/01/{anio};Saldo base;1.000.000,00;1.000.000,00\n",
        f"06/01/{anio};Pago cliente ACME;500.000,00;1.500.000,00\n",
        f"07/01/{anio};Pago proveedor BETA;-300.000,00;1.200.000,00\n",
    ]
    r = api("POST", EXTRACTOS, admin, data=ext_body, files=_csv(filas))
    chk(
        "crear extracto con CSV (multipart) -> 201",
        r.status_code == 201,
        f"{r.status_code} {r.text[:200]}",
    )
    ext_uuid = _json(r).get("uuid")
    chk("extracto nace sin procesar", _json(r).get("procesado") is False)
    r = api("POST", EXTRACTOS, admin, json=ext_body)
    chk(
        "extracto duplicado (cuenta/mes/anio) -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code}",
    )
    chk(
        "PATCH extracto no permitido -> 405",
        api("PATCH", f"{EXTRACTOS}{ext_uuid}/", admin, json={"mes": 2}).status_code == 405,
    )
    for nombre, ruta in (
        ("lista", EXTRACTOS),
        ("filtro cuenta_uuid", EXTRACTOS + f"?cuenta_uuid={cta_uuid}"),
        ("detalle", f"{EXTRACTOS}{ext_uuid}/"),
    ):
        chk(f"extractos {nombre} -> 200", api("GET", ruta, admin).status_code == 200)
    r = api("GET", EXTRACTOS + "?cuenta_uuid=zz", admin)
    chk("extractos cuenta_uuid basura -> 4xx", 400 <= r.status_code < 500, f"{r.status_code}")
    chk("extracto 404", api("GET", f"{EXTRACTOS}{CERO}/", admin).status_code == 404)

    # procesar
    chk(
        "VISOR procesar -> 403",
        api("POST", f"{EXTRACTOS}{ext_uuid}/procesar/", visor).status_code == 403,
    )
    r = api("POST", EXTRACTOS, admin, json={"cuenta": cta2_uuid, "mes": 2, "anio": anio})
    ext_sin_archivo = _json(r).get("uuid")
    r = api("POST", f"{EXTRACTOS}{ext_sin_archivo}/procesar/", admin)
    chk(
        "procesar sin archivo -> 4xx", 400 <= r.status_code < 500, f"{r.status_code} {r.text[:150]}"
    )
    r = api("POST", f"{EXTRACTOS}{ext_uuid}/procesar/", admin)
    chk("procesar -> 200", r.status_code == 200, f"{r.status_code} {r.text[:250]}")
    chk("importa 3 transacciones", _json(r).get("transacciones_importadas") == 3)
    r = api("POST", f"{EXTRACTOS}{ext_uuid}/procesar/", admin)
    chk(
        "reprocesar sin conciliadas (idempotente) -> 200",
        r.status_code == 200,
        f"{r.status_code} {r.text[:150]}",
    )

    # balance que no cuadra
    mal = [
        f"05/03/{anio};Base;1.000.000,00;1.000.000,00\n",
        f"06/03/{anio};Pago;-300.000,00;999.000,00\n",
    ]
    r = api(
        "POST",
        EXTRACTOS,
        admin,
        data={"cuenta": cta2_uuid, "mes": 3, "anio": anio},
        files=_csv(mal),
    )
    ext_mal = _json(r).get("uuid")
    r = api("POST", f"{EXTRACTOS}{ext_mal}/procesar/", admin)
    chk(
        "procesar con balance roto -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "balance roto no marca procesado",
        _json(api("GET", f"{EXTRACTOS}{ext_mal}/", admin)).get("procesado") is False,
    )
    basura = {"archivo_s3": ("x.csv", b"\xff\xfe\x00basura sin cabecera", "text/csv")}
    r = api(
        "POST", EXTRACTOS, admin, data={"cuenta": cta2_uuid, "mes": 4, "anio": anio}, files=basura
    )
    ext_bas = _json(r).get("uuid")
    r = api("POST", f"{EXTRACTOS}{ext_bas}/procesar/", admin)
    chk(
        "procesar archivo basura -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api(
        "POST",
        EXTRACTOS,
        admin,
        data={"cuenta": cta2_uuid, "mes": 5, "anio": anio},
        files={"archivo_s3": ("x.exe", b"MZ", "application/octet-stream")},
    )
    ext_exe = _json(r).get("uuid")
    if ext_exe:
        r = api("POST", f"{EXTRACTOS}{ext_exe}/procesar/", admin)
        chk(
            "procesar formato no soportado -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    else:
        chk("archivo .exe rechazado al subir", 400 <= r.status_code < 500, f"{r.status_code}")

    # ------------------------------------------------------------------ transacciones
    r = api("GET", TXS + f"?extracto_uuid={ext_uuid}", admin)
    txs = _json(r).get("results", [])
    chk(
        "transacciones del extracto -> 3",
        r.status_code == 200 and len(txs) == 3,
        f"{r.status_code} {len(txs)}",
    )
    ingreso = next(
        (t for t in txs if t["tipo_movimiento"] == "CREDITO" and t["valor"] == "500000.00"), None
    )
    egreso = next((t for t in txs if t["tipo_movimiento"] == "DEBITO"), None)
    base_tx = next((t for t in txs if t["valor"] == "1000000.00"), None)
    chk("hay ingreso, egreso y base", bool(ingreso and egreso and base_tx))
    for nombre, qs in (
        ("tipo DEBITO", "&tipo_movimiento=DEBITO"),
        ("tipo CREDITO", "&tipo_movimiento=CREDITO"),
        ("conciliado=false", "&conciliado=false"),
        ("conciliado=basura", "&conciliado=zz"),
        ("tipo basura", "&tipo_movimiento=zz"),
        ("search", "&search=Pago"),
        ("orden", "&ordering=-valor"),
    ):
        chk(
            f"transacciones {nombre} -> 200",
            api("GET", TXS + f"?extracto_uuid={ext_uuid}{qs}", admin).status_code == 200,
        )
    r = api("GET", TXS + "?extracto_uuid=zz", admin)
    chk("transacciones extracto_uuid basura -> 4xx", 400 <= r.status_code < 500, f"{r.status_code}")
    chk("tx POST generico -> 405", api("POST", TXS, admin, json={}).status_code == 405)
    chk(
        "VISOR tx DELETE -> 403",
        api("DELETE", f"{TXS}{ingreso['uuid']}/", visor).status_code == 403,
    )
    r = api("GET", f"{TXS}{ingreso['uuid']}/vista-previa-eliminacion/", admin)
    chk(
        "movimiento: la vista previa 200 y no borra",
        r.status_code == 200 and _json(api("GET", f"{TXS}{ingreso['uuid']}/", admin)).get("uuid"),
        f"{r.status_code} {r.text[:150]}",
    )

    # busquedas
    for ruta in ("search-facturas/", "search-proveedores/", "search-clientes/"):
        chk(f"{ruta} -> 200", api("GET", TXS + ruta + "?q=a", admin).status_code == 200)
        for etiqueta, qs in (
            ("page_size texto", "?page_size=abc"),
            ("page_size negativo", "?page_size=-5"),
            ("page_size 0", "?page_size=0"),
        ):
            r = api("GET", TXS + ruta + qs, admin)
            chk(f"{ruta} {etiqueta} -> sin 5xx", r.status_code < 500, f"{r.status_code}")
    chk(
        "search-facturas naturaleza basura",
        api("GET", TXS + "search-facturas/?naturaleza=zz", admin).status_code == 200,
    )

    # ------------------------------------------------------------------ conciliar
    def _factura(n, naturaleza, total=1000000, fecha=HOY, estado="ACEPTADA"):
        return Factura.create(
            numero=f"{TAG}-F{n}",
            prefijo="BN",
            consecutivo=n,
            tipo="FE",
            naturaleza=naturaleza,
            estado=estado,
            fecha_emision=fecha,
            emisor_nit="900123456" if naturaleza == "VENTA" else "800700600",
            emisor_razon_social=f"{TAG} emisor",
            receptor_nit="96400001" if naturaleza == "VENTA" else "900123456",
            receptor_razon_social=f"{TAG} receptor",
            subtotal=total,
            impuestos=0,
            total=total,
            cufe=f"{TAG}cufe{n}xxxxxxxx",
        )

    cli = _m("clientes.Cliente").create(
        razon_social=f"{TAG} cliente", tipo_documento="CC", numero_documento="96400001", activo=True
    )
    fv = _factura(1, "VENTA", 800000)
    Factura.filter(pk=fv.pk).update(cliente_uuid=cli.uuid)
    fc = _factura(2, "COMPRA", 400000)
    f_futura = _factura(3, "VENTA", 100000, fecha=dt.date(anio + 1, 12, 1))

    CONC = f"{TXS}{ingreso['uuid']}/conciliar/"
    chk(
        "VISOR conciliar -> 403",
        api("PATCH", CONC, visor, json={"notas_conciliacion": "x"}).status_code == 403,
    )
    for etiqueta, malo in (
        ("factura_uuid basura", {"factura_uuid": "zz"}),
        ("proveedor_uuid basura", {"proveedor_uuid": "zz"}),
        ("cliente_uuid lista", {"cliente_uuid": ["a"]}),
        ("conciliado texto", {"conciliado": "quiza"}),
        ("notas objeto", {"notas_conciliacion": {"a": 1}}),
    ):
        r = api("PATCH", CONC, admin, json=malo)
        chk(
            f"conciliar {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    r = api("PATCH", CONC, admin, json={"factura_uuid": str(f_futura.uuid)})
    chk(
        "conciliar con factura posterior al pago -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("PATCH", CONC, admin, json={"notas_conciliacion": "revisado"})
    chk("conciliar solo notas -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    chk("notas sin vinculo no concilian", _json(r).get("conciliado") is False)
    r = api("PATCH", CONC, admin, json={"cliente_uuid": CERO})
    chk(
        "conciliar con cliente inexistente: sin 5xx",
        r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    api("PATCH", CONC, admin, json={"cliente_uuid": None, "conciliado": False})
    r = api("GET", f"{TXS}{ingreso['uuid']}/sugerencias/", admin)
    chk("sugerencias -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    chk("sugerencias 404", api("GET", f"{TXS}{CERO}/sugerencias/", admin).status_code == 404)

    # ------------------------------------------------------------------ aplicaciones
    AP = f"{TXS}{ingreso['uuid']}/aplicaciones/"
    chk("aplicaciones lista -> 200", api("GET", AP, admin).status_code == 200)
    chk(
        "VISOR crear aplicacion -> 403",
        api("POST", AP, visor, json={"tipo_referencia": "OTRO", "monto_aplicado": "1"}).status_code
        == 403,
    )
    base = {"tipo_referencia": "OTRO", "monto_aplicado": "100000"}
    for etiqueta, malo in (
        ("monto 0", {"monto_aplicado": "0"}),
        ("monto negativo", {"monto_aplicado": "-5"}),
        ("monto texto", {"monto_aplicado": "abc"}),
        ("monto enorme", {"monto_aplicado": "9" * 30}),
        ("tipo invalido", {"tipo_referencia": "ZZ"}),
        ("tipo lista", {"tipo_referencia": ["OTRO"]}),
        ("referencia basura", {"referencia_uuid": "zz"}),
        ("confianza fuera de rango", {"confianza": "5", "origen_matching": "SUGERIDO"}),
        ("confianza texto", {"confianza": "alta"}),
        ("origen invalido", {"origen_matching": "ZZ"}),
        ("fecha basura", {"fecha_aplicacion": "ayer"}),
        ("excede el movimiento", {"monto_aplicado": "500000.02"}),
        (
            "compra sobre ingreso",
            {"tipo_referencia": "FACTURA_COMPRA", "referencia_uuid": str(fc.uuid)},
        ),
        (
            "venta con factura de compra",
            {"tipo_referencia": "FACTURA_VENTA", "referencia_uuid": str(fc.uuid)},
        ),
        (
            "venta excede saldo factura",
            {
                "tipo_referencia": "FACTURA_VENTA",
                "referencia_uuid": str(fv.uuid),
                "monto_aplicado": "800000.50",
            },
        ),
    ):
        r = api("POST", AP, admin, json={**base, **malo})
        chk(
            f"aplicacion {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    chk(
        "ninguna aplicacion invalida quedo",
        len(_json(api("GET", AP, admin)).get("results", [])) == 0,
    )

    r = api("POST", AP, admin, json={**base, "tercero_tipo": "CLIENTE", "notas": "una"})
    chk("aplicacion OTRO -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    ap1 = _json(r).get("uuid")
    r = api(
        "POST",
        AP,
        admin,
        json={
            "tipo_referencia": "FACTURA_VENTA",
            "referencia_uuid": str(fv.uuid),
            "monto_aplicado": "300000",
        },
    )
    chk("aplicacion FACTURA_VENTA -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    ap2 = _json(r).get("uuid")
    d = _json(api("GET", f"{TXS}{ingreso['uuid']}/", admin))
    chk(
        "estado PARCIAL con 400000/500000",
        d.get("estado_aplicacion") == "PARCIAL" and d.get("monto_pendiente") == "100000.00",
        str(d.get("estado_aplicacion")),
    )
    cart = _m("clientes.Cartera").filter(factura_uuid=fv.uuid).first()
    chk(
        "la aplicacion abona en Cartera",
        cart is not None and str(cart.saldo) in ("500000.00", "500000"),
        str(getattr(cart, "saldo", None)),
    )

    # editar / eliminar aplicacion
    chk(
        "VISOR PATCH aplicacion -> 403",
        api("PATCH", f"{APLIC}{ap1}/", visor, json={"notas": "x"}).status_code == 403,
    )
    for etiqueta, malo in (
        ("monto 0", {"monto_aplicado": "0"}),
        ("monto sobreaplica", {"monto_aplicado": "400000.50"}),
        ("tipo invalido", {"tipo_referencia": "ZZ"}),
        ("tipo compra sobre ingreso", {"tipo_referencia": "FACTURA_COMPRA"}),
        ("referencia basura", {"referencia_uuid": "zz"}),
        ("monto texto", {"monto_aplicado": "abc"}),
        ("fecha basura", {"fecha_aplicacion": "ayer"}),
    ):
        r = api("PATCH", f"{APLIC}{ap1}/", admin, json=malo)
        chk(
            f"PATCH aplicacion {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    r = api("PATCH", f"{APLIC}{ap1}/", admin, json={"notas": "editada", "monto_aplicado": "200000"})
    chk("PATCH aplicacion valido -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    chk(
        "PATCH aplicacion persiste",
        _json(api("GET", f"{APLIC}{ap1}/", admin)).get("notas") == "editada",
    )
    chk(
        "aplicaciones lista global -> 200",
        api("GET", APLIC + f"?transaccion_uuid={ingreso['uuid']}", admin).status_code == 200,
    )
    r = api("GET", APLIC + "?transaccion_uuid=zz", admin)
    chk(
        "aplicaciones transaccion_uuid basura -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code}",
    )
    chk("aplicacion 404", api("GET", f"{APLIC}{CERO}/", admin).status_code == 404)
    chk("VISOR DELETE aplicacion -> 403", api("DELETE", f"{APLIC}{ap1}/", visor).status_code == 403)
    chk("DELETE aplicacion -> 200", api("DELETE", f"{APLIC}{ap1}/", admin).status_code == 200)
    chk("DELETE aplicacion 2 -> 200", api("DELETE", f"{APLIC}{ap2}/", admin).status_code == 200)

    # ------------------------------------------------------------------ asignar-pago
    ASG = f"{TXS}{egreso['uuid']}/asignar-pago/"
    chk(
        "VISOR asignar-pago -> 403",
        api("POST", ASG, visor, json={"asignaciones": []}).status_code == 403,
    )
    for etiqueta, malo in (
        ("sin asignaciones", {"asignaciones": []}),
        ("asignaciones no lista", {"asignaciones": "x"}),
        ("monto 0", {"asignaciones": [{"factura_uuid": str(fc.uuid), "monto": "0"}]}),
        ("factura basura", {"asignaciones": [{"factura_uuid": "zz", "monto": "10"}]}),
        (
            "tercero tipo invalido",
            {
                "tercero": {"tipo": "ZZ", "uuid": CERO},
                "asignaciones": [{"factura_uuid": str(fc.uuid), "monto": "10"}],
            },
        ),
        (
            "suma excede el movimiento",
            {
                "asignaciones": [
                    {"factura_uuid": str(fc.uuid), "monto": "200000"},
                    {"factura_uuid": str(fc.uuid), "monto": "200000"},
                ]
            },
        ),
        (
            "factura de venta en un egreso",
            {"asignaciones": [{"factura_uuid": str(fv.uuid), "monto": "10"}]},
        ),
        (
            "excede saldo de la factura",
            {"asignaciones": [{"factura_uuid": str(fc.uuid), "monto": "400000.50"}]},
        ),
    ):
        r = api("POST", ASG, admin, json=malo)
        chk(
            f"asignar-pago {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    chk(
        "asignar-pago fallido no deja aplicaciones",
        len(_json(api("GET", f"{TXS}{egreso['uuid']}/aplicaciones/", admin)).get("results", []))
        == 0,
    )
    r = api(
        "POST",
        ASG,
        admin,
        json={"asignaciones": [{"factura_uuid": str(fc.uuid), "monto": "250000"}]},
    )
    chk("asignar-pago valido -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    r = api(
        "POST",
        ASG,
        admin,
        json={"asignaciones": [{"factura_uuid": str(fc.uuid), "monto": "50000"}]},
    )
    chk(
        "asignar-pago segundo (50000) -> 201",
        r.status_code == 201,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api(
        "POST",
        ASG,
        admin,
        json={"asignaciones": [{"factura_uuid": str(fc.uuid), "monto": "100000"}]},
    )
    chk(
        "asignar-pago mas alla del saldo/movimiento -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )

    # ------------------------------------------------------------------ exportar y borrado
    r = api("GET", f"{EXTRACTOS}{ext_uuid}/exportar/", admin)
    chk(
        "exportar CSV -> 200",
        r.status_code == 200 and "text/csv" in r.headers.get("Content-Type", ""),
        f"{r.status_code}",
    )
    chk("exportar 404", api("GET", f"{EXTRACTOS}{CERO}/exportar/", admin).status_code == 404)
    r = api("POST", f"{EXTRACTOS}dt/", admin, json={"draw": 1, "start": 0, "length": 10})
    chk("extractos dt: sin 5xx", r.status_code < 500, f"{r.status_code}")
    r = api("POST", f"{CUENTAS}dt/", admin, json={"draw": 1, "start": 0, "length": 10})
    chk("cuentas dt: sin 5xx", r.status_code < 500, f"{r.status_code}")
    for ruta in ("render-offcanvas/crear/",):
        chk(f"cuentas {ruta} sin 5xx", api("GET", CUENTAS + ruta, admin).status_code < 500)
        chk(f"extractos {ruta} sin 5xx", api("GET", EXTRACTOS + ruta, admin).status_code < 500)
    chk(
        "cuentas offcanvas editar sin 5xx",
        api("GET", f"{CUENTAS}{cta_uuid}/render-offcanvas/editar/", admin).status_code < 500,
    )
    chk(
        "extractos offcanvas detalle sin 5xx",
        api("GET", f"{EXTRACTOS}{ext_uuid}/render-offcanvas/detalle/", admin).status_code < 500,
    )

    chk(
        "VISOR DELETE extracto -> 403",
        api("DELETE", f"{EXTRACTOS}{ext_uuid}/", visor).status_code == 403,
    )
    movimientos = _m("bancos.TransaccionBancaria").filter(extracto__uuid=ext_uuid)
    chk("el extracto tiene movimientos antes de borrarlo", movimientos.exists())
    r = api("DELETE", f"{EXTRACTOS}{ext_uuid}/", admin)
    chk(
        "DELETE extracto -> 200 (se lleva sus movimientos)",
        r.status_code == 200 and not movimientos.exists(),
        f"{r.status_code} {r.text[:150]}",
    )
    extractos_cta2 = _m("bancos.ExtractoBancario").filter(cuenta__uuid=cta2_uuid)
    chk("la cuenta tiene extractos antes de borrarla", extractos_cta2.exists())
    r = api("DELETE", f"{CUENTAS}{cta2_uuid}/", admin)
    chk(
        "DELETE cuenta con extractos -> 200 (se lleva sus extractos)",
        r.status_code == 200 and not extractos_cta2.exists(),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("POST", f"{CUENTAS}{cta_uuid}/desactivar/", admin)
    chk("desactivar cuenta -> 200", r.status_code == 200 and _json(r).get("activo") is False)
    r = api("POST", EXTRACTOS, admin, json={"cuenta": cta_uuid, "mes": 9, "anio": anio})
    chk(
        "extracto en cuenta inactiva -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("POST", f"{CUENTAS}{cta_uuid}/activar/", admin)
    chk("activar cuenta -> 200", r.status_code == 200 and _json(r).get("activo") is True)
    chk(
        "VISOR desactivar -> 403",
        api("POST", f"{CUENTAS}{cta_uuid}/desactivar/", visor).status_code == 403,
    )
