"""
CRUD y flujo secuencial de Cotizaciones por la API:

    cotizacion BORRADOR (items, totales con AIU/IVA) -> edicion -> solicitar aprobacion
    (Centro de Aprobaciones) -> generar PDF (ENVIADA) -> aprobar -> convertir a venta /
    a proyecto -> facturar (barrera fiscal) -> rechazar / archivar -> historial -> borrado.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\cotizaciones_flujo.py

Todo lo creado lleva CTZSMK (clientes) y se borra por ORM al final.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from django.apps import apps

TAG = "CTZSMK"
COT = "/api/v1/cotizaciones/"
ITEMS = "/api/v1/cotizaciones/items/"
APR = "/api/v1/dashboard/aprobaciones/"
HOY = dt.date.today()
DOC_C = "96200001"
OTRO_ADMIN_EMAIL = f"{TAG}-otro-admin@sintel.local".lower()


def _m(label):
    return apps.get_model(label)._default_manager


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def _limpiar():
    uuids = list(
        _m("cotizaciones.Cotizacion")
        .filter(cliente__razon_social__startswith=TAG)
        .values_list("uuid", flat=True)
    )
    codigos = list(
        _m("cotizaciones.Cotizacion")
        .filter(cliente__razon_social__startswith=TAG)
        .values_list("codigo_unico", flat=True)
    )
    for soporte in _m("cotizaciones.CotizacionSoporteAprobacion").filter(
        cotizacion__uuid__in=uuids
    ):
        soporte.archivo.delete(save=False)
    consultas = [
        lambda: _m("approvals.SolicitudAprobacion").filter(objeto_uuid__in=uuids),
        # PLAN_SSOT_PAGOS_FACTURACION.md Fase 4 / hallazgo A7 (2026-10-30): el motor generico
        # de aprobaciones ya no permite aprobador == solicitante -- "aprobar" el admin propio
        # del smoke necesita un segundo ADMIN (ver run()). Su Perfil queda PROTECT por si
        # aprueba algo y el borrado del usuario reventaria sin esto.
        lambda: _m("usuarios.User").filter(email=OTRO_ADMIN_EMAIL),
        lambda: _m("contabilidad.Retencion").filter(
            documento_origen_app="ventas",
            documento_origen_id__in=list(
                _m("ventas.Venta").filter(cotizacion_uuid__in=uuids).values_list("id", flat=True)
            ),
        ),
        lambda: _m("ventas.Venta").filter(cotizacion_uuid__in=uuids),
        lambda: _m("facturas.Factura").filter(cotizacion_uuid__in=uuids),
        lambda: _m("proyectos.Proyecto").filter(codigo__in=[f"PRJ-COT-{c}" for c in codigos]),
        lambda: _m("cotizaciones.Cotizacion").filter(uuid__in=uuids),
        lambda: _m("clientes.Cliente").filter(razon_social__startswith=TAG),
        lambda: _m("cotizaciones.PlantillaCotizacion").filter(nombre__startswith=TAG),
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


def _item(tipo="PRODUCTO", **extra):
    return {
        "tipo_item": tipo,
        "descripcion": f"{TAG} {tipo.lower()}",
        "unidad": "UND",
        "cantidad": "2",
        "costo_unitario": "1000",
        "porcentaje_utilidad": "50",
        "orden": 1,
        **extra,
    }


def run(ctx):
    ctx.cleanup(_limpiar)
    _limpiar()

    api = ctx.api
    chk = ctx.check
    admin, visor = ctx.admin, ctx.visor
    # Hallazgo A7 (2026-10-30): el motor generico de aprobaciones ya no permite
    # aprobador == solicitante -- un segundo ADMIN para aprobar de verdad la
    # solicitud que crea `admin` mas abajo. `get_or_create` en el manager base deja
    # `username` vacio (colisiona con su UNIQUE) -- hay que pasar por `create_user`,
    # que lo genera solo.
    from django.contrib.auth import get_user_model

    otro_admin = get_user_model().objects.filter(email__iexact=OTRO_ADMIN_EMAIL).first()
    if otro_admin is None:
        otro_admin = get_user_model().objects.create_user(
            email=OTRO_ADMIN_EMAIL, password=ctx._clave, rol="ADMIN"
        )
    Cot = _m("cotizaciones.Cotizacion")

    cli = _m("clientes.Cliente").create(
        razon_social=f"{TAG} cliente", tipo_documento="CC", numero_documento=DOC_C, activo=True
    )
    inactivo = _m("clientes.Cliente").create(
        razon_social=f"{TAG} inactivo",
        tipo_documento="CC",
        numero_documento="96200002",
        activo=False,
    )
    Config = _m("cotizaciones.ConfiguracionCotizacion")
    config = Config.filter(es_activo=True).first() or Config.first()
    if config is None:
        config = Config.create(
            nombre_configuracion=f"{TAG} config",
            es_activo=True,
            dias_validez=15,
            prefijo_secuencia="CTZ-",
            sufijo_secuencia="",
            semilla_inicial=1,
            ultimo_numero=0,
        )
        ctx.cleanup(lambda: Config.filter(nombre_configuracion__startswith=TAG).delete())
    ultimo_numero = config.ultimo_numero if config else None
    if config is not None:
        ctx.cleanup(lambda: Config.filter(pk=config.pk).update(ultimo_numero=ultimo_numero))

    # ---- 0. Acceso ----
    chk("anonimo lista -> 401", api("GET", COT).status_code == 401)
    chk("VISOR lista -> 200", api("GET", COT, visor).status_code == 200)
    chk("VISOR crear -> 403", api("POST", COT, visor, json={"cliente": cli.id}).status_code == 403)

    # ---- 1. Alta ----
    cuerpo = {
        "cliente": str(cli.uuid),
        "configuracion": config.id,
        "fecha_emision": str(HOY),
        "iva_porcentaje": "19",
        "porcentaje_aiu_admin": "10",
        "porcentaje_aiu_imprevistos": "0",
        "porcentaje_aiu_utilidad": "5",
        "items": [_item("PRODUCTO"), _item("SERVICIO", orden=2)],
    }
    r = api("POST", COT, admin, json=cuerpo)
    chk("crear cotizacion -> 201", r.status_code == 201, r.text[:300])
    d = _json(r)
    uc = d.get("uuid")
    if not uc:
        print("   sin cotizacion base: se omite el resto")
        return
    # Sin la marca `aplica_aiu`, los % AIU deducen la modalidad AIU (regla 2026-11-30: IVA solo sobre
    # la utilidad): 2 items x 3000 = 6000; A 10 % = 600; U 5 % = 300; IVA 19 % de 300 = 57 -> 6957
    chk("estado BORRADOR", d.get("estado") == "BORRADOR", d.get("estado"))
    chk(
        "total con AIU (IVA solo sobre la utilidad) = 6957.00",
        d.get("total_con_impuestos") == "6957.00",
        d.get("total_con_impuestos"),
    )
    chk("modalidad AIU deducida", d.get("aplica_aiu") is True, d.get("aplica_aiu"))

    # Modalidad explicita: con la marca, plantilla «Cotizacion con AIU»; apagada, sin AIU
    for marca, total, ambito in ((True, "6957.00", "AIU"), (False, "7140.00", None)):
        r = api("POST", COT, admin, json={**cuerpo, "aplica_aiu": marca})
        dx = _json(r)
        chk(f"crear aplica_aiu={marca} -> 201", r.status_code == 201, r.text[:300])
        chk(
            f"aplica_aiu={marca}: total {total}",
            dx.get("total_con_impuestos") == total,
            dx.get("total_con_impuestos"),
        )
        amb = (dx.get("plantilla_snapshot") or {}).get("ambito")
        chk(
            f"aplica_aiu={marca}: plantilla {ambito or 'normal'}",
            amb == ambito if ambito else amb != "AIU",
            amb,
        )
        if dx.get("uuid"):
            r = api("DELETE", f"{COT}{dx['uuid']}/", admin)
            chk(f"borrar la de aplica_aiu={marca} -> 200", r.status_code == 200, r.status_code)
    chk("2 items", len(d.get("items", [])) == 2)
    cot = Cot.get(uuid=uc)
    URL = f"{COT}{uc}/"

    for etiqueta, parche in (
        ("cliente inactivo", {"cliente": str(inactivo.uuid)}),
        ("cliente inexistente", {"cliente": "00000000-0000-0000-0000-000000000000"}),
        ("sin cliente", {"cliente": None}),
        ("iva negativo", {"iva_porcentaje": "-5"}),
        ("iva 500", {"iva_porcentaje": "500"}),
        ("aiu negativo", {"porcentaje_aiu_admin": "-1"}),
        ("aiu 200", {"porcentaje_aiu_utilidad": "200"}),
        ("AIU con IVA 0", {"aplica_aiu": True, "iva_porcentaje": "0"}),
        ("AIU con IVA 5", {"aplica_aiu": True, "iva_porcentaje": "5"}),
        ("AIU sin utilidad", {"aplica_aiu": True, "porcentaje_aiu_utilidad": "0"}),
        ("fecha invalida", {"fecha_emision": "2026-13-45"}),
        ("dias negativos", {"dias_totales": -3}),
        ("item cantidad 0", {"items": [_item(cantidad="0")]}),
        ("item cantidad negativa", {"items": [_item(cantidad="-1")]}),
        ("item costo negativo", {"items": [_item(costo_unitario="-10")]}),
        ("item utilidad negativa", {"items": [_item(porcentaje_utilidad="-10")]}),
        ("item tipo invalido", {"items": [_item(tipo_item="XX")]}),
        ("item cantidad no numerica", {"items": [_item(cantidad="abc")]}),
        ("item monto desmesurado", {"items": [_item(costo_unitario="9999999999999")]}),
    ):
        r = api("POST", COT, admin, json={**cuerpo, **parche})
        chk(
            f"crear {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:200]}",
        )
    chk(
        "los rechazos no dejan cotizaciones",
        Cot.filter(cliente=cli).count() == 1,
        Cot.filter(cliente=cli).count(),
    )

    # ---- 2. Lectura ----
    chk("detalle -> 200", api("GET", URL, admin).status_code == 200)
    chk(
        "uuid inexistente -> 404",
        api("GET", f"{COT}00000000-0000-0000-0000-000000000000/", admin).status_code == 404,
    )
    chk("uuid basura -> 404", api("GET", f"{COT}zz/", admin).status_code == 404)
    for qs in (
        "search=CTZSMK",
        "estado=BORRADOR",
        "estado=ZZ",
        "ordering=-fecha_emision",
        "page=0",
        "page_size=-1",
    ):
        r = api("GET", f"{COT}?{qs}", admin)
        chk(f"lista ?{qs}: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")
    chk("historial -> 200", api("GET", URL + "historial/", admin).status_code == 200)
    chk("exportar-pdf -> 200", api("GET", URL + "exportar-pdf/", admin).status_code == 200)
    chk("recalcular -> 200", api("POST", URL + "recalcular/", admin).status_code == 200)

    # ---- 3. Edicion en BORRADOR ----
    for parche in ({"iva_porcentaje": "0"}, {"porcentaje_aiu_utilidad": "0"}):
        r = api("PATCH", URL, admin, json=parche)
        chk(f"AIU: PATCH {parche} -> 4xx", 400 <= r.status_code < 500, f"{r.status_code}")
    r = api("PATCH", URL, admin, json={"aplica_aiu": False, "iva_porcentaje": "0"})
    chk("PATCH sin AIU e IVA 0 -> 200", r.status_code == 200, r.text[:200])
    chk(
        "sin AIU ni IVA = 6000.00",
        _json(r).get("total_con_impuestos") == "6000.00",
        _json(r).get("total_con_impuestos"),
    )
    r = api("PATCH", URL, admin, json={"aplica_aiu": True})
    chk(
        "volver a AIU sin decir el IVA -> 19 y 6957.00",
        _json(r).get("iva_porcentaje") == "19.00"
        and _json(r).get("total_con_impuestos") == "6957.00",
        (_json(r).get("iva_porcentaje"), _json(r).get("total_con_impuestos")),
    )
    r = api("GET", URL + "render-offcanvas/detalle/", admin)
    chk(
        "detalle: IVA 57 solo sobre la utilidad",
        r.status_code == 200
        and "sobre la utilidad" in r.text
        and 'id="cot-det-iva">$57<' in r.text,
        r.status_code,
    )
    r = api("PATCH", URL, admin, json={"estado": "APROBADA"})
    chk(
        "PATCH estado: no cambia el estado",
        Cot.get(uuid=uc).estado == "BORRADOR" and r.status_code < 500,
    )
    for campo, valor in (
        ("numero_cotizacion", "HACK"),
        ("codigo_unico", "HACK"),
        ("total_con_impuestos", "1"),
    ):
        antes = getattr(Cot.get(uuid=uc), campo)
        r = api("PATCH", URL, admin, json={campo: valor})
        chk(
            f"PATCH {campo} no cambia",
            getattr(Cot.get(uuid=uc), campo) == antes and r.status_code < 500,
        )
    chk(
        "PATCH VISOR -> 403",
        api("PATCH", URL, visor, json={"iva_porcentaje": "5"}).status_code == 403,
    )
    # items sueltos
    r = api("POST", ITEMS, admin, json={**_item("PRODUCTO", orden=3), "cotizacion": cot.id})
    chk("crear item suelto -> 201", r.status_code == 201, r.text[:200])
    ui = _json(r).get("uuid")
    chk(
        "total tras item suelto = 10435.50 (9000 + A/U 15 % + IVA 19 % de la U)",
        Cot.get(uuid=uc).total_con_impuestos == Decimal("10435.50"),
        Cot.get(uuid=uc).total_con_impuestos,
    )
    if ui:
        r = api("PATCH", f"{ITEMS}{ui}/", admin, json={"cantidad": "-3"})
        chk(
            "item cantidad negativa -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
        r = api("PATCH", f"{ITEMS}{ui}/", admin, json={"cantidad": "4"})
        chk("item PATCH cantidad -> 200", r.status_code == 200, r.text[:150])
        chk("item VISOR DELETE -> 403", api("DELETE", f"{ITEMS}{ui}/", visor).status_code == 403)
        chk("item DELETE -> 204", api("DELETE", f"{ITEMS}{ui}/", admin).status_code == 204)
    chk("quedan 2 items", Cot.get(uuid=uc).items.count() == 2)
    chk(
        "el total vuelve a 6957.00 al borrar el item suelto",
        Cot.get(uuid=uc).total_con_impuestos == Decimal("6957.00"),
        Cot.get(uuid=uc).total_con_impuestos,
    )

    # ---- 4. Gate de aprobacion -> PDF -> ENVIADA ----
    r = api("POST", URL + "generar-pdf/", admin)
    chk(
        "generar-pdf sin aprobacion administrativa -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    for accion in ("aprobar", "rechazar", "archivar"):
        r = api("POST", f"{URL}{accion}/", admin)
        chk(
            f"{accion} desde BORRADOR -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    chk(
        "volver-a-borrador desde BORRADOR es idempotente",
        api("POST", URL + "volver-a-borrador/", admin).status_code < 500,
    )
    chk(
        "VISOR solicitar-aprobacion -> 403",
        api("POST", URL + "solicitar-aprobacion/", visor).status_code == 403,
    )
    r = api("POST", URL + "solicitar-aprobacion/", admin)
    chk(
        "solicitar-aprobacion -> 2xx", 200 <= r.status_code < 300, f"{r.status_code} {r.text[:200]}"
    )
    r = api("POST", URL + "solicitar-aprobacion/", admin)
    chk(
        "solicitar-aprobacion repetida: sin 5xx",
        r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("PATCH", URL, admin, json={"dias_totales": 9})
    chk(
        "con aprobacion pendiente no se edita -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    solicitud = (
        _m("approvals.SolicitudAprobacion").filter(objeto_uuid=uc, estado="PENDIENTE").first()
    )
    if not chk("SolicitudAprobacion PENDIENTE creada", solicitud is not None):
        return
    chk(
        "aprobar solicitud VISOR -> 403",
        api("POST", f"{APR}{solicitud.uuid}/aprobar/", visor, json={"observacion": TAG}).status_code
        == 403,
    )
    r = api("POST", f"{APR}{solicitud.uuid}/aprobar/", otro_admin, json={"observacion": TAG})
    chk("aprobar solicitud -> 200", r.status_code == 200, r.text[:200])
    r = api("POST", URL + "generar-pdf/", admin)
    chk("generar-pdf -> 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
    chk("estado ENVIADA", Cot.get(uuid=uc).estado == "ENVIADA", Cot.get(uuid=uc).estado)
    r = api("PATCH", URL, admin, json={"dias_totales": 9})
    chk("PATCH en ENVIADA -> 4xx", 400 <= r.status_code < 500, f"{r.status_code}")
    r = api("POST", ITEMS, admin, json={**_item(), "cotizacion": cot.id})
    chk(
        "item nuevo en ENVIADA -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "convertir-a-venta desde ENVIADA -> 4xx",
        400 <= api("POST", URL + "convertir-a-venta/", admin).status_code < 500,
    )
    chk(
        "convertir-a-proyecto desde ENVIADA -> 4xx",
        400 <= api("POST", URL + "convertir-a-proyecto/", admin).status_code < 500,
    )

    # ---- 5. Aprobacion del cliente y conversiones ----
    chk("VISOR aprobar -> 403", api("POST", URL + "aprobar/", visor).status_code == 403)
    r = api("POST", URL + "aprobar/", admin, json={"motivo": TAG})
    chk("aprobar -> 200", r.status_code == 200, r.text[:200])
    chk(
        "aprobar de nuevo (idempotente) -> 200",
        api("POST", URL + "aprobar/", admin).status_code == 200,
    )
    chk(
        "rechazar desde APROBADA -> 4xx",
        400 <= api("POST", URL + "rechazar/", admin).status_code < 500,
    )
    r = api("POST", URL + "convertir-a-venta/", admin)
    chk("convertir-a-venta -> 201", r.status_code == 201, r.text[:200])
    venta = _json(r)
    chk(
        "venta con el total de la cotizacion",
        venta.get("total_neto") == "6957.00",
        venta,
    )
    r2 = api("POST", URL + "convertir-a-venta/", admin)
    chk(
        "convertir-a-venta repetido -> 200 misma venta",
        r2.status_code == 200 and _json(r2).get("uuid") == venta.get("uuid"),
        r2.text[:150],
    )
    chk("una sola venta", _m("ventas.Venta").filter(cotizacion_uuid=uc).count() == 1)
    r = api("POST", URL + "convertir-a-proyecto/", admin)
    chk("convertir-a-proyecto -> 200", r.status_code == 200, r.text[:200])
    r2 = api("POST", URL + "convertir-a-proyecto/", admin)
    chk(
        "convertir-a-proyecto repetido -> mismo proyecto",
        r2.status_code == 200 and _json(r2).get("uuid") == _json(r).get("uuid"),
        r2.text[:150],
    )
    r = api("POST", URL + "facturar-venta/", admin)
    chk(
        "facturar-venta: barrera fiscal sin 5xx",
        r.status_code < 500,
        f"{r.status_code} {r.text[:200]}",
    )
    chk(
        "vista previa de borrar una cotizacion APROBADA -> 200",
        api("GET", URL + "vista-previa-eliminacion/", admin).status_code == 200,
    )

    # ---- 6. Cierre administrativo ----
    r = api("POST", URL + "archivar/", admin)
    chk("archivar -> 200", r.status_code == 200, r.text[:200])
    chk(
        "archivada es terminal: volver-a-borrador -> 4xx",
        400 <= api("POST", URL + "volver-a-borrador/", admin).status_code < 500,
    )
    chk(
        "PATCH en ARCHIVADA -> 4xx",
        400 <= api("PATCH", URL, admin, json={"dias_totales": 9}).status_code < 500,
    )
    hist = _json(api("GET", URL + "historial/", admin))
    nuevos = [h.get("estado_nuevo") for h in hist] if isinstance(hist, list) else []
    chk(
        "historial registra ENVIADA -> APROBADA -> ARCHIVADA",
        set(nuevos) == {"ENVIADA", "APROBADA", "ARCHIVADA"} and len(nuevos) == 3,
        nuevos,
    )

    # ---- 7. Rechazo y borrado de otra cotizacion ----
    r = api("POST", COT, admin, json={**cuerpo, "items": [_item()]})
    u2 = _json(r).get("uuid")
    if u2:
        U2 = f"{COT}{u2}/"
        chk("VISOR DELETE -> 403", api("DELETE", U2, visor).status_code == 403)
        chk("DELETE en BORRADOR -> 200", api("DELETE", U2, admin).status_code == 200)
        chk("ya no existe", not Cot.filter(uuid=u2).exists())
        chk("DELETE de nuevo -> 404", api("DELETE", U2, admin).status_code == 404)

    # ---- 7b. Aprobacion por el cliente con orden de compra, desde BORRADOR ----
    utilidades = ["0.00", "68.04"]
    items = [_item(porcentaje_utilidad=u, orden=n) for n, u in enumerate(utilidades, 1)]
    r = api("POST", COT, admin, json={**cuerpo, "items": items})
    u3 = _json(r).get("uuid")
    if u3:
        U3 = f"{COT}{u3}/"
        cambios = [{"id": i["id"], "descripcion": f"{TAG} editado"} for i in _json(r)["items"]]
        r = api("PATCH", U3, admin, json={"items": cambios})
        quedan = sorted(i.get("porcentaje_utilidad") for i in _json(r).get("items", []))
        chk("editar sin enviar utilidad la conserva", quedan == utilidades, quedan)

        pdf = ("oc-ctzsmk.pdf", b"%PDF-1.4 CTZSMK orden de compra", "application/pdf")
        datos = {"fecha_aprobacion": str(HOY), "tipo": "ORDEN_COMPRA", "referencia": f"{TAG}-OC"}
        r = api("POST", U3 + "aprobar-cliente/", visor, data=datos, files={"archivo": pdf})
        chk("VISOR aprobar-cliente -> 403", r.status_code == 403, r.status_code)
        r = api(
            "POST",
            U3 + "aprobar-cliente/",
            admin,
            data=datos,
            files={"archivo": ("x.pdf", b"MZ no es pdf", "application/pdf")},
        )
        chk("aprobar con archivo falso -> 400", r.status_code == 400, r.text[:200])
        chk("sigue en BORRADOR", Cot.get(uuid=u3).estado == "BORRADOR")
        r = api("POST", U3 + "aprobar-cliente/", admin, data=datos, files={"archivo": pdf})
        chk("aprobar-cliente con OC -> 200", r.status_code == 200, r.text[:300])
        chk("estado APROBADA", _json(r).get("estado") == "APROBADA", _json(r).get("estado"))
        r = api("GET", U3 + "soportes-aprobacion/", admin)
        soportes = _json(r) if r.status_code == 200 else []
        chk("un soporte anexado", len(soportes) == 1, r.text[:200])
        if soportes:
            d1 = api("GET", f"{U3}soportes-aprobacion/{soportes[0]['uuid']}/descargar/", admin)
            chk(
                "descarga el mismo archivo",
                d1.status_code == 200 and d1.content == pdf[1],
                d1.status_code,
            )
        r = api(
            "POST",
            U3 + "soportes-aprobacion/",
            admin,
            data={"tipo": "APROBACION_ESCRITA"},
            files={"archivo": pdf},
        )
        chk("anexar despues -> 201", r.status_code == 201, r.text[:200])
        r = api("GET", U3 + "render-offcanvas/detalle/", admin)
        chk(
            "panel: soportes y boton de factura (sin crear venta)",
            "oc-ctzsmk.pdf" in r.text
            and 'data-cot-accion="abrir-factura"' in r.text
            and 'data-cot-accion="crear-venta"' not in r.text,
            r.status_code,
        )
        cot3 = _m("cotizaciones.Cotizacion").select_related("cliente").get(uuid=U3.split("/")[-2])
        r = api("GET", U3 + "render-offcanvas/detalle/", admin)
        chk(
            "panel: procesos y generar requisicion",
            'id="cot-det-procesos"' in r.text and 'data-cot-accion="generar-requisicion"' in r.text,
            r.status_code,
        )
        r = api(
            "GET",
            f"/api/v1/compras/requisiciones/render-offcanvas/crear/?cotizacion={cot3.uuid}",
            admin,
        )
        chk(
            "requisicion abre con la cotizacion puesta",
            r.status_code == 200 and f'data-cotizacion-uuid="{cot3.uuid}"' in r.text,
            r.status_code,
        )
        factura = _m("facturas.Factura").create(
            numero=f"{TAG}-FV1",
            consecutivo=1,
            naturaleza="VENTA",
            fecha_emision=dt.datetime.now(dt.UTC),
            emisor_nit="900000000",
            emisor_razon_social=TAG,
            receptor_nit=cot3.cliente.numero_documento,
            receptor_razon_social=cot3.cliente.razon_social,
            total=cot3.total_con_impuestos,
        )
        try:
            r = api("GET", U3 + "render-offcanvas/detalle/", admin)
            chk("panel: lista la factura del cliente", str(factura.uuid) in r.text, r.status_code)
            asociar = {"factura_uuid": str(factura.uuid)}
            r = api("POST", U3 + "vincular-factura/", visor, json=asociar)
            chk("VISOR asociar factura -> 403", r.status_code == 403, r.status_code)
            r = api("POST", U3 + "vincular-factura/", admin, json=asociar)
            chk("asociar factura -> 200", r.status_code == 200, r.text[:200])
            r = api("GET", U3 + "render-offcanvas/detalle/", admin)
            chk(
                "panel: factura asociada",
                f"{TAG}-FV1" in r.text and 'data-cot-accion="quitar-factura"' in r.text,
                r.status_code,
            )
            r = api("POST", U3 + "desvincular-factura/", admin)
            chk("quitar factura -> 200", r.status_code == 200, r.text[:200])
        finally:
            _m("facturas.Factura").filter(pk=factura.pk).delete()

    # ---- 8. Gobernanza (plantillas por tipo de cotizacion) ----
    PLT = COT + "plantillas/"
    r = api("GET", PLT, visor)
    chk("VISOR lista plantillas -> 200", r.status_code == 200, f"{r.status_code}")
    ambitos = {p["ambito"] for p in _json(r)} if r.status_code == 200 else set()
    chk(
        "hay plantilla vigente GENERAL y por tipo de cotizacion",
        {"GENERAL", "MIXTO", "PRODUCTOS", "SERVICIOS"} <= ambitos,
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
    r = api("GET", PLT + "aplicable/?tipo=SERVICIOS", admin)
    chk(
        "reglas aplicables a SERVICIOS -> 200",
        r.status_code == 200 and "impuestos" in _json(r).get("parametros", {}),
        f"{r.status_code}",
    )
    r = api("POST", PLT, admin, json={"nombre": f"{TAG} mal", "parametros": {"envio": {"x": 1}}})
    chk("plantilla con parametro desconocido -> 400", r.status_code == 400, f"{r.status_code}")
    r = api(
        "POST",
        PLT,
        admin,
        json={
            "nombre": f"{TAG} Servicios con items",
            "ambito": "SERVICIOS",
            "parametros": {"envio": {"exige_items": True}},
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
        "eliminar borrador de plantilla -> 200",
        api("DELETE", f"{PLT}{dup}/", admin).status_code == 200,
    )
    r = api("POST", COT, admin, json={**cuerpo, "tipo_cotizacion": "SERVICIOS", "items": [_item()]})
    chk(
        "cotizacion nueva guarda la copia de la plantilla de su tipo",
        r.status_code == 201 and _json(r).get("plantilla_snapshot", {}).get("ambito"),
        f"{r.status_code} {r.text[:200]}",
    )
