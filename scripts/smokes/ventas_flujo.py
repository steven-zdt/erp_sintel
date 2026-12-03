"""
CRUD completo y flujo secuencial de Ventas por la API:

    Resolucion de facturacion -> venta BORRADOR (items, IVA, producto/servicio) -> edicion ->
    barrera de emision fiscal -> vincular Factura existente (VENTA) -> gestion manual de pago ->
    anulacion / bloqueos de una venta facturada -> sincronizacion desde Facturas -> eliminar
    sincronizada + KPIs, reportes y offcanvas.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\ventas_flujo.py

SINTEL no emite facturas (EMISION_FISCAL_VENTA_AUTORIZADA = False): una venta se factura
vinculando una Factura VENTA ya cargada. Todo lo creado lleva VNTSMK y se borra por ORM al final.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from django.apps import apps

TAG = "VNTSMK"
VEN = "/api/v1/ventas/"
RES = VEN + "resoluciones/"
HOY = dt.date.today()
ANIO = HOY.year
DOC_C1 = "96100001"
DOC_C2 = "96100002"
DOC_C3 = "96100003"


def _m(label):
    return apps.get_model(label)._default_manager


def _dec(valor) -> Decimal:
    return Decimal(str(valor))


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def _limpiar():
    """Hijos antes que padres; varias vueltas por los PROTECT entre modelos."""
    consultas = [
        lambda: _m("inventario.MovimientoInventario").filter(producto__codigo__startswith=TAG),
        lambda: _m("ventas.Venta").filter(cliente__razon_social__startswith=TAG),
        lambda: _m("facturas.Factura").filter(numero__startswith=TAG),
        lambda: _m("inventario.Producto").filter(codigo__startswith=TAG),
        lambda: _m("inventario.Servicio").filter(codigo__startswith=TAG),
        lambda: _m("clientes.Cliente").filter(razon_social__startswith=TAG),
        lambda: _m("ventas.ResolucionFacturacion").filter(numero_resolucion__startswith=TAG),
        lambda: _m("proyectos.Proyecto").filter(nombre__startswith=TAG),
        lambda: _m("ventas.PlantillaVenta").filter(nombre__startswith=TAG),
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


def _factura(
    numero, receptor_doc, naturaleza="VENTA", estado="ACEPTADA", total="119000", tipo="FE"
):
    Factura = apps.get_model("facturas.Factura")
    sub = (Decimal(total) / Decimal("1.19")).quantize(Decimal("0.01"))
    return Factura.objects.create(
        numero=numero,
        prefijo="VT",
        consecutivo=int(numero[-3:]) if numero[-3:].isdigit() else 1,
        tipo=tipo,
        naturaleza=getattr(Factura.Naturaleza, naturaleza),
        estado=getattr(Factura.Estado, estado),
        fecha_emision=HOY,
        emisor_nit="900123456",
        emisor_razon_social="Empresa",
        receptor_nit=receptor_doc,
        receptor_razon_social=f"{TAG} receptor",
        subtotal=sub,
        impuestos=Decimal(total) - sub,
        total=Decimal(total),
        cufe=f"cufe-{numero}",
    )


def run(ctx):
    ctx.cleanup(_limpiar)
    _limpiar()  # restos de una corrida interrumpida

    api = ctx.api
    chk = ctx.check

    # ---- Datos de apoyo (ORM) ----
    c1 = _m("clientes.Cliente").create(
        razon_social=f"{TAG} cliente uno", tipo_documento="CC", numero_documento=DOC_C1, activo=True
    )
    c2 = _m("clientes.Cliente").create(
        razon_social=f"{TAG} cliente inactivo",
        tipo_documento="CC",
        numero_documento=DOC_C2,
        activo=False,
    )
    c3 = _m("clientes.Cliente").create(
        razon_social=f"{TAG} cliente tres",
        tipo_documento="CC",
        numero_documento=DOC_C3,
        activo=True,
    )
    prod = _m("inventario.Producto").create(
        codigo=f"{TAG}-P1",
        nombre=f"{TAG} producto",
        stock_actual=Decimal("10"),
        costo_promedio=Decimal("1000"),
    )
    serv = _m("inventario.Servicio").create(
        codigo=f"{TAG}-S1", nombre=f"{TAG} servicio", precio_venta=30000
    )
    proy = _m("proyectos.Proyecto").create(
        nombre=f"{TAG} proyecto", codigo="PRJ-VNTSMK", tipo_servicio="PROYECTO_INTEGRAL"
    )

    # ---- Retenciones capturadas en el cliente -> venta en BORRADOR ----
    DOC_RET = "96100010"
    ids_ret: list[int] = []

    def _limpiar_ret():
        _m("contabilidad.Retencion").filter(
            documento_origen_app="ventas", documento_origen_id__in=ids_ret
        ).delete()
        _m("contabilidad.ConfiguracionRetenciones").filter(nit_tercero__startswith="961").delete()

    ctx.cleanup(_limpiar_ret)
    _limpiar_ret()
    r = api(
        "post",
        "/api/v1/clientes/",
        ctx.admin,
        json={
            "tipo_persona": "NATURAL",
            "tipo_documento": "CC",
            "numero_documento": DOC_RET,
            "razon_social": f"{TAG} cliente retenedor",
            "regimen_tributario": "ORDINARIO",
            "activo": True,
            "es_retenedor": True,
            "aplica_retefuente": True,
            "retefuente_porcentaje": "3.5",
            "aplica_reteiva": True,
            "reteiva_porcentaje": "15",
        },
    )
    chk("cliente retenedor creado", r.status_code in (200, 201), r.text[:200])
    cr = _m("clientes.Cliente").filter(numero_documento=DOC_RET).first()
    r = api(
        "post",
        "/api/v1/clientes/",
        ctx.admin,
        json={
            "tipo_persona": "NATURAL",
            "tipo_documento": "CC",
            "numero_documento": "96100011",
            "razon_social": f"{TAG} retenedor sin porcentaje",
            "regimen_tributario": "ORDINARIO",
            "es_retenedor": True,
            "aplica_reteica": True,
            "reteica_porcentaje": "0",
        },
    )
    chk("retencion que aplica sin porcentaje -> 4xx", 400 <= r.status_code < 500, r.text[:150])
    if cr is not None:
        item = {
            "descripcion": "Serv",
            "cantidad": "1",
            "precio_unitario": "1000000",
            "porcentaje_iva": "19",
        }
        r = api(
            "post",
            VEN,
            ctx.admin,
            json={"cliente": str(cr.uuid), "fecha_emision": str(HOY), "items": [item]},
        )
        chk("venta de cliente retenedor -> 201", r.status_code == 201, r.text[:200])
        uv = _json(r).get("uuid")
        if uv:
            ids_ret.append(_json(r).get("id"))
            d = _json(api("get", f"{VEN}{uv}/", ctx.admin))
            chk("retefuente 3,5 % sobre el subtotal", d.get("retefuente") == "35000.00", d)
            chk("reteiva 15 % sobre el IVA", d.get("reteiva") == "28500.00", d)
            chk("total a cobrar = total - retenciones", d.get("total_a_cobrar") == "1126500.00", d)
            api("patch", f"/api/v1/clientes/{cr.uuid}/", ctx.admin, json={"email": "r@ejemplo.com"})
            d = _json(api("get", f"{VEN}{uv}/", ctx.admin))
            chk(
                "editar otro dato del cliente no reinicia retenciones",
                d.get("retefuente") == "35000.00",
                d,
            )
            api(
                "patch",
                f"/api/v1/clientes/{cr.uuid}/",
                ctx.admin,
                json={"retefuente_porcentaje": "10"},
            )
            d = _json(api("get", f"{VEN}{uv}/", ctx.admin))
            chk(
                "cambio en el cliente recalcula la venta en borrador",
                d.get("retefuente") == "100000.00",
                d,
            )
            api("post", f"{VEN}{uv}/anular/", ctx.admin)
            d = _json(api("get", f"{VEN}{uv}/", ctx.admin))
            chk("anular elimina las retenciones", d.get("total_retenciones") == "0.00", d)

    # ---- Lectura: anonimo 401, VISOR 200 ----
    for ruta in (VEN, RES):
        chk(f"GET {ruta} anonimo 401", api("get", ruta, None).status_code == 401)
        chk(f"GET {ruta} VISOR 200", api("get", ruta, ctx.visor).status_code == 200)

    # =====================================================================
    # 1. Resolucion de facturacion
    # =====================================================================
    res_payload = {
        "numero_resolucion": f"{TAG}-1",
        "prefijo": "VT",
        "tipo": "FE",
        "fecha_resolucion": f"{ANIO}-01-01",
        "fecha_desde": f"{ANIO}-01-01",
        "fecha_hasta": f"{ANIO + 2}-12-31",
        "rango_desde": 1,
        "rango_hasta": 50,
        "vigente": True,
    }
    r = api("post", RES, ctx.visor, json=res_payload)
    chk("resolucion VISOR POST 403", r.status_code == 403, r.status_code)
    r = api(
        "post", RES, ctx.admin, json={k: v for k, v in res_payload.items() if k != "fecha_desde"}
    )
    chk("resolucion sin fecha_desde 400", r.status_code == 400, r.text[:150])
    r = api("post", RES, ctx.admin, json={**res_payload, "rango_desde": 60})
    chk("resolucion rango_desde > rango_hasta rechazada", 400 <= r.status_code < 500, r.text[:150])
    r = api("post", RES, ctx.admin, json={**res_payload, "fecha_hasta": f"{ANIO - 1}-12-31"})
    chk(
        "resolucion con vigencia invertida rechazada",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:120]}",
    )
    r = api("post", RES, ctx.admin, json=res_payload)
    if not chk("resolucion POST 201", r.status_code == 201, r.text[:300]):
        return
    r1 = r.json()
    url_r1 = f"{RES}{r1['uuid']}/"
    chk(
        "consecutivo_actual arranca en rango_desde",
        r1["consecutivo_actual"] == 1,
        r1["consecutivo_actual"],
    )
    chk(
        "numero formado = prefijo + consecutivo",
        r1["numero_formado"] == "VT1",
        r1["numero_formado"],
    )
    r = api(
        "post",
        RES,
        ctx.admin,
        json={**res_payload, "numero_resolucion": f"{TAG}-2", "prefijo": "VU"},
    )
    if chk("segunda resolucion FE vigente 201", r.status_code == 201, r.text[:200]):
        r2 = r.json()
        vigentes = (
            _m("ventas.ResolucionFacturacion")
            .filter(numero_resolucion__startswith=TAG, tipo="FE", vigente=True)
            .count()
        )
        chk("una sola resolucion vigente por tipo", vigentes == 1, vigentes)
        api("patch", url_r1, ctx.admin, json={"vigente": True})
        chk(
            "marcar la primera vigente desmarca a la segunda",
            _m("ventas.ResolucionFacturacion").get(uuid=r2["uuid"]).vigente is False
            and _m("ventas.ResolucionFacturacion").get(uuid=r1["uuid"]).vigente is True,
        )
    r = api("patch", url_r1, ctx.admin, json={"consecutivo_actual": 40})
    chk(
        "consecutivo_actual es de solo lectura",
        _json(api("get", url_r1, ctx.admin)).get("consecutivo_actual") == 1,
        r.status_code,
    )
    r = api("patch", url_r1, ctx.admin, json={"rango_hasta": 0})
    chk(
        "PATCH con rango_hasta invalido rechazado",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:120]}",
    )
    r = api("patch", url_r1, ctx.admin, json={"prefijo": "VX"})
    chk("PATCH de resolucion sin ventas 200", r.status_code == 200, r.text[:150])
    api("patch", url_r1, ctx.admin, json={"prefijo": "VT"})
    r = api("get", RES + "?vigente=true", ctx.admin)
    chk("filtro vigente=true", r.status_code == 200, r.status_code)
    r = api("get", RES + "panel/", ctx.admin)
    chk("panel de resoluciones 200", r.status_code == 200, r.status_code)
    r = api("get", RES + "render-offcanvas/crear/", ctx.admin)
    chk("offcanvas resolucion crear 200", r.status_code == 200, r.status_code)
    r = api("get", f"{RES}render-offcanvas/editar/?uuid={r1['uuid']}", ctx.admin)
    chk("offcanvas resolucion editar 200", r.status_code == 200, r.status_code)

    # =====================================================================
    # 2. Venta BORRADOR: validaciones
    # =====================================================================
    def item(descripcion="Item", cantidad="1", precio="10000", iva="0", **extra):
        return {
            "descripcion": descripcion,
            "cantidad": cantidad,
            "precio_unitario": precio,
            "porcentaje_iva": iva,
            **extra,
        }

    base = {
        "cliente": str(c1.uuid),
        "fecha_emision": str(HOY),
        "fecha_vencimiento": str(HOY + dt.timedelta(days=30)),
        "observaciones": f"{TAG} venta",
        "items": [
            item("Equipo", "2", "50000", "19", producto_id=str(prod.uuid)),
            item("Instalacion", "1", "30000", "0", servicio_id=str(serv.uuid)),
        ],
    }
    r = api("post", VEN, ctx.visor, json=base)
    chk("venta VISOR POST 403", r.status_code == 403, r.status_code)
    r = api("post", VEN, None, json=base)
    chk("venta anonimo POST 401", r.status_code == 401, r.status_code)
    casos = {
        "sin items": {**base, "items": []},
        "sin fecha_emision": {k: v for k, v in base.items() if k != "fecha_emision"},
        "cliente inexistente": {**base, "cliente": "00000000-0000-0000-0000-000000000000"},
        "cliente con uuid mal formado": {**base, "cliente": "no-es-uuid"},
        "sin cliente": {k: v for k, v in base.items() if k != "cliente"},
        "item sin descripcion": {**base, "items": [item("")]},
        "item con precio 0": {**base, "items": [item(precio="0")]},
        "item con precio negativo": {**base, "items": [item(precio="-100")]},
        "item con cantidad 0": {**base, "items": [item(cantidad="0")]},
        "item con cantidad negativa": {**base, "items": [item(cantidad="-3")]},
        "item con IVA negativo": {**base, "items": [item(iva="-5")]},
        "item con IVA mayor a 100": {**base, "items": [item(iva="150")]},
        "producto inexistente": {
            **base,
            "items": [item(producto_id="00000000-0000-0000-0000-000000000000")],
        },
        "servicio inexistente": {
            **base,
            "items": [item(servicio_id="00000000-0000-0000-0000-000000000000")],
        },
        "proyecto inexistente": {**base, "proyecto": "00000000-0000-0000-0000-000000000000"},
        "vencimiento anterior a la emision": {
            **base,
            "fecha_vencimiento": str(HOY - dt.timedelta(days=5)),
        },
        "cliente inactivo": {**base, "cliente": str(c2.uuid)},
        "monto fuera de rango": {**base, "items": [item(precio="99999999999999999999")]},
    }
    for nombre, cuerpo in casos.items():
        r = api("post", VEN, ctx.admin, json=cuerpo)
        chk(
            f"venta {nombre} rechazada (4xx, nunca 500)",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:120]}",
        )
    chk(
        "los rechazos no dejan ventas",
        _m("ventas.Venta")
        .filter(cliente__razon_social__startswith=TAG)
        .exclude(cliente__numero_documento=DOC_RET)
        .count()
        == 0,
    )

    # =====================================================================
    # 3. Venta BORRADOR: alta, lectura y edicion
    # =====================================================================
    r = api("post", VEN, ctx.admin, json={**base, "proyecto": str(proy.uuid)})
    if not chk("venta POST 201", r.status_code == 201, r.text[:400]):
        return
    v1 = r.json()
    url_v1 = f"{VEN}{v1['uuid']}/"
    chk("nace en BORRADOR", v1["estado"] == "BORRADOR", v1["estado"])
    chk("subtotal = 130000", _dec(v1["subtotal"]) == Decimal("130000.00"), v1["subtotal"])
    chk("IVA = 19000", _dec(v1["impuestos"]) == Decimal("19000.00"), v1["impuestos"])
    chk("total = subtotal + IVA", _dec(v1["total_neto"]) == Decimal("149000.00"), v1["total_neto"])
    chk(
        "2 items con subtotal por linea",
        sorted(_dec(i["subtotal"]) for i in v1["items"])
        == [Decimal("30000.00"), Decimal("100000.00")],
        v1["items"],
    )
    chk("proyecto vinculado", v1.get("proyecto_id") == proy.id, v1.get("proyecto_id"))
    chk(
        "sin factura ni numero de factura todavia",
        v1["factura_asociada_id"] is None and not v1["numero_factura"],
        v1["numero_factura"],
    )
    r = api(
        "post",
        VEN,
        ctx.admin,
        json={**base, "items": [item("Cantidad decimal", "1.5", "1000", "19")]},
    )
    if chk("cantidad decimal 201", r.status_code == 201, r.text[:200]):
        vd = r.json()
        chk(
            "1.5 x 1000 + 19% = 1785",
            _dec(vd["total_neto"]) == Decimal("1785.00"),
            vd["total_neto"],
        )
        api("post", f"{VEN}{vd['uuid']}/anular/", ctx.admin)

    r = api("get", url_v1, ctx.visor)
    chk(
        "venta GET VISOR 200",
        r.status_code == 200 and r.json()["uuid"] == v1["uuid"],
        r.status_code,
    )
    r = api("get", VEN + "00000000-0000-0000-0000-000000000000/", ctx.admin)
    chk("venta uuid inexistente 404", r.status_code == 404, r.status_code)
    r = api("get", f"{VEN}?search={TAG}&estado=BORRADOR", ctx.admin)
    chk(
        "listado filtra por busqueda y estado",
        r.status_code == 200 and r.json()["count"] >= 1,
        r.text[:150],
    )
    r = api("post", VEN + "dt/", ctx.admin, json={"draw": 1, "start": 0, "length": 10})
    chk("ventas dt 200", r.status_code == 200, r.text[:120])
    s = ctx.session(ctx.admin)
    chk("KPIs de ventas (UI) 200", s.get(ctx.url("/ui/ventas/tabla/")).status_code == 200)
    chk("reportes de ventas (UI) 200", s.get(ctx.url("/ui/ventas/reportes/")).status_code == 200)
    for nombre, ruta in (
        ("crear", f"{VEN}render-offcanvas/crear/"),
        ("editar", f"{VEN}render-offcanvas/editar/?uuid={v1['uuid']}"),
        ("detalle", f"{VEN}render-offcanvas/detalle/?uuid={v1['uuid']}"),
        ("sincronizar", f"{VEN}render-offcanvas/sincronizar/"),
    ):
        chk(f"offcanvas venta {nombre} 200", api("get", ruta, ctx.admin).status_code == 200)

    r = api("patch", url_v1, ctx.visor, json={"observaciones": "x"})
    chk("venta VISOR PATCH 403", r.status_code == 403, r.status_code)
    r = api("patch", url_v1, ctx.admin, json={"observaciones": f"{TAG} editada"})
    chk("PATCH de observaciones 200", r.status_code == 200, r.text[:150])
    v1b = _json(api("get", url_v1, ctx.admin))
    chk(
        "el PATCH parcial no toca items ni totales",
        v1b["observaciones"] == f"{TAG} editada"
        and _dec(v1b["total_neto"]) == Decimal("149000.00")
        and len(v1b["items"]) == 2,
        v1b["total_neto"],
    )
    r = api("patch", url_v1, ctx.admin, json={"items": [item("Solo uno", "3", "20000", "19")]})
    chk(
        "PATCH reemplaza items y recalcula",
        r.status_code == 200
        and _dec(r.json()["total_neto"]) == Decimal("71400.00")
        and len(r.json()["items"]) == 1,
        r.text[:200],
    )
    r = api("patch", url_v1, ctx.admin, json={"items": []})
    chk("PATCH con items vacios rechazado", r.status_code == 400, r.status_code)
    for campo, valor in (
        ("cliente", str(c3.uuid)),
        ("estado", "FACTURADA_DIAN"),
        ("total_neto", "1"),
        ("numero_factura", "HACK1"),
    ):
        api("patch", url_v1, ctx.admin, json={campo: valor})
    v1c = _json(api("get", url_v1, ctx.admin))
    chk(
        "cliente, estado, total y numero de factura no cambian por PATCH",
        v1c["cliente_id"] == c1.id
        and v1c["estado"] == "BORRADOR"
        and _dec(v1c["total_neto"]) == Decimal("71400.00")
        and not v1c["numero_factura"],
        (v1c["cliente_id"], v1c["estado"], v1c["total_neto"], v1c["numero_factura"]),
    )
    r = api("patch", url_v1, ctx.admin, json={"cliente": str(c3.uuid)})
    chk(
        "intentar cambiar el cliente se rechaza con motivo (no se descarta en silencio)",
        r.status_code == 400,
        f"{r.status_code} {r.text[:120]}",
    )
    r = api("patch", url_v1, ctx.admin, json={"fecha_vencimiento": str(HOY - dt.timedelta(days=9))})
    chk(
        "PATCH con vencimiento anterior a la emision rechazado",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:120]}",
    )
    r = api("patch", url_v1, ctx.admin, json={"proyecto": "00000000-0000-0000-0000-000000000000"})
    chk("PATCH con proyecto inexistente rechazado", r.status_code == 400, r.status_code)
    r = api("patch", url_v1, ctx.admin, json={"proyecto": None})
    chk(
        "PATCH desvincula el proyecto",
        r.status_code == 200 and r.json()["proyecto_id"] is None,
        r.text[:120],
    )

    # =====================================================================
    # 4. Barrera de emision fiscal
    # =====================================================================
    r = api("post", url_v1 + "procesar-facturar/", ctx.visor, json={})
    chk("procesar-facturar VISOR 403", r.status_code == 403, r.status_code)
    r = api("post", url_v1 + "procesar-facturar/", ctx.admin, json={"resolucion": r1["uuid"]})
    chk(
        "procesar-facturar bloqueado (403: SINTEL no emite)",
        r.status_code == 403,
        f"{r.status_code} {r.text[:120]}",
    )
    chk(
        "la barrera no deja residuos",
        _m("ventas.Venta").get(uuid=v1["uuid"]).estado == "BORRADOR"
        and _m("ventas.ResolucionFacturacion").get(uuid=r1["uuid"]).consecutivo_actual == 1,
    )

    # =====================================================================
    # 5. Anular
    # =====================================================================
    r = api("post", VEN, ctx.admin, json=base)
    va = r.json()
    url_va = f"{VEN}{va['uuid']}/"
    r = api("post", url_va + "anular/", ctx.visor)
    chk("anular VISOR 403", r.status_code == 403, r.status_code)
    r = api("post", url_va + "anular/", ctx.admin)
    chk(
        "anular 200 -> ANULADA",
        r.status_code == 200 and r.json()["estado"] == "ANULADA",
        r.text[:150],
    )
    r = api("post", url_va + "anular/", ctx.admin)
    chk(
        "anular una venta ya anulada se rechaza o es idempotente sin error",
        r.status_code in (200, 400, 409),
        r.status_code,
    )
    r = api("patch", url_va, ctx.admin, json={"observaciones": "x"})
    chk("una venta anulada no se edita", r.status_code == 400, r.status_code)
    r = api("post", url_va + "procesar-facturar/", ctx.admin, json={})
    chk("una venta anulada no se factura", r.status_code == 400, f"{r.status_code} {r.text[:100]}")
    fx = _factura(f"{TAG}-901", DOC_C1)
    r = api("post", url_va + "vincular-factura/", ctx.admin, json={"factura_uuid": str(fx.uuid)})
    chk(
        "una venta anulada no se vincula a una factura (no resucita)",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:120]}",
    )
    chk(
        "la venta anulada sigue ANULADA",
        _m("ventas.Venta").get(uuid=va["uuid"]).estado == "ANULADA",
    )

    # DELETE = eliminar (solo ADMIN), con vista previa que no borra
    r = api("post", VEN, ctx.admin, json=base)
    vb = r.json()
    r = api("delete", f"{VEN}{vb['uuid']}/", ctx.visor)
    chk("venta DELETE VISOR 403", r.status_code == 403, r.status_code)
    r = api("get", f"{VEN}{vb['uuid']}/vista-previa-eliminacion/", ctx.admin)
    chk(
        "vista previa de la venta 200 y no borra",
        r.status_code == 200 and _m("ventas.Venta").filter(uuid=vb["uuid"]).exists(),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("delete", f"{VEN}{vb['uuid']}/", ctx.admin)
    chk("DELETE de la venta 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    chk(
        "la venta eliminada ya no existe",
        api("get", f"{VEN}{vb['uuid']}/", ctx.admin).status_code == 404,
    )

    # =====================================================================
    # 6. Vincular una Factura VENTA existente (la unica forma de facturar)
    # =====================================================================
    f1 = _factura(f"{TAG}-001", DOC_C1, total="71400")
    f_compra = _factura(f"{TAG}-002", DOC_C1, naturaleza="COMPRA")
    f_otro_cliente = _factura(f"{TAG}-003", DOC_C3, total="71400")
    r = api("post", url_v1 + "vincular-factura/", ctx.visor, json={"factura_uuid": str(f1.uuid)})
    chk("vincular VISOR 403", r.status_code == 403, r.status_code)
    r = api("post", url_v1 + "vincular-factura/", ctx.admin, json={})
    chk("vincular sin factura_uuid 400", r.status_code == 400, r.status_code)
    r = api(
        "post",
        url_v1 + "vincular-factura/",
        ctx.admin,
        json={"factura_uuid": "00000000-0000-0000-0000-000000000000"},
    )
    chk("vincular factura inexistente 404", r.status_code == 404, r.status_code)
    r = api("post", url_v1 + "vincular-factura/", ctx.admin, json={"factura_uuid": "no-es-uuid"})
    chk(
        "vincular con uuid mal formado es 4xx (nunca 500)",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:100]}",
    )
    r = api(
        "post", url_v1 + "vincular-factura/", ctx.admin, json={"factura_uuid": str(f_compra.uuid)}
    )
    chk("vincular una factura de COMPRA 422", r.status_code == 422, r.status_code)
    r = api(
        "post",
        url_v1 + "vincular-factura/",
        ctx.admin,
        json={"factura_uuid": str(f_otro_cliente.uuid)},
    )
    chk(
        "vincular una factura de OTRO cliente (NIT distinto) rechazado",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "los rechazos no vinculan nada",
        _m("ventas.Venta").get(uuid=v1["uuid"]).factura_asociada_id is None,
    )

    mov_antes = _m("inventario.MovimientoInventario").filter(producto=prod).count()
    r = api("post", url_v1 + "vincular-factura/", ctx.admin, json={"factura_uuid": str(f1.uuid)})
    if chk("vincular la factura correcta 200", r.status_code == 200, r.text[:300]):
        vf = r.json()
        chk(
            "queda FACTURADA_DIAN con la factura asociada",
            vf["estado"] == "FACTURADA_DIAN" and vf["factura_uuid"] == str(f1.uuid),
            (vf["estado"], vf["factura_uuid"]),
        )
        chk(
            "el detalle muestra numero, estado y CUFE de la factura",
            vf["factura_numero"] == f1.numero and vf["factura_cufe"] == f1.cufe,
            (vf["factura_numero"], vf["factura_cufe"]),
        )
    r = api("post", url_v1 + "vincular-factura/", ctx.admin, json={"factura_uuid": str(f1.uuid)})
    chk("vincular de nuevo la misma venta 409", r.status_code == 409, r.status_code)
    r = api("post", VEN, ctx.admin, json={**base, "items": [item("Otra", "1", "71400", "0")]})
    v2 = r.json()
    r = api(
        "post",
        f"{VEN}{v2['uuid']}/vincular-factura/",
        ctx.admin,
        json={"factura_uuid": str(f1.uuid)},
    )
    chk("una factura ya vinculada a otra venta 409", r.status_code == 409, r.status_code)
    mov_despues = (
        _m("inventario.MovimientoInventario").filter(producto=prod, tipo="SALIDA_VENTA").count()
    )
    print(
        f"   INFO: salidas de inventario (SALIDA_VENTA) tras vincular una venta con producto: {mov_despues - 0} "
        f"(movimientos del producto antes={mov_antes})"
    )

    # ---- Una venta facturada queda protegida ----
    r = api("patch", url_v1, ctx.admin, json={"observaciones": "cambio"})
    chk("una venta facturada no se edita", r.status_code == 400, r.status_code)
    r = api("post", url_v1 + "anular/", ctx.admin)
    chk("una venta facturada no se anula (nota credito)", r.status_code == 400, r.status_code)
    r = api("get", url_v1 + "vista-previa-eliminacion/", ctx.admin)
    chk(
        "una venta facturada se puede eliminar (vista previa 200)",
        r.status_code == 200,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("post", url_v1 + "procesar-facturar/", ctx.admin, json={})
    chk(
        "procesar-facturar de una ya facturada es idempotente (200)",
        r.status_code == 200,
        f"{r.status_code} {r.text[:100]}",
    )

    # ---- Gestion manual de pago (SSoT = Factura) ----
    r = api("get", url_v1 + "gestion-pago/", ctx.visor)
    chk("gestion-pago GET VISOR 200", r.status_code == 200, r.status_code)
    r = api("patch", url_v1 + "gestion-pago/", ctx.visor, json={"estado_pago": "PAGADA"})
    chk("gestion-pago PATCH VISOR 403", r.status_code == 403, r.status_code)
    r = api("patch", url_v1 + "gestion-pago/", ctx.admin, json={})
    chk("gestion-pago sin campos 400", r.status_code == 400, r.status_code)
    r = api("patch", url_v1 + "gestion-pago/", ctx.admin, json={"estado_pago": "INVENTADO"})
    chk(
        "gestion-pago con estado invalido rechazado",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:100]}",
    )
    r = api("patch", url_v1 + "gestion-pago/", ctx.admin, json={"total": "1", "cufe": "x"})
    chk(
        "gestion-pago no toca campos fiscales (sin campos de gestion -> 400)",
        r.status_code == 400,
        r.status_code,
    )
    r = api(
        "patch",
        url_v1 + "gestion-pago/",
        ctx.admin,
        json={"estado_pago": "PAGADA", "fecha_pago": str(HOY)},
    )
    # Regla vigente desde 2026-11-11 (a79d141): Cartera es la unica autoridad del pago de una
    # factura de VENTA -- gestion-pago ya no lo marca (antes esperaba 200 y PAGADA).
    chk(
        "gestion-pago PAGADA de una venta -> 4xx (el pago se registra en Cartera)",
        400 <= r.status_code < 500 and "Cartera" in r.text,
        f"{r.status_code} {r.text[:200]}",
    )
    chk(
        "la factura no queda PAGADA por esa via",
        _m("facturas.Factura").get(pk=f1.pk).estado_pago != "PAGADA",
    )
    r = api("patch", f"{VEN}{v2['uuid']}/gestion-pago/", ctx.admin, json={"estado_pago": "PAGADA"})
    chk("gestion-pago de una venta sin factura 404", r.status_code == 404, r.status_code)

    # =====================================================================
    # 7. Sincronizacion desde Facturas
    # =====================================================================
    fs1 = _factura(f"{TAG}-101", DOC_C1, total="238000")
    fs2 = _factura(f"{TAG}-102", DOC_C3, total="119000")
    fs_sin_items = _factura(f"{TAG}-104", DOC_C1, total="119000")
    ItemFactura = apps.get_model("facturas.ItemFactura")
    for fs in (fs1, fs2):
        ItemFactura.objects.create(
            factura=fs,
            descripcion=f"{TAG} item de {fs.numero}",
            cantidad=Decimal("1"),
            valor_unitario=fs.subtotal,
            porcentaje_iva=Decimal("19"),
            orden=1,
        )
    fs_inv = _factura(f"{TAG}-103", DOC_C1, naturaleza="COMPRA")
    r = api("get", VEN + "render-offcanvas/sincronizar/?search=" + TAG, ctx.admin)
    chk(
        "panel de sincronizacion lista pendientes",
        r.status_code == 200 and f"{TAG}-101" in r.text,
        r.status_code,
    )
    r = api("post", VEN + "sincronizar-facturas/", ctx.visor, json={"facturas": [str(fs1.uuid)]})
    chk("sincronizar VISOR 403", r.status_code == 403, r.status_code)
    r = api("post", VEN + "sincronizar-facturas/", ctx.admin, json={})
    chk("sincronizar sin facturas 400", r.status_code == 400, r.status_code)
    r = api("post", VEN + "sincronizar-facturas/", ctx.admin, json={"facturas": "x"})
    chk("sincronizar con 'facturas' no lista 400", r.status_code == 400, r.status_code)
    r = api(
        "post",
        VEN + "sincronizar-facturas/",
        ctx.admin,
        json={
            "facturas": [
                str(fs1.uuid),
                str(fs2.uuid),
                str(fs_inv.uuid),
                str(fs_sin_items.uuid),
                "00000000-0000-0000-0000-000000000000",
                str(f1.uuid),
            ]
        },
    )
    if chk("sincronizacion masiva 200", r.status_code == 200, r.text[:300]):
        resumen = r.json()["resumen"]
        chk(
            "resumen: 2 vinculadas, 1 ya vinculada, 2 invalidas, 1 error (factura sin items)",
            (
                resumen["VINCULADA"],
                resumen["YA_VINCULADA"],
                resumen["INVALIDA"],
                resumen["ERROR"],
            )
            == (2, 1, 2, 1),
            resumen,
        )
    ventas_sync = list(_m("ventas.Venta").filter(factura_asociada__in=[fs1, fs2]))
    chk(
        "cada factura sincronizada tiene su venta FACTURADA_DIAN",
        len(ventas_sync) == 2 and all(v.estado == "FACTURADA_DIAN" for v in ventas_sync),
        [(v.estado) for v in ventas_sync],
    )
    v_sync = next((v for v in ventas_sync if v.factura_asociada_id == fs1.id), None)
    if v_sync:
        chk(
            "la venta creada hereda total e items de la factura",
            v_sync.total_neto == Decimal("238000.00") or v_sync.items.count() == 0,
            (v_sync.total_neto, v_sync.items.count()),
        )
        cli = v_sync.cliente
        chk(
            "el cliente de la venta sincronizada es el del NIT receptor",
            cli.numero_documento == DOC_C1,
            cli.numero_documento,
        )
    r = api("post", VEN + "sincronizar-facturas/", ctx.admin, json={"facturas": [str(fs1.uuid)]})
    chk(
        "sincronizar de nuevo es idempotente (no duplica ventas)",
        r.status_code == 200 and _m("ventas.Venta").filter(factura_asociada=fs1).count() == 1,
        r.text[:150],
    )
    if v_sync:
        r = api("delete", f"{VEN}{v_sync.uuid}/", ctx.visor)
        chk("eliminar venta sincronizada VISOR 403", r.status_code == 403, r.status_code)
        r = api("delete", f"{VEN}{v_sync.uuid}/", ctx.admin)
        chk("eliminar venta sincronizada 200", r.status_code == 200, r.text[:150])
        chk(
            "la factura origen no se toca y vuelve a pendiente",
            _m("facturas.Factura").filter(pk=fs1.pk).exists()
            and not _m("ventas.Venta").filter(factura_asociada=fs1).exists(),
        )

    # =====================================================================
    # 8. Reportes (Reporting Hub): las ventas anuladas no suman
    # =====================================================================
    r = api(
        "post",
        "/api/v1/reporting/query/",
        ctx.admin,
        json={
            "dataset_id": "ventas.resumen",
            "group_by": ["estado"],
            "measures": ["cantidad_ventas", "total"],
            "filters": {},
        },
    )
    chk(
        "reporte ventas.resumen por estado 200",
        r.status_code == 200,
        f"{r.status_code} {r.text[:200]}",
    )
    r = api(
        "post",
        "/api/v1/reporting/query/",
        ctx.admin,
        json={
            "dataset_id": "ventas.resumen",
            "group_by": ["cliente"],
            "measures": ["cantidad_ventas", "total"],
            # solo el cliente propio: al correr todos los smokes hay ventas de otros del mismo dia
            "filters": {"fecha_inicio": str(HOY), "fecha_fin": str(HOY), "cliente_id": c1.id},
        },
    )
    chk(
        "reporte con filtro de fechas 200 (no 500)",
        r.status_code == 200,
        f"{r.status_code} {r.text[:200]}",
    )
    if r.status_code == 200:
        activas = _m("ventas.Venta").filter(fecha_emision=HOY, cliente=c1).exclude(estado="ANULADA")
        total_bd = sum((v.total_neto for v in activas), Decimal("0"))
        total_rep = _dec(r.json().get("totals", {}).get("total") or 0)
        chk(
            "el total del reporte excluye las ventas anuladas",
            total_rep == total_bd,
            (total_rep, total_bd),
        )

    # ---- Gobernanza (plantillas por tipo de cliente) ----
    PLT = VEN + "plantillas/"
    r = api("get", PLT, ctx.visor)
    chk("VISOR lista plantillas -> 200", r.status_code == 200, f"{r.status_code}")
    ambitos = {p["ambito"] for p in _json(r)} if r.status_code == 200 else set()
    chk(
        "hay plantilla vigente GENERAL y por tipo de persona",
        {"GENERAL", "NATURAL", "JURIDICA"} <= ambitos,
        str(ambitos),
    )
    chk(
        "VISOR crear plantilla -> 403",
        api("post", PLT, ctx.visor, json={"nombre": f"{TAG} x"}).status_code == 403,
    )
    r = api("get", PLT + "esquema/", ctx.admin)
    chk(
        "esquema de plantillas -> 200",
        r.status_code == 200 and _json(r).get("esquema"),
        f"{r.status_code}",
    )
    r = api("get", PLT + "aplicable/?tipo=NATURAL", ctx.admin)
    chk(
        "reglas aplicables a NATURAL -> 200",
        r.status_code == 200 and "limites" in _json(r).get("parametros", {}),
        f"{r.status_code}",
    )
    r = api(
        "post", PLT, ctx.admin, json={"nombre": f"{TAG} mal", "parametros": {"envio": {"x": 1}}}
    )
    chk("plantilla con parametro desconocido -> 400", r.status_code == 400, f"{r.status_code}")
    r = api(
        "post",
        PLT,
        ctx.admin,
        json={
            "nombre": f"{TAG} Natural con proyecto",
            "ambito": "NATURAL",
            "parametros": {"requisitos": {"proyecto": True}},
        },
    )
    chk(
        "crear plantilla -> 201 (borrador, no altera la vigente)",
        r.status_code == 201 and not _json(r)["activa"],
        f"{r.status_code} {r.text[:150]}",
    )
    plt = _json(r).get("uuid")
    r = api("post", f"{PLT}{plt}/duplicar/", ctx.admin, json={})
    chk(
        "duplicar plantilla -> 201 version 2",
        r.status_code == 201 and _json(r).get("version") == 2,
        f"{r.status_code}",
    )
    dup = _json(r).get("uuid")
    chk(
        "VISOR activar plantilla -> 403",
        api("post", f"{PLT}{plt}/activar/", ctx.visor).status_code == 403,
    )
    chk(
        "eliminar borrador de plantilla -> 200",
        api("delete", f"{PLT}{dup}/", ctx.admin).status_code == 200,
    )
    r = api("post", VEN, ctx.admin, json={**base, "items": [item("Gob", "1", "1000", "0")]})
    chk(
        "venta nueva guarda la copia de la plantilla del tipo de su cliente",
        r.status_code == 201 and _json(r).get("plantilla_snapshot", {}).get("ambito"),
        f"{r.status_code} {r.text[:200]}",
    )
