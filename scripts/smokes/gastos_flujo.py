"""
CRUD completo y flujo secuencial de Gastos (Documentos Soporte) por la API:

    Resolucion DIAN -> retenciones del proveedor -> gasto (consecutivo, retenciones, total neto)
    -> edicion -> proyecto (costo) -> contabilizacion (Modelo Pull) -> anulacion -> eliminacion
    + importacion masiva CSV + KPIs/listados/offcanvas.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\gastos_flujo.py

Cubre por recurso: anonimo 401, VISOR 403 en cada escritura, validaciones, duplicados y las reglas
de negocio (una sola resolucion vigente, numeracion inmutable con documentos emitidos, rango
agotado, periodo contable cerrado, retenciones segun el proveedor, total neto = subtotal -
retenciones, gasto anulado/contabilizado inmutable, eliminar solo anulado). Todo lo creado lleva
GSTSMK (o vive en el anio 2096) y se borra al final por ORM, hijos antes que padres.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from django.apps import apps
from django.db.models import Q

TAG = "GSTSMK"
ANIO = 2096
GAS = "/api/v1/gastos/"
RES = GAS + "resoluciones/"
CFG = "/api/v1/contabilidad/configuraciones-retenciones/"
NIT_CON_RET = "96000000011"  # proveedor con retefuente 4% y reteica 1,10%
NIT_SIN_RET = "96000000022"  # proveedor sin configuracion de retenciones
FECHA = f"{ANIO}-02-10"


def _m(label):
    return apps.get_model(label)._default_manager


def _dec(valor) -> Decimal:
    return Decimal(str(valor))


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def _limpiar(vistos: set[int] | None = None):
    """Hijos antes que padres; varias vueltas por los PROTECT entre modelos."""
    ids = set(vistos or ())
    ids |= set(
        _m("gastos.DocumentoSoporte")
        .filter(proveedor__razon_social__startswith=TAG)
        .values_list("id", flat=True)
    )
    consultas = [
        lambda: _m("contabilidad.AsientoContable").filter(
            documento_origen_app="gastos",
            documento_origen_modelo="DocumentoSoporte",
            documento_origen_id__in=ids,
        ),
        lambda: _m("contabilidad.Retencion").filter(
            documento_origen_app="gastos", documento_origen_id__in=ids
        ),
        lambda: _m("gastos.DocumentoSoporte").filter(id__in=ids),
        lambda: _m("gastos.GastoImportBatch").filter(filename__startswith=TAG),
        lambda: _m("gastos.ResolucionDIAN").filter(numero_resolucion__startswith=TAG),
        lambda: _m("contabilidad.ConfiguracionRetenciones").filter(
            nit_tercero__in=[NIT_CON_RET, NIT_SIN_RET]
        ),
        lambda: _m("proveedores.Proveedor").filter(razon_social__startswith=TAG),
        lambda: _m("proyectos.Proyecto").filter(nombre__startswith=TAG),
        lambda: _m("inventario.MovimientoInventario").filter(producto__codigo__startswith=TAG),
        lambda: _m("inventario.Producto").filter(codigo__startswith=TAG),
        lambda: _m("contabilidad.PeriodoContable").filter(periodo__startswith=f"{ANIO}-"),
    ]
    # Hay un periodo de prueba cerrado: el borrado de datos de prueba se autoriza solo aqui.
    from apps.contabilidad.guarda import periodo_cerrado_autorizado, reapertura_autorizada

    for _ in range(4):
        pendientes = []
        for consulta in consultas:
            try:
                with periodo_cerrado_autorizado(), reapertura_autorizada():
                    consulta().delete()
            except Exception as exc:  # noqa: BLE001 - PROTECT: reintento en otra vuelta
                pendientes.append((consulta, exc))
        if not pendientes:
            return
        consultas = [c for c, _exc in pendientes]
    for _c, exc in pendientes:
        print(f"   limpieza incompleta: {exc}")


def _periodo(periodo: str, estado: str):
    mes = int(periodo[-2:])
    ultimo = (
        dt.date(ANIO, mes % 12 + 1, 1) if mes < 12 else dt.date(ANIO + 1, 1, 1)
    ) - dt.timedelta(days=1)
    return _m("contabilidad.PeriodoContable").create(
        periodo=periodo, fecha_inicio=dt.date(ANIO, mes, 1), fecha_fin=ultimo, estado=estado
    )


def run(ctx):
    vistos: set[int] = set()
    ctx.cleanup(lambda: _limpiar(vistos))
    _limpiar()  # restos de una corrida interrumpida

    def api(metodo, ruta, user=None, **kwargs):
        r = ctx.api(metodo, ruta, user, **kwargs)
        if metodo == "post" and r.status_code == 201 and ruta == GAS and _json(r).get("id"):
            vistos.add(int(r.json()["id"]))
        return r

    chk = ctx.check
    Empresa = apps.get_model("empresa.Empresa")
    empresa = Empresa.get_solo() if hasattr(Empresa, "get_solo") else None
    chk("hay Empresa (requisito de los reportes)", empresa is not None)

    # ---- Datos de apoyo (ORM) ----
    Proveedor = _m("proveedores.Proveedor")
    p1 = Proveedor.create(
        razon_social=f"{TAG} proveedor con retenciones",
        numero_documento=NIT_CON_RET,
        tipo_documento="NIT",
        activo=True,
    )
    p2 = Proveedor.create(
        razon_social=f"{TAG} proveedor sin retenciones",
        numero_documento=NIT_SIN_RET,
        tipo_documento="NIT",
        activo=True,
    )
    _periodo(f"{ANIO}-01", "CERRADO")
    _periodo(f"{ANIO}-02", "ABIERTO")
    _periodo(f"{ANIO}-03", "ABIERTO")
    Proyecto = _m("proyectos.Proyecto")
    proy_a = Proyecto.create(
        nombre=f"{TAG} proyecto A",
        codigo="PRJ-GSTSMK-A",
        tipo_servicio="PROYECTO_INTEGRAL",
        valor_contrato_proyectado=Decimal("50000000"),
    )
    proy_b = Proyecto.create(
        nombre=f"{TAG} proyecto B",
        codigo="PRJ-GSTSMK-B",
        tipo_servicio="PROYECTO_INTEGRAL",
        valor_contrato_proyectado=Decimal("50000000"),
    )

    # ---- Lectura: anonimo 401, VISOR 200 ----
    for ruta in (GAS, RES):
        chk(f"GET {ruta} anonimo 401", api("get", ruta, None).status_code == 401)
        chk(f"GET {ruta} VISOR 200", api("get", ruta, ctx.visor).status_code == 200)

    # =====================================================================
    # 1. Resolucion DIAN de Gastos
    # =====================================================================
    res_payload = {
        "numero_resolucion": f"{TAG}-1",
        "prefijo": "GS",
        "rango_desde": 1,
        "rango_hasta": 50,
        # G-11: emitir exige una resolucion vigente HOY (las fechas de los gastos van en ANIO)
        "fecha_resolucion": str(dt.date.today() - dt.timedelta(days=60)),
        "fecha_inicio": str(dt.date.today() - dt.timedelta(days=30)),
        "fecha_fin": str(dt.date.today() + dt.timedelta(days=300)),
        "vigente": True,
    }
    r = api("post", RES, ctx.visor, json=res_payload)
    chk("resolucion VISOR POST 403", r.status_code == 403, r.status_code)
    r = api("post", RES, ctx.admin, json={**res_payload, "rango_hasta": 1})
    chk("resolucion rango_hasta <= rango_desde 400", r.status_code in (400, 422), r.text[:150])
    r = api(
        "post",
        RES,
        ctx.admin,
        json={**res_payload, "fecha_fin": str(dt.date.today() - dt.timedelta(days=90))},
    )
    chk("resolucion fecha_fin anterior a la emision 400", r.status_code in (400, 422), r.text[:150])
    r = api("post", RES, ctx.admin, json=res_payload)
    if not chk("resolucion POST 201", r.status_code == 201, r.text[:300]):
        return
    r1 = r.json()
    url_r1 = f"{RES}{r1['uuid']}/"
    r = api("post", RES, ctx.admin, json=res_payload)
    chk("resolucion con numero repetido rechazada", r.status_code in (400, 409, 422), r.text[:150])

    r2_payload = {
        **res_payload,
        "numero_resolucion": f"{TAG}-2",
        "prefijo": "GT",
        "rango_desde": 1,
        "rango_hasta": 2,
    }
    r = api("post", RES, ctx.admin, json=r2_payload)
    if not chk("segunda resolucion POST 201", r.status_code == 201, r.text[:300]):
        return
    r2 = r.json()
    chk(
        "una sola vigente: la nueva desmarca a la anterior",
        _m("gastos.ResolucionDIAN").get(uuid=r1["uuid"]).vigente is False
        and _m("gastos.ResolucionDIAN").get(uuid=r2["uuid"]).vigente is True,
    )
    r = api("get", RES + "activa/", ctx.admin)
    chk(
        "resolucion activa = la vigente",
        r.status_code == 200 and r.json().get("numero_resolucion") == f"{TAG}-2",
        r.text[:150],
    )
    r = api("patch", url_r1, ctx.admin, json={"vigente": True})
    chk("PATCH vigente=true reasigna la vigente", r.status_code == 200, r.text[:150])
    chk(
        "tras reasignar solo la primera queda vigente",
        _m("gastos.ResolucionDIAN").get(uuid=r2["uuid"]).vigente is False,
    )
    r = api("post", RES + f"{r2['uuid']}/desactivar/", ctx.visor)
    chk("desactivar VISOR 403", r.status_code == 403, r.status_code)
    r = api("post", RES + f"{r2['uuid']}/desactivar/", ctx.admin)
    chk("desactivar resolucion 200", r.status_code == 200, r.text[:150])
    r = api("post", RES + "dt/", ctx.admin, json={"draw": 1, "start": 0, "length": 10})
    chk("resoluciones dt 200", r.status_code == 200, r.text[:120])
    r = api("get", f"{RES}?search={TAG}", ctx.admin)
    chk(
        "listado de resoluciones filtra por busqueda",
        r.status_code == 200 and r.json()["count"] == 2,
    )
    r = api("get", f"{GAS}render-offcanvas/resolucion/", ctx.admin)
    chk("offcanvas resolucion (crear) 200", r.status_code == 200, r.status_code)
    r = api("get", f"{GAS}render-offcanvas/resolucion/?uuid={r1['uuid']}", ctx.admin)
    chk("offcanvas resolucion (editar) 200", r.status_code == 200, r.status_code)

    # =====================================================================
    # 2. Retenciones configuradas por proveedor (Contabilidad)
    # =====================================================================
    for tipo, pct in (("RETEFUENTE", "4.00"), ("RETEICA", "1.10")):
        r = api(
            "post",
            CFG,
            ctx.admin,
            json={
                "tipo_tercero": "PROVEEDOR",
                "nit_tercero": NIT_CON_RET,
                "tipo_retencion": tipo,
                "porcentaje_por_defecto": pct,
                "naturaleza": "COMPRA",
                "activa": True,
            },
        )
        chk(f"configuracion {tipo} {pct}% 201", r.status_code == 201, r.text[:200])

    # =====================================================================
    # 3. Alta de gasto: validaciones y calculo
    # =====================================================================
    def gasto(prov, res, n, **extra):
        return {
            "resolucion_dian": res["id"],
            "proveedor": prov.id,
            "fecha": FECHA,
            "numero_documento_proveedor": f"{TAG}-F{n}",
            "subtotal": "1000000",
            "descripcion": f"{TAG} gasto {n}",
            "categoria_contable": "SERVICIOS_PROFESIONALES",
            **extra,
        }

    base = gasto(p1, r1, 1)
    r = api("post", GAS, ctx.visor, json=base)
    chk("gasto VISOR POST 403", r.status_code == 403, r.status_code)
    r = api("post", GAS, None, json=base)
    chk("gasto anonimo POST 401", r.status_code == 401, r.status_code)
    sin_res = {k: v for k, v in base.items() if k != "resolucion_dian"}
    r = api("post", GAS, ctx.admin, json=sin_res)
    chk("gasto sin resolucion 400", r.status_code == 400, r.text[:150])
    r = api("post", GAS, ctx.admin, json={**base, "resolucion_dian": 999999999})
    chk("gasto con resolucion inexistente 404", r.status_code == 404, r.text[:150])
    r = api("post", GAS, ctx.admin, json={**base, "proveedor": 999999999})
    chk("gasto con proveedor inexistente 404", r.status_code == 404, r.text[:150])
    for subtotal in ("0", "-5000"):
        r = api("post", GAS, ctx.admin, json={**base, "subtotal": subtotal})
        chk(f"gasto con subtotal {subtotal} rechazado", r.status_code == 400, r.text[:150])
    r = api("post", GAS, ctx.admin, json={**base, "categoria_contable": "INVENTADA"})
    chk("gasto con categoria invalida rechazado", r.status_code == 400, r.text[:150])
    r = api(
        "post",
        GAS,
        ctx.admin,
        json={**base, "proyecto_uuid": "00000000-0000-0000-0000-000000000000"},
    )
    chk("gasto con proyecto inexistente 400", r.status_code == 400, r.text[:150])
    r = api("post", GAS, ctx.admin, json={k: v for k, v in base.items() if k != "fecha"})
    chk("gasto sin fecha rechazado", r.status_code == 400, r.text[:150])
    r = api("post", GAS, ctx.admin, json={**base, "fecha": f"{ANIO}-01-15"})
    chk(
        "gasto con fecha en periodo CERRADO rechazado",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "los rechazos no dejan gastos ni consumen consecutivos",
        _m("gastos.DocumentoSoporte").filter(proveedor__razon_social__startswith=TAG).count() == 0,
    )

    r = api("post", GAS, ctx.admin, json=base)
    if not chk("gasto POST 201", r.status_code == 201, r.text[:400]):
        return
    g1 = r.json()
    url_g1 = f"{GAS}{g1['uuid']}/"
    chk("consecutivo inicial = rango_desde", g1["consecutivo"] == 1, g1["consecutivo"])
    chk(
        "numero de documento = prefijo + consecutivo",
        g1["numero_documento_full"] == "GS 1",
        g1["numero_documento_full"],
    )
    chk(
        "retefuente 4% = 40000",
        _dec(g1["total_retefuente"]) == Decimal("40000.00"),
        g1["total_retefuente"],
    )
    chk(
        "reteica 1,10% = 11000",
        _dec(g1["total_reteica"]) == Decimal("11000.00"),
        g1["total_reteica"],
    )
    chk(
        "total neto = subtotal - retenciones",
        _dec(g1["total"]) == Decimal("949000.00"),
        g1["total"],
    )
    ret = _m("contabilidad.Retencion").filter(
        documento_origen_app="gastos",
        documento_origen_modelo="DocumentoSoporte",
        documento_origen_id=g1["id"],
    )
    chk(
        "2 retenciones de naturaleza COMPRA registradas",
        ret.count() == 2 and set(ret.values_list("naturaleza", flat=True)) == {"COMPRA"},
        list(ret.values_list("tipo", "naturaleza", "monto")),
    )
    r = api("post", GAS, ctx.admin, json=base)
    chk(
        "mismo numero de documento del mismo proveedor rechazado",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("post", GAS, ctx.admin, json=gasto(p2, r1, 1))
    if chk("el mismo numero con OTRO proveedor se acepta 201", r.status_code == 201, r.text[:300]):
        g2 = r.json()
        chk("consecutivo avanza a 2", g2["consecutivo"] == 2, g2["consecutivo"])
        chk(
            "proveedor sin configuracion: sin retenciones",
            _dec(g2["total_retefuente"]) == 0 and _dec(g2["total"]) == Decimal("1000000.00"),
            g2["total"],
        )
        chk(
            "proveedor sin configuracion: no crea filas de retencion",
            not _m("contabilidad.Retencion")
            .filter(documento_origen_app="gastos", documento_origen_id=g2["id"])
            .exists(),
        )
    r = api("post", GAS, ctx.admin, json={**gasto(p1, r1, 3), "proveedor": str(p1.uuid)})
    chk("proveedor por UUID tambien se acepta", r.status_code == 201, r.text[:200])

    # Cuadre: total neto + retenciones = subtotal para subtotales con centavos
    descuadres = []
    for i, subtotal in enumerate(("1234.57", "99999.99", "0.01", "333333.33", "777.77"), start=10):
        r = api("post", GAS, ctx.admin, json=gasto(p1, r1, i, subtotal=subtotal))
        if r.status_code != 201:
            descuadres.append((subtotal, r.status_code, r.text[:80]))
            continue
        d = r.json()
        suma = (
            _dec(d["total"])
            + _dec(d["total_retefuente"])
            + _dec(d["total_reteica"])
            + _dec(d["total_reteiva"])
        )
        if suma != _dec(subtotal):
            descuadres.append((subtotal, str(suma)))
    chk("total neto + retenciones = subtotal (centavos)", not descuadres, descuadres)

    # Rango agotado (resolucion 2: 1..2)
    r = api("post", GAS, ctx.admin, json=gasto(p2, r2, 20))
    chk("resolucion con rango 1-2: primer gasto 201", r.status_code == 201, r.text[:200])
    r = api("post", GAS, ctx.admin, json=gasto(p2, r2, 21))
    chk("resolucion con rango 1-2: segundo gasto 201", r.status_code == 201, r.text[:200])
    r = api("post", GAS, ctx.admin, json=gasto(p2, r2, 22))
    chk(
        "rango agotado: tercer gasto rechazado",
        r.status_code == 400 and "agotad" in r.text.lower(),
        f"{r.status_code} {r.text[:150]}",
    )

    # Resolucion con documentos: numeracion inmutable, no se elimina
    r = api("patch", url_r1, ctx.admin, json={"prefijo": "ZZ"})
    chk("con documentos no se cambia el prefijo", 400 <= r.status_code < 500, r.text[:150])
    r = api("get", url_r1 + "vista-previa-eliminacion/", ctx.admin)
    chk(
        "resolucion con documentos: la vista previa avisa y no borra",
        r.status_code == 200 and _m("gastos.ResolucionDIAN").filter(uuid=r1["uuid"]).exists(),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("delete", url_r1, ctx.visor)
    chk("eliminar resolucion VISOR 403", r.status_code == 403, r.status_code)

    # =====================================================================
    # 4. Lectura, filtros y pantallas
    # =====================================================================
    r = api("get", url_g1, ctx.visor)
    chk(
        "gasto GET VISOR 200",
        r.status_code == 200 and r.json()["uuid"] == g1["uuid"],
        r.status_code,
    )
    r = api("get", f"{GAS}?search={TAG}", ctx.admin)
    chk("listado con busqueda", r.status_code == 200 and r.json()["count"] >= 3, r.text[:150])
    r = api(
        "get",
        f"{GAS}?categoria_contable=SERVICIOS_PROFESIONALES&proveedor__numero_documento={NIT_CON_RET}",
        ctx.admin,
    )
    chk(
        "filtros por categoria y proveedor",
        r.status_code == 200 and r.json()["count"] >= 1,
        r.text[:150],
    )
    r = api("post", GAS + "dt/", ctx.admin, json={"draw": 1, "start": 0, "length": 10})
    chk("gastos dt 200", r.status_code == 200, r.text[:120])
    r = api("get", GAS + "summary/", ctx.admin)
    chk("summary 200", r.status_code == 200, f"{r.status_code} {r.text[:120]}")
    r = api("get", GAS + "exportar/", ctx.admin)
    chk(
        "exportar CSV 200",
        r.status_code == 200 and "csv" in r.headers.get("Content-Type", ""),
        r.status_code,
    )
    r = api("get", GAS + "import/plantilla/", ctx.admin)
    chk("plantilla de importacion 200", r.status_code == 200, r.status_code)
    for nombre, ruta in (
        ("crear", f"{GAS}render-offcanvas/crear/"),
        ("importar", f"{GAS}render-offcanvas/importar/"),
        ("editar", f"{GAS}render-offcanvas/editar/?uuid={g1['uuid']}"),
        ("detalle", f"{GAS}render-offcanvas/detalle/?uuid={g1['uuid']}"),
    ):
        r = api("get", ruta, ctx.admin)
        chk(f"offcanvas gasto {nombre} 200", r.status_code == 200, r.status_code)
    r = api("get", f"{GAS}render-offcanvas/editar/", ctx.admin)
    chk("offcanvas editar sin uuid 400", r.status_code == 400, r.status_code)
    r = api(
        "get",
        f"{GAS}render-offcanvas/detalle/?uuid=00000000-0000-0000-0000-000000000000",
        ctx.admin,
    )
    chk("offcanvas detalle uuid inexistente 404", r.status_code == 404, r.status_code)
    s = ctx.session(ctx.admin)
    r = s.get(ctx.url("/ui/gastos/tabla-documentos/"))
    chk("KPIs de gastos (UI) 200", r.status_code == 200, r.status_code)

    # =====================================================================
    # 5. Edicion
    # =====================================================================
    r = api("patch", url_g1, ctx.visor, json={"descripcion": "x"})
    chk("gasto VISOR PATCH 403", r.status_code == 403, r.status_code)
    r = api(
        "patch",
        url_g1,
        ctx.admin,
        json={"descripcion": f"{TAG} editada", "observaciones": "nota", "facturable": True},
    )
    chk("PATCH de descripcion/observaciones/facturable 200", r.status_code == 200, r.text[:200])
    g1b = _json(api("get", url_g1, ctx.admin))
    chk(
        "el PATCH persiste",
        g1b.get("observaciones") == "nota" and g1b.get("facturable") is True,
        g1b,
    )
    chk(
        "el PATCH no altera montos, consecutivo ni retenciones",
        g1b.get("total") == g1["total"]
        and g1b.get("consecutivo") == 1
        and g1b.get("total_retefuente") == g1["total_retefuente"],
    )
    r = api(
        "patch",
        url_g1,
        ctx.admin,
        json={"subtotal": "5", "total": "5", "consecutivo": 99, "anulado": True},
    )
    g1c = _json(api("get", url_g1, ctx.admin))
    chk(
        "subtotal, total, consecutivo y anulado son de solo lectura",
        g1c.get("subtotal") == g1b.get("subtotal")
        and g1c.get("total") == g1b.get("total")
        and g1c.get("consecutivo") == 1
        and g1c.get("anulado") is False,
        (r.status_code, g1c.get("subtotal"), g1c.get("anulado")),
    )
    r = api("patch", url_g1, ctx.admin, json={"categoria_contable": "INVENTADA"})
    chk("PATCH con categoria invalida rechazado", r.status_code == 400, r.text[:150])
    for campo, valor in (
        ("proveedor", p2.id),
        ("subtotal", "5"),
        ("fecha", f"{ANIO}-02-11"),
        ("resolucion_dian", r2["id"]),
    ):
        r = api("patch", url_g1, ctx.admin, json={campo: valor})
        chk(
            f"cambiar {campo} de un documento emitido se rechaza (no se descarta en silencio)",
            r.status_code == 400 and campo in r.text,
            f"{r.status_code} {r.text[:120]}",
        )
    g1d = _json(api("get", url_g1, ctx.admin))
    chk(
        "el documento sigue igual tras los rechazos",
        g1d.get("proveedor") == p1.id and g1d.get("subtotal") == g1["subtotal"],
    )
    formulario = {
        "resolucion_dian": r1["id"],
        "fecha": FECHA,
        "proveedor": p1.id,
        "numero_documento_proveedor": f"{TAG}-F1",
        "categoria_contable": "SERVICIOS_PROFESIONALES",
        "descripcion": f"{TAG} desde formulario",
        "observaciones": "",
        "subtotal": 1000000,
        "total": 949000,
        "movimiento_inventario_uuid": None,
        "proyecto_uuid": None,
        "facturable": True,
    }
    r = api("patch", url_g1, ctx.admin, json=formulario)
    chk(
        "el formulario de edicion (con los datos emitidos sin cambios) se acepta",
        r.status_code == 200,
        f"{r.status_code} {r.text[:200]}",
    )
    r = api(
        "patch",
        url_g1,
        ctx.admin,
        json={"movimiento_inventario_uuid": "00000000-0000-0000-0000-000000000000"},
    )
    chk(
        "PATCH con movimiento de inventario inexistente rechazado",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("patch", url_g1, ctx.admin, json={"numero_documento_proveedor": f"{TAG}-F1"})
    chk("PATCH al mismo numero propio es valido", r.status_code == 200, r.text[:150])
    r = api(
        "patch", url_g1, ctx.admin, json={"proyecto_uuid": "00000000-0000-0000-0000-000000000000"}
    )
    chk("PATCH con proyecto inexistente 400", r.status_code == 400, r.text[:150])

    # Numero de documento del proveedor duplicado en otro gasto del mismo proveedor
    r = api("get", f"{GAS}?search={TAG}&ordering=consecutivo", ctx.admin)
    otros = [
        x
        for x in _json(r).get("results", [])
        if x["uuid"] != g1["uuid"] and x["ds_vendedor"].endswith("con retenciones")
    ]
    if otros:
        r = api(
            "patch",
            f"{GAS}{otros[0]['uuid']}/",
            ctx.admin,
            json={"numero_documento_proveedor": f"{TAG}-F1"},
        )
        chk(
            "PATCH a un numero ya usado por el mismo proveedor rechazado",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )

    # Inventario: vinculacion valida
    prod = _m("inventario.Producto").create(
        codigo=f"{TAG}-P1", nombre=f"{TAG} producto", stock_actual=Decimal("0")
    )
    rm = api(
        "post",
        "/api/v1/inventario/movimientos/",
        ctx.admin,
        json={
            "tipo": "ENTRADA_AJUSTE",
            "observaciones": f"{TAG} stock de apoyo",
            "cantidad": "2",
            "costo_unitario": "1000",
            "producto": str(prod.uuid),
        },
    )
    if chk("movimiento de inventario de apoyo 201", rm.status_code == 201, rm.text[:200]):
        mov_uuid = rm.json().get("id") or rm.json().get("uuid")
        r = api("patch", url_g1, ctx.admin, json={"movimiento_inventario_uuid": mov_uuid})
        chk(
            "PATCH vincula un movimiento de inventario existente",
            r.status_code == 200,
            r.text[:150],
        )
        r = api("post", GAS, ctx.admin, json=gasto(p2, r1, 30, movimiento_inventario_uuid=mov_uuid))
        chk("POST con movimiento de inventario existente 201", r.status_code == 201, r.text[:200])

    # =====================================================================
    # 6. Proyecto: el costo del proyecto sigue al gasto
    # =====================================================================
    def costo(proy):
        proy.refresh_from_db()
        return _dec(proy.costo_gastos_real)

    r = api(
        "post",
        GAS,
        ctx.admin,
        json=gasto(p2, r1, 40, proyecto_uuid=str(proy_a.uuid), subtotal="2000000"),
    )
    if chk("gasto con proyecto 201", r.status_code == 201, r.text[:200]):
        g_proy = r.json()
        url_gp = f"{GAS}{g_proy['uuid']}/"
        chk(
            "el costo real del proyecto = subtotal del gasto",
            costo(proy_a) == Decimal("2000000.00"),
            costo(proy_a),
        )
        r = api("patch", url_gp, ctx.admin, json={"proyecto_uuid": str(proy_b.uuid)})
        chk("PATCH cambia de proyecto 200", r.status_code == 200, r.text[:150])
        chk(
            "el costo se mueve de proyecto A a B",
            costo(proy_a) == 0 and costo(proy_b) == Decimal("2000000.00"),
            (costo(proy_a), costo(proy_b)),
        )
        r = api("patch", url_gp, ctx.admin, json={"proyecto_uuid": None})
        chk(
            "PATCH desvincula el proyecto",
            r.status_code == 200 and costo(proy_b) == 0,
            (r.status_code, costo(proy_b)),
        )
        api("patch", url_gp, ctx.admin, json={"proyecto_uuid": str(proy_a.uuid)})
        chk("re-vincular devuelve el costo", costo(proy_a) == Decimal("2000000.00"), costo(proy_a))
        r = api("post", url_gp + "anular/", ctx.admin, json={"motivo": f"{TAG} prueba"})
        chk("anular un gasto de proyecto 200", r.status_code == 200, r.text[:150])
        chk("el gasto anulado sale del costo del proyecto", costo(proy_a) == 0, costo(proy_a))

    # =====================================================================
    # 7. Periodo contable cerrado: ni editar ni anular
    # =====================================================================
    r = api("post", GAS, ctx.admin, json=gasto(p2, r1, 50, fecha=f"{ANIO}-03-05"))
    if chk("gasto de marzo 201", r.status_code == 201, r.text[:200]):
        g_mar = r.json()
        url_gm = f"{GAS}{g_mar['uuid']}/"
        _m("contabilidad.PeriodoContable").filter(periodo=f"{ANIO}-03").update(estado="CERRADO")
        r = api("patch", url_gm, ctx.admin, json={"descripcion": "cambio en periodo cerrado"})
        chk("editar en periodo cerrado rechazado", 400 <= r.status_code < 500, r.status_code)
        r = api("post", url_gm + "anular/", ctx.admin, json={"motivo": "x"})
        chk("anular en periodo cerrado rechazado", 400 <= r.status_code < 500, r.status_code)
        from apps.contabilidad.guarda import reapertura_autorizada

        with reapertura_autorizada():
            _m("contabilidad.PeriodoContable").filter(periodo=f"{ANIO}-03").update(estado="ABIERTO")

    # =====================================================================
    # 8. Contabilidad (Modelo Pull): el gasto vigente se contabiliza, el anulado no
    # =====================================================================
    from apps.contabilidad.integracion.excepciones import AsientoYaExisteError
    from apps.contabilidad.integracion.extractores.gastos import ExtractorGastos

    def contabilizar_mios() -> dict:
        """Como `contabilizar_pendientes()` pero solo con los documentos de este smoke: al
        correr todos los smokes juntos hay gastos pendientes de otros y sus asientos quedarian
        huerfanos cuando su smoke borre el documento."""
        extractor = ExtractorGastos()
        resultado = {"contabilizados": 0, "omitidos": 0, "errores": []}
        for dto in extractor.extraer_pendientes():
            if dto.documento_origen.id not in vistos:
                continue
            try:
                extractor.contabilizador.contabilizar(dto)
                resultado["contabilizados"] += 1
            except AsientoYaExisteError:
                resultado["omitidos"] += 1
            except Exception as exc:  # noqa: BLE001 - se reporta en el check
                resultado["errores"].append((dto.documento_origen.numero, str(exc)))
        return resultado

    stats = contabilizar_mios()
    chk(
        "contabilizar gastos sin errores",
        stats["contabilizados"] >= 1 and not stats["errores"],
        stats,
    )
    asientos = _m("contabilidad.AsientoContable").filter(
        documento_origen_app="gastos",
        documento_origen_modelo="DocumentoSoporte",
        documento_origen_id=g1["id"],
    )
    chk("el gasto genera un asiento", asientos.count() == 1, asientos.count())
    asiento = asientos.first()
    if asiento:
        lineas = {m.cuenta_codigo: (m.debe, m.haber) for m in asiento.movimientos.all()}
        chk(
            "el asiento cuadra",
            asiento.debe_total == asiento.haber_total
            and asiento.debe_total == Decimal("1000000.00"),
            (asiento.debe_total, asiento.haber_total),
        )
        chk(
            "lineas: gasto al debe, retenciones y CxP al haber",
            sum(d for d, _h in lineas.values()) == Decimal("1000000.00")
            and sum(h for _d, h in lineas.values()) == Decimal("1000000.00"),
            lineas,
        )
    chk(
        "el gasto anulado no se contabiliza",
        not _m("contabilidad.AsientoContable")
        .filter(documento_origen_app="gastos", documento_origen_id=g_proy["id"])
        .exists()
        if "g_proy" in dir()
        else True,
    )
    stats2 = contabilizar_mios()
    chk(
        "contabilizar de nuevo es idempotente",
        _m("contabilidad.AsientoContable")
        .filter(documento_origen_app="gastos", documento_origen_id=g1["id"])
        .count()
        == 1,
        stats2,
    )

    r = api("patch", url_g1, ctx.admin, json={"categoria_contable": "COMBUSTIBLE"})
    chk(
        "un gasto ya contabilizado no cambia de categoria contable",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )

    # =====================================================================
    # 9. Anulacion y eliminacion
    # =====================================================================
    r = api("post", url_g1 + "anular/", ctx.visor, json={"motivo": "x"})
    chk("anular VISOR 403", r.status_code == 403, r.status_code)
    r = api("post", url_g1 + "anular/", ctx.admin, json={})
    chk("anular sin motivo 400", r.status_code == 400, r.status_code)
    r = api("get", url_g1 + "vista-previa-eliminacion/", ctx.admin)
    chk(
        "gasto activo y contabilizado: la vista previa lista lo que se borra y no borra",
        r.status_code == 200 and _m("gastos.DocumentoSoporte").filter(id=g1["id"]).exists(),
        f"{r.status_code} {r.text[:150]}",
    )

    # un gasto sin contabilizar para el ciclo completo de anulacion
    r = api("post", GAS, ctx.admin, json=gasto(p1, r1, 60))
    if chk("gasto para anular 201", r.status_code == 201, r.text[:200]):
        ga = r.json()
        url_ga = f"{GAS}{ga['uuid']}/"
        r = api("post", url_ga + "anular/", ctx.admin, json={"motivo": f"{TAG} duplicado"})
        chk("anular 200", r.status_code == 200, r.text[:150])
        gb = _json(api("get", url_ga, ctx.admin))
        chk(
            "queda anulado, inactivo y con fecha de anulacion",
            gb.get("anulado") is True
            and gb.get("activo") is False
            and bool(gb.get("fecha_anulacion")),
            gb,
        )
        r = api("post", url_ga + "anular/", ctx.admin, json={"motivo": "otra vez"})
        chk("anular dos veces rechazado", r.status_code == 400, r.status_code)
        neto = sum(
            (
                m.monto
                for m in _m("contabilidad.Retencion").filter(
                    documento_origen_app="gastos", documento_origen_id=ga["id"]
                )
            ),
            Decimal("0"),
        )
        chk("las retenciones del gasto anulado quedan en neto cero", neto == 0, neto)
        chk(
            "el gasto anulado muestra retenciones en cero",
            _dec(gb.get("total_retefuente", 0)) == 0 and _dec(gb.get("total_reteica", 0)) == 0,
            (gb.get("total_retefuente"), gb.get("total_reteica")),
        )
        r = api("patch", url_ga, ctx.admin, json={"descripcion": "x"})
        chk("un gasto anulado no se edita", 400 <= r.status_code < 500, r.status_code)
        r = api("delete", url_ga, ctx.visor)
        chk("eliminar VISOR 403", r.status_code == 403, r.status_code)
        r = api("delete", url_ga, ctx.admin)
        chk(
            "eliminar un gasto anulado 204",
            r.status_code in (200, 204),
            f"{r.status_code} {r.text[:150]}",
        )
        chk("el gasto eliminado da 404", api("get", url_ga, ctx.admin).status_code == 404)
        chk(
            "eliminar no deja retenciones huerfanas",
            not _m("contabilidad.Retencion")
            .filter(documento_origen_app="gastos", documento_origen_id=ga["id"])
            .exists(),
        )

    # gasto contabilizado: anularlo/eliminarlo no deja el asiento huerfano
    r = api(
        "post", url_g1 + "anular/", ctx.admin, json={"motivo": f"{TAG} anulacion de contabilizado"}
    )
    chk(
        "anular un gasto contabilizado: respuesta explicita",
        r.status_code in (200, 400, 409),
        f"{r.status_code} {r.text[:200]}",
    )
    r = api("delete", url_g1, ctx.admin)
    chk(
        "eliminar un gasto contabilizado -> 200 (cascada)",
        r.status_code == 200,
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "el gasto y su asiento se borran juntos (sin asiento huerfano)",
        not _m("gastos.DocumentoSoporte").filter(id=g1["id"]).exists()
        and not _m("contabilidad.AsientoContable")
        .filter(documento_origen_app="gastos", documento_origen_id=g1["id"])
        .exists(),
    )

    # Resolucion de usar y tirar: borrarla conserva el gasto con su numero
    r = api(
        "post",
        RES,
        ctx.admin,
        json={**res_payload, "numero_resolucion": f"{TAG}-DEL", "prefijo": "GD", "vigente": False},
    )
    if chk("resolucion de prueba 201", r.status_code == 201, r.text[:200]):
        rd = r.json()
        r = api("post", GAS, ctx.admin, json=gasto(p1, rd, 70))
        if chk("gasto de la resolucion de prueba 201", r.status_code == 201, r.text[:200]):
            gd = r.json()
            numero = _json(api("get", f"{GAS}{gd['uuid']}/", ctx.admin)).get("numero_documento")
            r = api("delete", f"{RES}{rd['uuid']}/", ctx.admin)
            chk(
                "DELETE resolucion con gastos -> 200",
                r.status_code == 200,
                f"{r.status_code} {r.text[:150]}",
            )
            conservado = _json(api("get", f"{GAS}{gd['uuid']}/", ctx.admin))
            chk(
                "el gasto se conserva con su numero, sin la resolucion",
                conservado.get("numero_documento") == numero
                and conservado.get("resolucion_dian") is None,
                (numero, conservado.get("numero_documento"), conservado.get("resolucion_dian")),
            )

    # =====================================================================
    # 10. Importacion masiva CSV
    # =====================================================================
    csv = (
        "proveedor_nit,numero_resolucion,fecha,subtotal,numero_documento_proveedor,categoria_contable,descripcion\n"
        f"{NIT_CON_RET},{TAG}-1,{FECHA},500000,{TAG}-IMP1,HONORARIOS,{TAG} importado 1\n"
        f"{NIT_SIN_RET},{TAG}-1,{FECHA},250000,{TAG}-IMP2,HONORARIOS,{TAG} importado 2\n"
        f"99999999999,{TAG}-1,{FECHA},100000,{TAG}-IMP3,HONORARIOS,proveedor inexistente\n"
        f"{NIT_SIN_RET},{TAG}-1,{FECHA},-5,{TAG}-IMP4,HONORARIOS,subtotal negativo\n"
    ).encode()
    s = ctx.session(ctx.admin)
    r = s.post(
        ctx.url(GAS + "import/preview/"),
        files={"file": (f"{TAG}_gastos.csv", csv, "text/csv")},
        headers=s.csrf_headers,
    )
    if chk("importacion: preview 200", r.status_code == 200, r.text[:200]):
        lote = r.json()
        chk(
            "preview: 4 filas leidas, aun sin validar",
            (lote["rows_total"], lote["status"]) == (4, "PREVIEW"),
            lote,
        )
        r = ctx.api("post", GAS + "import/commit/", ctx.visor, json={"batch_uuid": lote["uuid"]})
        chk("importacion: commit VISOR 403", r.status_code == 403, r.status_code)
        r = ctx.api("post", GAS + "import/commit/", ctx.admin, json={"batch_uuid": lote["uuid"]})
        chk(
            "importacion: commit sin validar antes rechazado (409)",
            r.status_code == 409,
            f"{r.status_code} {r.text[:150]}",
        )
        r = ctx.api("post", GAS + "import/validate/", ctx.admin, json={"batch_uuid": lote["uuid"]})
        chk("importacion: validate 200", r.status_code == 200, r.text[:200])
        if r.status_code == 200:
            val = r.json()
            chk(
                "validate: 2 filas validas y 2 invalidas",
                (val["rows_valid"], val["rows_invalid"]) == (2, 2),
                val,
            )
        r = ctx.api("post", GAS + "import/commit/", ctx.admin, json={"batch_uuid": lote["uuid"]})
        if chk("importacion: commit 200", r.status_code == 200, r.text[:300]):
            fin = r.json()
            chk("commit crea solo las filas validas", fin["rows_created"] == 2, fin)
            importados = _m("gastos.DocumentoSoporte").filter(
                numero_documento_proveedor__startswith=f"{TAG}-IMP"
            )
            for d in importados:
                vistos.add(d.id)
            chk(
                "los importados tienen consecutivo y total neto",
                all(d.consecutivo and d.total > 0 for d in importados) and importados.count() == 2,
                importados.count(),
            )
            con_ret = importados.filter(proveedor=p1).first()
            chk(
                "el importado del proveedor con retenciones las aplica (mismo calculo que el alta manual)",
                con_ret is not None
                and con_ret.total == Decimal("474500.00")
                and con_ret.total_retefuente == Decimal("20000.00"),
                con_ret and (con_ret.total, con_ret.total_retefuente),
            )
            r = ctx.api(
                "post", GAS + "import/commit/", ctx.admin, json={"batch_uuid": lote["uuid"]}
            )
            chk(
                "commit repetido no duplica",
                importados.count() == 2,
                f"{r.status_code} {importados.count()}",
            )
        r = ctx.api("get", f"{GAS}import/{lote['uuid']}/", ctx.admin)
        chk("importacion: estado del lote 200", r.status_code == 200, r.status_code)
        r = ctx.api("get", f"{GAS}import/{lote['uuid']}/rows/?status=INVALID", ctx.admin)
        chk(
            "importacion: filas invalidas con motivo",
            r.status_code == 200 and r.json()["count"] == 2,
            r.text[:150],
        )
    r = s.post(
        ctx.url(GAS + "import/preview/"),
        files={"file": ("x.txt", b"hola", "text/plain")},
        headers=s.csrf_headers,
    )
    chk("importacion: extension no soportada 415", r.status_code == 415, r.status_code)
    r = ctx.api("get", f"{GAS}import/00000000-0000-0000-0000-000000000000/", ctx.admin)
    chk("importacion: lote inexistente 404", r.status_code == 404, r.status_code)
    _ = Q
