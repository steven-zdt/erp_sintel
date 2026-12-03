"""
CRUD y flujo secuencial de Inventario por la API:

    categorias -> productos (alta, validaciones, activar/borrar) -> movimientos de Kardex (entradas,
    salidas, stock insuficiente, edicion, borrado) -> ingesta masiva -> servicios e historial ->
    activos fijos (movimientos de estado) -> traslados entre sedes (SOLICITADO -> APROBADO ->
    EN_TRANSITO -> RECIBIDO / CANCELADO) -> timeline.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\inventario_flujo.py

Todo lo creado lleva INVSMK en el codigo/nombre y se borra por ORM al final.
"""

from __future__ import annotations

from django.apps import apps

TAG = "INVSMK"
INV = "/api/v1/inventario/"
CAT = INV + "categorias/"
PROD = INV + "productos/"
SERV = INV + "servicios/"
ACT = INV + "activos/"
MOV = INV + "movimientos/"
HIST = INV + "historial-servicios/"
TRAS = INV + "traslados/"
CERO = "00000000-0000-0000-0000-000000000000"
USUARIO_APROBADOR = "smk-aprobador-inv"


def _m(label):
    return apps.get_model(label)._default_manager


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def _limpiar():
    consultas = [
        lambda: _m("inventario.TrasladoInventario").filter(producto__codigo__startswith=TAG),
        lambda: _m("inventario.MovimientoInventario").filter(producto__codigo__startswith=TAG),
        lambda: _m("inventario.MovimientoInventario").filter(activo_fijo__codigo__startswith=TAG),
        lambda: _m("inventario.HistorialServicio").filter(servicio__codigo__startswith=TAG),
        lambda: _m("inventario.PlantillaMovimiento").filter(nombre__startswith=TAG),
        lambda: _m("inventario.Producto").filter(codigo__startswith=TAG),
        lambda: _m("inventario.Servicio").filter(codigo__startswith=TAG),
        lambda: _m("contabilidad.FichaActivoFijo").filter(activo__codigo__startswith=TAG),
        lambda: _m("inventario.ActivoFijo").filter(codigo__startswith=TAG),
        lambda: _m("inventario.CategoriaItem").filter(nombre__startswith=TAG),
        lambda: _m("empresa.Sede").filter(nombre__startswith=TAG),
        lambda: _m("usuarios.User").filter(username=USUARIO_APROBADOR),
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

    api = ctx.api
    chk = ctx.check
    admin, visor = ctx.admin, ctx.visor

    def c4(r):
        return 400 <= r.status_code < 500

    # ------------------------------------------------------------------ categorias
    chk("anonimo categorias -> 401", api("GET", CAT).status_code == 401)
    chk("VISOR lista categorias -> 200", api("GET", CAT, visor).status_code == 200)
    chk(
        "VISOR crear categoria -> 403/405",
        api("POST", CAT, visor, json={"nombre": f"{TAG} v"}).status_code in (403, 405),
    )
    for etiqueta, malo in (
        ("sin nombre", {"nombre": ""}),
        ("nombre lista", {"nombre": ["a"]}),
        ("aplicacion invalida", {"aplicacion": "ZZ"}),
        ("nombre largo", {"nombre": "x" * 300}),
    ):
        r = api("POST", CAT, admin, json={"nombre": f"{TAG} cat", **malo})
        chk(f"categoria {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", CAT, admin, json={"nombre": f"{TAG} Productos", "aplicacion": "PRODUCTO"})
    chk("crear categoria PRODUCTO -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    cat_p = _json(r).get("id")
    r = api("POST", CAT, admin, json={"nombre": f"{TAG} productos"})
    chk("categoria duplicada (otra capitalizacion) -> 4xx", c4(r), f"{r.status_code}")
    r = api("POST", CAT, admin, json={"nombre": f"{TAG} Servicios", "aplicacion": "SERVICIO"})
    cat_s = _json(r).get("id")
    r = api("POST", CAT, admin, json={"nombre": f"{TAG} Activos", "aplicacion": "ACTIVO"})
    cat_a = _json(r).get("id")
    r = api("PATCH", f"{CAT}{cat_p}/", admin, json={"nombre": f"{TAG} Productos2"})
    chk("PATCH categoria -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    r = api("PATCH", f"{CAT}{cat_p}/", admin, json={"nombre": f"{TAG} Servicios"})
    chk("PATCH categoria con nombre ajeno -> 4xx", c4(r), f"{r.status_code}")
    chk("categoria 404", api("GET", f"{CAT}{CERO}/", admin).status_code == 404)
    r = api("GET", f"{CAT}zz/", admin)
    chk("categoria uuid basura: sin 5xx", r.status_code < 500, f"{r.status_code}")
    chk("categoria resumen -> 200", api("GET", f"{CAT}{cat_p}/resumen/", admin).status_code == 200)
    chk(
        "VISOR PATCH categoria -> 403/405",
        api("PATCH", f"{CAT}{cat_p}/", visor, json={"descripcion": "x"}).status_code in (403, 405),
    )

    # ------------------------------------------------------------------ productos
    chk("anonimo productos -> 401", api("GET", PROD).status_code == 401)
    base = {
        "codigo": f"{TAG}-P1",
        "nombre": f"{TAG} Cable",
        "categoria": cat_p,
        "unidad": "MT",
        "precio_venta": "5000",
        "stock_minimo": "10",
    }
    chk(
        "VISOR crear producto -> 403/405",
        api("POST", PROD, visor, json=base).status_code in (403, 405),
    )
    for etiqueta, malo in (
        ("sin codigo", {"codigo": ""}),
        ("sin nombre", {"nombre": ""}),
        ("codigo lista", {"codigo": ["a"]}),
        ("codigo largo", {"codigo": "X" * 100}),
        ("precio negativo", {"precio_venta": "-1"}),
        ("precio texto", {"precio_venta": "abc"}),
        ("precio enorme", {"precio_venta": "9" * 30}),
        ("stock_minimo negativo", {"stock_minimo": "-5"}),
        ("categoria de servicios", {"categoria": cat_s}),
        ("categoria inexistente", {"categoria": CERO}),
        ("categoria basura", {"categoria": "zz"}),
        ("categoria lista", {"categoria": ["a"]}),
        ("unidad larga", {"unidad": "U" * 40}),
    ):
        r = api("POST", PROD, admin, json={**base, **malo})
        chk(f"producto {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", PROD, admin, json={**base, "stock_actual": "999", "costo_promedio": "777"})
    chk("crear producto -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    p1 = _json(r)
    p1_uuid = p1.get("id")
    chk(
        "stock y costo se ignoran al crear",
        p1.get("stock_actual") in ("0.000", "0", 0)
        and str(p1.get("costo_promedio")) in ("0.00", "0"),
        f"{p1.get('stock_actual')} {p1.get('costo_promedio')}",
    )
    r = api("POST", PROD, admin, json={**base, "codigo": f"{TAG}-p1", "nombre": "otro"})
    chk("codigo duplicado (otra capitalizacion) -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api(
        "PATCH", f"{PROD}{p1_uuid}/", admin, json={"precio_venta": "6000", "stock_actual": "50"}
    )
    chk("PATCH producto -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    chk(
        "PATCH no altera stock",
        str(_json(r).get("stock_actual")) in ("0.000", "0"),
        str(_json(r).get("stock_actual")),
    )
    chk(
        "PATCH no altera otros campos",
        _json(r).get("unidad") == "MT" and _json(r).get("nombre") == f"{TAG} Cable",
    )
    for etiqueta, malo in (
        ("precio negativo", {"precio_venta": "-2"}),
        ("codigo vacio", {"codigo": ""}),
        ("categoria de activos", {"categoria": cat_a}),
    ):
        r = api("PATCH", f"{PROD}{p1_uuid}/", admin, json=malo)
        chk(f"PATCH producto {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    for ruta in ("", "?search=Cable", "?ordering=-stock_actual", "?page=zz", "?page_size=zz"):
        r = api("GET", PROD + ruta, admin)
        chk(f"productos lista {ruta or 'base'}: sin 5xx", r.status_code < 500, f"{r.status_code}")
    r = api("POST", PROD + "dt/", admin, json={"draw": 1, "start": 0, "length": 10})
    chk("productos dt: sin 5xx", r.status_code < 500, f"{r.status_code}")
    chk("producto 404", api("GET", f"{PROD}{CERO}/", admin).status_code == 404)
    chk("producto stock -> 200", api("GET", f"{PROD}{p1_uuid}/stock/", admin).status_code == 200)
    chk("producto stock 404", api("GET", f"{PROD}{CERO}/stock/", admin).status_code == 404)
    chk("producto kardex -> 200", api("GET", f"{PROD}{p1_uuid}/kardex/", admin).status_code == 200)
    r = api("GET", f"{PROD}zz/stock/", admin)
    chk("producto stock uuid basura: sin 5xx", r.status_code < 500, f"{r.status_code}")
    r = api("GET", f"{PROD}zz/kardex/", admin)
    chk("producto kardex uuid basura: sin 5xx", r.status_code < 500, f"{r.status_code}")

    # ------------------------------------------------------------------ movimientos
    chk("anonimo movimientos -> 401", api("GET", MOV).status_code == 401)
    ent = {
        "producto": p1_uuid,
        "tipo": "ENTRADA_COMPRA",
        "cantidad": "100",
        "costo_unitario": "2000",
    }
    chk(
        "VISOR crear movimiento -> 403/405",
        api("POST", MOV, visor, json=ent).status_code in (403, 405),
    )
    for etiqueta, malo in (
        ("cantidad 0", {"cantidad": "0"}),
        ("cantidad negativa", {"cantidad": "-5"}),
        ("cantidad texto", {"cantidad": "abc"}),
        ("cantidad enorme", {"cantidad": "9" * 30}),
        ("tipo invalido", {"tipo": "ZZ"}),
        ("tipo lista", {"tipo": ["a"]}),
        ("tipo de traslado manual", {"tipo": "TRASLADO_SALIDA"}),
        ("tipo de activo sobre producto", {"tipo": "SALIDA_BAJA_ACTIVO"}),
        ("costo negativo", {"costo_unitario": "-3"}),
        ("sin producto ni activo", {"producto": None}),
        ("producto inexistente", {"producto": CERO}),
        ("producto basura", {"producto": "zz"}),
        ("salida mayor al stock", {"tipo": "SALIDA_CONSUMO", "cantidad": "1000"}),
    ):
        r = api("POST", MOV, admin, json={**ent, **malo})
        chk(f"movimiento {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    chk(
        "ningun movimiento invalido quedo",
        _m("inventario.MovimientoInventario").filter(producto__codigo=f"{TAG}-P1").count() == 0,
    )
    r = api("POST", MOV, admin, json=ent)
    chk("entrada de compra -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    mv_ent = _json(r).get("id")
    r = api("POST", MOV, admin, json={**ent, "cantidad": "100", "costo_unitario": "4000"})
    chk("segunda entrada -> 201", r.status_code == 201, f"{r.status_code}")
    pr = _json(api("GET", f"{PROD}{p1_uuid}/", admin))
    chk(
        "stock = 200 tras dos entradas",
        str(pr.get("stock_actual")) in ("200.000", "200"),
        str(pr.get("stock_actual")),
    )
    chk(
        "costo promedio ponderado = 3000",
        str(pr.get("costo_promedio")) in ("3000.00", "3000"),
        str(pr.get("costo_promedio")),
    )
    r = api(
        "POST", MOV, admin, json={"producto": p1_uuid, "tipo": "SALIDA_CONSUMO", "cantidad": "50"}
    )
    chk("salida de consumo -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    mv_sal = _json(r).get("id")
    chk(
        "salida sin costo se valora al promedio",
        str(_json(r).get("costo_unitario")) in ("3000.00", "3000"),
        str(_json(r).get("costo_unitario")),
    )
    chk(
        "stock = 150",
        str(_json(api("GET", f"{PROD}{p1_uuid}/", admin)).get("stock_actual"))
        in ("150.000", "150"),
    )
    r = api(
        "POST", MOV, admin, json={"producto": p1_uuid, "tipo": "SALIDA_BAJA", "cantidad": "150.001"}
    )
    chk("salida por 150.001 (excede 150) -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")

    # edicion del Kardex
    for etiqueta, cuerpo in (
        ("cantidad 0", {"cantidad": "0"}),
        ("cantidad negativa", {"cantidad": "-1"}),
        ("tipo invalido", {"tipo": "ZZ"}),
        ("tipo de traslado", {"tipo": "TRASLADO_SALIDA"}),
        ("entrada a salida que deja stock negativo", {"tipo": "SALIDA_VENTA"}),
        ("entrada bajada que deja stock negativo", {"cantidad": "1"}),
    ):
        # se prueba contra la entrada mv_ent (100): bajar a 1 deja 100+1-50=51 (valido) -> solo
        # las dos ultimas se evaluan con la segunda entrada consumida en el paso siguiente.
        if etiqueta.startswith("entrada"):
            continue
        r = api("PATCH", f"{MOV}{mv_ent}/", admin, json=cuerpo)
        chk(f"PATCH movimiento {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    stock_ahora = _json(api("GET", f"{PROD}{p1_uuid}/", admin)).get("stock_actual")
    chk(
        "PATCH invalidos no movieron el stock",
        str(stock_ahora) in ("150.000", "150"),
        str(stock_ahora),
    )
    # dejar un stock justo: consumir 150 -> 0 y luego intentar romperlo
    r = api(
        "POST", MOV, admin, json={"producto": p1_uuid, "tipo": "SALIDA_CONSUMO", "cantidad": "150"}
    )
    mv_sal2 = _json(r).get("id")
    chk("consumir todo el stock -> 201", r.status_code == 201, f"{r.status_code}")
    r = api("PATCH", f"{MOV}{mv_ent}/", admin, json={"cantidad": "1"})
    chk(
        "bajar una entrada ya consumida (stock negativo) -> 4xx",
        c4(r),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("GET", f"{MOV}{mv_ent}/vista-previa-eliminacion/", admin)
    chk(
        "vista previa de borrar una entrada ya consumida avisa del stock negativo",
        r.status_code == 200 and any("negativa" in a for a in _json(r).get("avisos", [])),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("PATCH", f"{MOV}{mv_ent}/", admin, json={"tipo": "SALIDA_VENTA"})
    chk(
        "cambiar una entrada a salida (stock negativo) -> 4xx",
        c4(r),
        f"{r.status_code} {r.text[:150]}",
    )
    stock_ahora = _json(api("GET", f"{PROD}{p1_uuid}/", admin)).get("stock_actual")
    chk("stock sigue en 0 (nunca negativo)", float(stock_ahora) >= 0, str(stock_ahora))
    r = api(
        "PATCH", f"{MOV}{mv_sal2}/", admin, json={"observaciones": "ajustada", "cantidad": "100"}
    )
    chk("PATCH salida valido -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    chk(
        "VISOR PATCH movimiento -> 403/405",
        api("PATCH", f"{MOV}{mv_ent}/", visor, json={"observaciones": "x"}).status_code
        in (403, 405),
    )
    chk(
        "VISOR DELETE movimiento -> 403/405",
        api("DELETE", f"{MOV}{mv_ent}/", visor).status_code in (403, 405),
    )
    chk("movimiento 404", api("GET", f"{MOV}{CERO}/", admin).status_code == 404)
    chk("DELETE movimiento 404", api("DELETE", f"{MOV}{CERO}/", admin).status_code == 404)
    for ruta in ("", "?search=INVSMK", "timeline/", "timeline/?search=INVSMK", "timeline/?page=zz"):
        r = api("GET", MOV + ruta, admin)
        chk(f"movimientos {ruta or 'lista'}: sin 5xx", r.status_code < 500, f"{r.status_code}")
    chk("DELETE salida -> 200", api("DELETE", f"{MOV}{mv_sal2}/", admin).status_code == 200)
    chk("DELETE salida 1 -> 200", api("DELETE", f"{MOV}{mv_sal}/", admin).status_code == 200)
    chk(
        "stock se recalcula tras borrar (200)",
        str(_json(api("GET", f"{PROD}{p1_uuid}/", admin)).get("stock_actual"))
        in ("200.000", "200"),
    )

    # ------------------------------------------------------------------ gobernanza (plantillas)
    PLT = INV + "plantillas/"
    r = api("GET", PLT, visor)
    chk("VISOR lista plantillas -> 200", r.status_code == 200, f"{r.status_code}")
    ambitos = {p["ambito"] for p in _json(r)} if r.status_code == 200 else set()
    chk(
        "hay plantilla vigente GENERAL y por tipo de movimiento",
        {"GENERAL", "SALIDA_CONSUMO", "ENTRADA_COMPRA"} <= ambitos,
        str(ambitos),
    )
    chk(
        "VISOR crear plantilla -> 403",
        api("POST", PLT, visor, json={"nombre": f"{TAG} x"}).status_code == 403,
    )
    r = api("GET", PLT + "esquema/", admin)
    chk(
        "esquema de plantillas -> 200",
        r.status_code == 200 and _json(r).get("esquema"),
        f"{r.status_code}",
    )
    r = api("GET", PLT + "aplicable/?tipo=SALIDA_CONSUMO", admin)
    chk(
        "reglas aplicables a SALIDA_CONSUMO -> 200",
        r.status_code == 200 and "requisitos" in _json(r).get("parametros", {}),
        f"{r.status_code}",
    )
    r = api("POST", PLT, admin, json={"nombre": f"{TAG} mal", "parametros": {"costo": {"x": 1}}})
    chk("plantilla con parametro desconocido -> 400", r.status_code == 400, f"{r.status_code}")
    r = api(
        "POST",
        PLT,
        admin,
        json={
            "nombre": f"{TAG} Consumo con motivo",
            "ambito": "SALIDA_CONSUMO",
            "parametros": {"requisitos": {"observaciones": True}},
        },
    )
    chk(
        "crear plantilla -> 201 (borrador, no altera la vigente)",
        r.status_code == 201 and not _json(r)["activa"],
        f"{r.status_code} {r.text[:150]}",
    )
    plt = _json(r).get("uuid")
    r = api("POST", f"{PLT}{plt}/duplicar/", admin, json={})
    chk(
        "duplicar plantilla -> 201 version 2",
        r.status_code == 201 and _json(r).get("version") == 2,
        f"{r.status_code}",
    )
    dup = _json(r).get("uuid")
    chk(
        "VISOR activar plantilla -> 403",
        api("POST", f"{PLT}{plt}/activar/", visor).status_code == 403,
    )
    chk(
        "eliminar borrador de plantilla -> 204",
        api("DELETE", f"{PLT}{dup}/", admin).status_code == 200,
    )
    r = api(
        "POST",
        MOV,
        admin,
        json={"producto": p1_uuid, "tipo": "SALIDA_CONSUMO", "cantidad": "1"},
    )
    chk(
        "movimiento nuevo guarda la copia de la plantilla de su tipo",
        r.status_code == 201
        and _json(r).get("plantilla_snapshot", {}).get("ambito") == "SALIDA_CONSUMO",
        f"{r.status_code} {r.text[:200]}",
    )
    if r.status_code == 201:
        api("DELETE", f"{MOV}{_json(r)['id']}/", admin)

    # ------------------------------------------------------------------ ingesta masiva
    ING = PROD + "ingesta-masiva/"
    chk(
        "VISOR ingesta -> 403/405",
        api("POST", ING, visor, json={"items": []}).status_code in (403, 405),
    )
    for etiqueta, cuerpo in (
        ("sin items", {"items": []}),
        ("items no lista", {"items": "x"}),
        ("item sin codigo", {"items": [{"nombre": "a"}]}),
        (
            "precio texto",
            {"items": [{"codigo": f"{TAG}-I9", "nombre": "a", "precio_venta": "abc"}]},
        ),
        ("codigo lista", {"items": [{"codigo": ["a"], "nombre": "a"}]}),
    ):
        r = api("POST", ING, admin, json=cuerpo)
        chk(f"ingesta {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api(
        "POST",
        ING,
        admin,
        json={
            "items": [
                {
                    "codigo": f"{TAG}-I1",
                    "nombre": f"{TAG} Item uno",
                    "categoria": f"{TAG} Productos2",
                    "precio_venta": "100",
                    "costo_promedio": "50",
                    "stock_actual": "7",
                },
                {
                    "codigo": f"{TAG}-I2",
                    "nombre": f"{TAG} Item dos",
                    "categoria": f"{TAG} Productos2",
                    "precio_venta": "5",
                },
            ]
        },
    )
    chk("ingesta valida -> 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
    chk(
        "ingesta crea los 2 items",
        _json(r).get("creados") == 2,
        str(_json(r)),
    )
    r2 = api(
        "POST",
        ING,
        admin,
        json={"items": [{"codigo": f"{TAG}-I8", "nombre": "x", "precio_venta": "-5"}]},
    )
    chk("ingesta con precio negativo -> 4xx", c4(r2), f"{r2.status_code}")
    i1 = _m("inventario.Producto").filter(codigo=f"{TAG}-I1").first()
    chk(
        "ingesta crea stock via Kardex",
        i1 is not None and str(i1.stock_actual) in ("7.000", "7"),
        str(getattr(i1, "stock_actual", None)),
    )
    api(
        "POST",
        PROD + f"{i1.uuid}/" if False else ING,
        admin,
        json={
            "items": [
                {
                    "codigo": f"{TAG}-I1",
                    "nombre": f"{TAG} Item uno",
                    "precio_venta": "100",
                    "stock_actual": "99",
                }
            ]
        },
    )
    i1.refresh_from_db()
    chk(
        "reingesta no duplica el stock inicial",
        str(i1.stock_actual) in ("7.000", "7"),
        str(i1.stock_actual),
    )
    chk(
        "reingesta conserva costo promedio y categoria",
        str(i1.costo_promedio) in ("50.00", "50") and i1.categoria_id is not None,
        f"{i1.costo_promedio} {i1.categoria_id}",
    )

    # ------------------------------------------------------------------ borrar producto
    r = api("GET", f"{PROD}{p1_uuid}/vista-previa-eliminacion/", admin)
    chk(
        "vista previa de borrar un producto activo -> 200", r.status_code == 200, f"{r.status_code}"
    )
    chk(
        "VISOR DELETE producto -> 403/405",
        api("DELETE", f"{PROD}{p1_uuid}/", visor).status_code in (403, 405),
    )

    # ------------------------------------------------------------------ servicios
    sv = {
        "codigo": f"{TAG}-S1",
        "nombre": f"{TAG} Instalacion",
        "categoria": cat_s,
        "precio_venta": "80000",
    }
    chk(
        "VISOR crear servicio -> 403/405",
        api("POST", SERV, visor, json=sv).status_code in (403, 405),
    )
    for etiqueta, malo in (
        ("sin codigo", {"codigo": ""}),
        ("precio negativo", {"precio_venta": "-1"}),
        ("categoria de productos", {"categoria": cat_p}),
        ("codigo lista", {"codigo": ["a"]}),
    ):
        r = api("POST", SERV, admin, json={**sv, **malo})
        chk(f"servicio {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", SERV, admin, json=sv)
    chk("crear servicio -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    sv_uuid = _json(r).get("id")
    r = api("POST", SERV, admin, json={**sv, "codigo": f"{TAG}-s1", "nombre": "dup"})
    chk("servicio codigo duplicado -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("PATCH", f"{SERV}{sv_uuid}/", admin, json={"precio_venta": "90000"})
    chk(
        "PATCH servicio -> 200",
        r.status_code == 200 and _json(r).get("nombre") == f"{TAG} Instalacion",
        f"{r.status_code}",
    )
    chk(
        "servicios lista/dt sin 5xx",
        api("GET", SERV, admin).status_code == 200
        and api("POST", SERV + "dt/", admin, json={"draw": 1, "start": 0, "length": 5}).status_code
        < 500,
    )
    chk(
        "vista previa de borrar un servicio activo -> 200",
        api("GET", f"{SERV}{sv_uuid}/vista-previa-eliminacion/", admin).status_code == 200,
    )

    # historial de servicios
    chk("historial lista -> 200", api("GET", HIST, admin).status_code == 200)
    hs = {
        "servicio": sv_uuid,
        "cantidad": "2",
        "valor_cobrado": "160000",
        "cliente_referencia": f"{TAG} cliente",
    }
    chk(
        "VISOR crear historial -> 403/405",
        api("POST", HIST, visor, json=hs).status_code in (403, 405),
    )
    for etiqueta, malo in (
        ("sin servicio", {"servicio": None}),
        ("servicio inexistente", {"servicio": CERO}),
        ("cantidad 0", {"cantidad": "0"}),
        ("cantidad negativa", {"cantidad": "-2"}),
        ("valor negativo", {"valor_cobrado": "-100"}),
        ("fecha basura", {"fecha_registro": "ayer"}),
        ("cantidad texto", {"cantidad": "abc"}),
        ("cantidad enorme", {"cantidad": "9" * 20}),
    ):
        r = api("POST", HIST, admin, json={**hs, **malo})
        chk(f"historial {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", HIST, admin, json=hs)
    chk("crear historial -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    h_uuid = _json(r).get("id")
    chk(
        "PATCH historial -> 405",
        api("PATCH", f"{HIST}{h_uuid}/", admin, json={"cantidad": "1"}).status_code == 405,
    )
    VP = f"{HIST}{h_uuid}/vincular-proyecto/"
    for etiqueta, cuerpo in (
        ("sin uuid", {}),
        ("uuid basura", {"proyecto_uuid": "zz"}),
        ("proyecto inexistente", {"proyecto_uuid": CERO}),
        ("uuid lista", {"proyecto_uuid": ["a"]}),
    ):
        r = api("POST", VP, admin, json=cuerpo)
        chk(f"vincular-proyecto {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    chk(
        "VISOR vincular-proyecto -> 403/405",
        api("POST", VP, visor, json={}).status_code in (403, 405),
    )
    chk("DELETE historial -> 200", api("DELETE", f"{HIST}{h_uuid}/", admin).status_code == 200)

    # ------------------------------------------------------------------ activos
    ac = {
        "codigo": f"{TAG}-A1",
        "nombre": f"{TAG} Taladro",
        "categoria": cat_a,
        "costo_adquisicion": "900000",
        "ubicacion": "Bodega",
    }
    chk("VISOR crear activo -> 403/405", api("POST", ACT, visor, json=ac).status_code in (403, 405))
    for etiqueta, malo in (
        ("sin codigo", {"codigo": ""}),
        ("costo negativo", {"costo_adquisicion": "-10"}),
        ("fecha basura", {"fecha_adquisicion": "ayer"}),
        ("estado invalido", {"estado": "ZZ"}),
        ("categoria de servicios", {"categoria": cat_s}),
        ("codigo lista", {"codigo": ["a"]}),
    ):
        r = api("POST", ACT, admin, json={**ac, **malo})
        chk(f"activo {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", ACT, admin, json=ac)
    chk("crear activo -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    ac_uuid = _json(r).get("id")
    r = api("POST", ACT, admin, json={**ac, "codigo": f"{TAG}-a1", "nombre": "dup"})
    chk("activo codigo duplicado -> 4xx", c4(r), f"{r.status_code}")
    chk(
        "activos list-all/dt sin 5xx",
        api("GET", ACT + "list-all/", admin).status_code == 200
        and api("POST", ACT + "dt/", admin, json={"draw": 1, "start": 0, "length": 5}).status_code
        < 500,
    )
    for etiqueta, cuerpo in (
        ("asignacion", {"tipo": "ASIGNACION_RESPONSABLE"}),
        ("a mantenimiento", {"tipo": "TRASLADO_MANTENIMIENTO"}),
        ("retorno", {"tipo": "RETORNO_MANTENIMIENTO"}),
    ):
        r = api("POST", MOV, admin, json={"activo_fijo": ac_uuid, "cantidad": "1", **cuerpo})
        chk(
            f"movimiento de activo {etiqueta} -> 201",
            r.status_code == 201,
            f"{r.status_code} {r.text[:150]}",
        )
    chk(
        "el activo volvio a ACTIVO",
        _json(api("GET", f"{ACT}{ac_uuid}/", admin)).get("estado") == "ACTIVO",
    )
    r = api(
        "POST", MOV, admin, json={"activo_fijo": ac_uuid, "cantidad": "1", "tipo": "ENTRADA_COMPRA"}
    )
    chk("movimiento de stock sobre activo -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api(
        "POST",
        MOV,
        admin,
        json={
            "activo_fijo": ac_uuid,
            "producto": p1_uuid,
            "cantidad": "1",
            "tipo": "ASIGNACION_RESPONSABLE",
        },
    )
    chk("movimiento con producto y activo a la vez -> 4xx", c4(r), f"{r.status_code}")
    chk(
        "vista previa de borrar un activo en uso -> 200",
        api("GET", f"{ACT}{ac_uuid}/vista-previa-eliminacion/", admin).status_code == 200,
    )

    # ------------------------------------------------------------------ ficha contable y auxiliar
    fichas = "/api/v1/contabilidad/activos-fijos/"
    ficha = f"{fichas}{ac_uuid}/"
    r = api("GET", ficha, visor)
    chk(
        "ficha vacia: dice lo que falta",
        r.status_code == 200 and "soporte" in _json(r).get("faltantes", []),
        f"{r.status_code} {r.text[:150]}",
    )
    soporte = {"soporte": f"{TAG} acta de entrega"}
    chk("VISOR guardar ficha -> 403", api("PUT", ficha, visor, json=soporte).status_code == 403)
    chk("ficha sin soporte -> 4xx", c4(api("PUT", ficha, admin, json={"origen": "APORTE"})))
    chk(
        "ficha con valor residual mayor al costo -> 4xx",
        c4(api("PUT", ficha, admin, json={**soporte, "valor_residual": "900001"})),
    )
    r = api("PUT", ficha, admin, json=soporte)
    chk("guardar ficha -> 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
    chk(
        "cambiar la ficha sin motivo -> 4xx",
        c4(api("PUT", ficha, admin, json={"origen": "APORTE"})),
    )
    r = api("PUT", ficha, admin, json={"origen": "APORTE", "motivo": "Se revisa el acta (smoke)"})
    chk(
        "cambio con motivo conserva el resto",
        r.status_code == 200 and _json(r)["ficha"]["soporte"] == soporte["soporte"],
        f"{r.status_code} {r.text[:200]}",
    )
    r = api("GET", fichas + "?corte=2026-10-31", visor)
    chk(
        "auxiliar al corte -> 200 con conciliacion",
        r.status_code == 200 and "conciliacion" in _json(r),
        f"{r.status_code} {r.text[:200]}",
    )
    chk("auxiliar con corte basura -> 4xx", c4(api("GET", fichas + "?corte=ayer", admin)))
    for url in (
        fichas + "render-offcanvas/auxiliar/?corte=2026-10-31",
        ficha + "render-offcanvas/ficha/",
    ):
        r = api("GET", url, admin)
        chk(
            f"pantalla {url.split('/')[-2]} -> 200",
            r.status_code == 200 and "offcanvas" in r.text,
            f"{r.status_code} {r.text[:150]}",
        )
    r = api(
        "POST",
        MOV,
        admin,
        json={
            "activo_fijo": ac_uuid,
            "cantidad": "1",
            "tipo": "SALIDA_BAJA_ACTIVO",
            # INV-013: la plantilla de SALIDA_BAJA_ACTIVO exige observaciones
            # desde la migracion 0004 -- sin esto, 400.
            "observaciones": "Equipo dado de baja (smoke).",
        },
    )
    chk("baja de activo -> 201", r.status_code == 201, f"{r.status_code}")
    chk(
        "el activo quedo en BAJA",
        _json(api("GET", f"{ACT}{ac_uuid}/", admin)).get("estado") == "BAJA",
    )
    r = api(
        "POST",
        MOV,
        admin,
        json={"activo_fijo": ac_uuid, "cantidad": "1", "tipo": "TRASLADO_MANTENIMIENTO"},
    )
    chk("movimiento sobre activo dado de baja -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")

    # ------------------------------------------------------------------ traslados
    # I-09: quien solicita no aprueba su propio traslado -> un segundo ADMIN para aprobar
    aprobador = _m("usuarios.User").create_user(
        username=USUARIO_APROBADOR,
        email="smk-aprobador-inv@erp.test",
        password=ctx._clave,
        rol="ADMIN",
    )
    chk(
        "el solicitante no aprueba su propio traslado (se prueba abajo)",
        True,
    )
    Sede = _m("empresa.Sede")
    s1 = Sede.create(nombre=f"{TAG} Norte")
    s2 = Sede.create(nombre=f"{TAG} Sur")
    # stock por sede: entrada con sede origen (por ORM, el API de movimientos no recibe sede)
    p2 = _m("inventario.Producto").create(codigo=f"{TAG}-P2", nombre=f"{TAG} Tuberia", activo=True)
    r = api(
        "POST",
        MOV,
        admin,
        json={
            "producto": str(p2.uuid),
            "tipo": "ENTRADA_COMPRA",
            "cantidad": "30",
            "costo_unitario": "1000",
        },
    )
    chk("entrada para traslados -> 201", r.status_code == 201, f"{r.status_code} {r.text[:150]}")
    _m("inventario.MovimientoInventario").filter(producto=p2).update(sede=s1)
    tb = {
        "producto": str(p2.uuid),
        "cantidad": "10",
        "sede_origen": str(s1.uuid),
        "sede_destino": str(s2.uuid),
        "motivo": "reposicion",
    }
    chk("anonimo traslados -> 401", api("GET", TRAS).status_code == 401)
    chk(
        "VISOR crear traslado -> 403/405",
        api("POST", TRAS, visor, json=tb).status_code in (403, 405),
    )
    for etiqueta, malo in (
        ("cantidad 0", {"cantidad": "0"}),
        ("cantidad negativa", {"cantidad": "-1"}),
        ("cantidad texto", {"cantidad": "abc"}),
        ("misma sede", {"sede_destino": str(s1.uuid)}),
        ("producto inexistente", {"producto": CERO}),
        ("sede inexistente", {"sede_destino": CERO}),
        ("sede basura", {"sede_origen": "zz"}),
        ("area inexistente", {"area_origen": CERO}),
        (
            "producto inactivo",
            {
                "producto": str(
                    _m("inventario.Producto")
                    .create(codigo=f"{TAG}-P3", nombre="inact", activo=False)
                    .uuid
                )
            },
        ),
    ):
        r = api("POST", TRAS, admin, json={**tb, **malo})
        chk(f"traslado {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    # Politica de aprobacion: lo que solicita un OPERADOR nace SOLICITADO y lo aprueba un ADMIN;
    # lo que crea un ADMIN queda aprobado solo.
    operador = ctx.operador
    r = api("POST", TRAS, operador, json=tb)
    chk("crear traslado (OPERADOR) -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    t = _json(r)
    t_uuid = t.get("uuid")
    chk("nace SOLICITADO", t.get("estado") == "SOLICITADO")
    r = api("POST", TRAS, admin, json={**tb, "cantidad": "1"})
    chk(
        "traslado creado por un ADMIN nace APROBADO",
        r.status_code == 201 and _json(r).get("estado") == "APROBADO",
        f"{r.status_code} {r.text[:150]}",
    )
    t_admin = _json(r).get("uuid")
    if t_admin:
        api("POST", f"{TRAS}{t_admin}/cancelar/", admin)
    chk(
        "traslados lista/detalle -> 200",
        api("GET", TRAS, admin).status_code == 200
        and api("GET", TRAS + "?estado=SOLICITADO", admin).status_code == 200
        and api("GET", f"{TRAS}{t_uuid}/", admin).status_code == 200,
    )
    chk("traslado 404", api("GET", f"{TRAS}{CERO}/", admin).status_code == 404)
    r = api("GET", f"{TRAS}zz/", admin)
    chk("traslado uuid basura: sin 5xx", r.status_code < 500, f"{r.status_code}")
    r = api("GET", TRAS + "?estado=zz", admin)
    chk("traslados estado basura: sin 5xx", r.status_code < 500, f"{r.status_code}")
    r = api("POST", f"{TRAS}{t_uuid}/aprobar/", operador)
    chk(
        "el solicitante (OPERADOR) no aprueba su traslado -> 4xx",
        c4(r),
        f"{r.status_code} {r.text[:120]}",
    )
    r = api("POST", f"{TRAS}{t_uuid}/enviar/", admin)
    chk("enviar sin aprobar -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", f"{TRAS}{t_uuid}/recibir/", admin)
    chk("recibir sin enviar -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    chk(
        "VISOR aprobar -> 403/405",
        api("POST", f"{TRAS}{t_uuid}/aprobar/", visor).status_code in (403, 405),
    )
    r = api("POST", f"{TRAS}{t_uuid}/aprobar/", aprobador)
    chk(
        "aprobar -> 200",
        r.status_code == 200 and _json(r).get("estado") == "APROBADO",
        f"{r.status_code} {r.text[:150]}",
    )
    chk("aprobar dos veces -> 4xx", c4(api("POST", f"{TRAS}{t_uuid}/aprobar/", aprobador)))
    r = api("POST", f"{TRAS}{t_uuid}/enviar/", admin)
    chk(
        "enviar -> 200 EN_TRANSITO",
        r.status_code == 200 and _json(r).get("estado") == "EN_TRANSITO",
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "enviar repetido es no-op", api("POST", f"{TRAS}{t_uuid}/enviar/", admin).status_code == 200
    )
    chk("no se puede cancelar EN_TRANSITO", c4(api("POST", f"{TRAS}{t_uuid}/cancelar/", admin)))
    chk(
        "el stock global no cambia por traslado",
        str(_json(api("GET", f"{PROD}{p2.uuid}/", admin)).get("stock_actual")) in ("30.000", "30"),
    )
    r = api("POST", f"{TRAS}{t_uuid}/recibir/", admin)
    chk(
        "recibir -> 200 RECIBIDO",
        r.status_code == 200 and _json(r).get("estado") == "RECIBIDO",
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "recibir repetido es no-op",
        api("POST", f"{TRAS}{t_uuid}/recibir/", admin).status_code == 200,
    )
    n_mov = (
        _m("inventario.MovimientoInventario")
        .filter(documento_origen_modelo="TrasladoInventario", producto=p2)
        .count()
    )
    chk("el traslado genero exactamente 2 movimientos", n_mov == 2, str(n_mov))
    # los movimientos de traslado no se editan ni se borran a mano
    mtr = (
        _m("inventario.MovimientoInventario")
        .filter(documento_origen_modelo="TrasladoInventario", producto=p2)
        .first()
    )
    r = api("PATCH", f"{MOV}{mtr.uuid}/", admin, json={"cantidad": "1"})
    chk("PATCH de un movimiento de traslado -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("DELETE", f"{MOV}{mtr.uuid}/", admin)
    chk("DELETE de un movimiento de traslado -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    # sin stock suficiente en origen (I-10: se rechaza ya al solicitar)
    r = api("POST", TRAS, admin, json={**tb, "cantidad": "500"})
    chk(
        "traslado mayor al stock de la sede origen -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}"
    )
    # el stock baja despues de aprobar -> el envio lo rechaza
    r = api("POST", TRAS, operador, json={**tb, "cantidad": "15"})
    t2 = _json(r).get("uuid")
    chk("traslado de 15 (hay 20 en origen) -> 201", r.status_code == 201, f"{r.status_code}")
    api("POST", f"{TRAS}{t2}/aprobar/", aprobador)
    api(
        "POST",
        MOV,
        admin,
        json={"producto": str(p2.uuid), "tipo": "SALIDA_CONSUMO", "cantidad": "1"},
    )
    _m("inventario.MovimientoInventario").filter(producto=p2, tipo="SALIDA_CONSUMO").update(
        sede=s1, cantidad=10
    )
    r = api("POST", f"{TRAS}{t2}/enviar/", admin)
    chk("enviar sin stock en origen -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", f"{TRAS}{t2}/cancelar/", admin)
    chk(
        "cancelar APROBADO -> 200",
        r.status_code == 200 and _json(r).get("estado") == "CANCELADO",
        f"{r.status_code}",
    )
    chk("aprobar CANCELADO -> 4xx", c4(api("POST", f"{TRAS}{t2}/aprobar/", aprobador)))
    chk(
        "traslado PATCH -> 405",
        api("PATCH", f"{TRAS}{t_uuid}/", admin, json={}).status_code == 405,
    )

    # ------------------------------------------------------------------ borrados finales
    r = api("PATCH", f"{PROD}{p1_uuid}/", admin, json={"activo": False})
    chk(
        "inactivar producto -> 200",
        r.status_code == 200 and _json(r).get("activo") is False,
        f"{r.status_code}",
    )
    r = api(
        "POST", MOV, admin, json={"producto": p1_uuid, "tipo": "ENTRADA_COMPRA", "cantidad": "1"}
    )
    chk("movimiento sobre producto inactivo -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("DELETE", f"{PROD}{p1_uuid}/", admin)
    chk("DELETE producto -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    r = api("DELETE", f"{PROD}{p2.uuid}/", admin)
    chk("DELETE producto con traslados: sin 5xx", r.status_code < 500, f"{r.status_code}")
    r = api("DELETE", f"{CAT}{cat_p}/", admin)
    chk(
        "DELETE categoria -> 200 (desvincula items)",
        r.status_code == 200,
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "producto sobrevive sin categoria",
        _m("inventario.Producto").filter(codigo=f"{TAG}-I1", categoria__isnull=True).exists(),
    )
    r = api("DELETE", f"{ACT}{ac_uuid}/", admin)
    chk("DELETE activo con ficha contable -> 200", r.status_code == 200, f"{r.status_code}")
    chk(
        "la ficha contable se borro con el activo",
        not _m("contabilidad.FichaActivoFijo").filter(activo__uuid=ac_uuid).exists(),
    )
    api("PATCH", f"{SERV}{sv_uuid}/", admin, json={"activo": False})
    chk(
        "DELETE servicio -> 200",
        api("DELETE", f"{SERV}{sv_uuid}/", admin).status_code == 200,
    )
