"""
Flujo de Compras por la API, de punta a punta (lo que crud_api.py omite por ser flujo):

    requisicion (POST, como OPERADOR: nace PENDIENTE_APROBACION) -> aprobar (ADMIN) -> crear-orden (OC en BORRADOR)
    -> OC cambiar-estado PENDIENTE (crea la SolicitudAprobacion) -> Centro de Aprobaciones
    (dashboard/aprobaciones/<uuid>/aprobar/) -> OC APROBADA -> recepcion parcial y total
    (POST + confirmar) -> OC RECIBIDA, stock del producto, requisicion ATENDIDA.

Ademas: VISOR 403 en cada escritura, APROBADA directa 403, exceso de recepcion
rechazado, anular una recepcion confirmada rechazado. Correr con:

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\compras_flujo.py

Los datos de apoyo (plantillas, cliente, proveedor, producto) se crean por ORM con
TAG y todo se borra al final.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from django.apps import apps

TAG = "FLUJOCOMPRAS"
HOY = dt.date.today().isoformat()
REQ = "/api/v1/compras/requisiciones/"
OC = "/api/v1/compras/"
REC = "/api/v1/compras/recepciones/"
APR = "/api/v1/dashboard/aprobaciones/"


def _modelo(label):
    return apps.get_model(label)._default_manager


def _apoyo():
    Plantilla = apps.get_model("compras.PlantillaOrdenCompra")
    num = f"{dt.datetime.now():%H%M%S}"
    return {
        "plantilla_req": Plantilla._default_manager.create(
            tipo_documento=Plantilla.TipoDocumento.REQUISICION,
            nombre=f"{TAG} requisiciones",
            prefijo=f"FR{num[-4:]}",
            rango_desde=1,
            rango_hasta=100,
        ),
        "plantilla_oc": Plantilla._default_manager.create(
            tipo_documento=Plantilla.TipoDocumento.ORDEN_COMPRA,
            nombre=f"{TAG} ordenes",
            prefijo=f"FO{num[-4:]}",
            rango_desde=1,
            rango_hasta=100,
        ),
        "cliente": _modelo("clientes.Cliente").create(
            razon_social=f"{TAG} cliente",
            tipo_documento="CC",
            numero_documento=f"77{num}",
        ),
        "proveedor": _modelo("proveedores.Proveedor").create(
            razon_social=f"{TAG} proveedor",
            tipo_documento="NIT",
            numero_documento=f"88{num}",
        ),
        "cotizacion": _modelo("cotizaciones.Cotizacion").create(
            numero_cotizacion=f"{TAG}-{num}",
            codigo_unico=f"{TAG}-{num}",
            fecha_vencimiento=dt.date.today(),
        ),
        "producto": _modelo("inventario.Producto").create(
            codigo=f"{TAG}-{num}",
            nombre=f"{TAG} producto",
            stock_actual=Decimal("0"),
        ),
    }


def _limpiar(datos: dict, uuids: dict):
    """Hijos antes que padres; varias vueltas por los PROTECT entre modelos."""
    producto = datos.get("producto")
    orden = uuids.get("orden")
    reqs = [u for u in (uuids.get("requisicion"), uuids.get("requisicion_admin")) if u]
    consultas = [
        lambda: _modelo("inventario.MovimientoInventario").filter(producto=producto),
        lambda: _modelo("compras.RecepcionCompra").filter(orden_compra__uuid=orden),
        lambda: _modelo("approvals.SolicitudAprobacion").filter(objeto_uuid__in=[orden, *reqs]),
        lambda: _modelo("compras.OrdenCompra").filter(uuid=orden),
        lambda: _modelo("compras_requisiciones.RequisicionCompra").filter(uuid__in=reqs),
    ]
    consultas += [
        (lambda obj=obj: type(obj)._default_manager.filter(pk=obj.pk)) for obj in datos.values()
    ]
    for _ in range(3):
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
    datos: dict = {}
    uuids: dict = {}
    ctx.cleanup(lambda: _limpiar(datos, uuids))
    datos.update(_apoyo())
    producto = datos["producto"]

    # Hallazgo A7 (2026-10-30): el motor generico de aprobaciones ya no permite
    # aprobador == solicitante -- cambiar-estado de la OC a PENDIENTE (mas abajo) toma a
    # ctx.admin como solicitante (la orden no tiene creador propio, ver
    # OrdenCompraBusinessService._crear_solicitud_aprobacion); un segundo ADMIN para
    # aprobarla de verdad en el Centro de Aprobaciones.
    from django.contrib.auth import get_user_model

    email_otro_admin = f"{TAG}-otro-admin@sintel.local"
    otro_admin = get_user_model().objects.filter(email__iexact=email_otro_admin).first()
    if otro_admin is None:
        otro_admin = get_user_model().objects.create_user(
            email=email_otro_admin, password=ctx._clave, rol="ADMIN"
        )
    datos["otro_admin"] = otro_admin

    # ---- Requisicion ----
    payload = {
        "plantilla": str(datos["plantilla_req"].uuid),
        "cliente": str(datos["cliente"].uuid),
        "fecha_solicitud": HOY,
        "fecha_necesidad": HOY,
        "tipo": "BIEN",
        "prioridad": "MEDIA",
        "justificacion": f"{TAG} justificacion",
        "items": [
            {
                "descripcion": f"{TAG} item",
                "item_inventario_uuid": str(producto.uuid),
                "tipo_item": "BIEN",
                "cantidad_solicitada": "10",
                "unidad_medida": "UND",
                "valor_unitario_estimado": "1000",
                "porcentaje_iva": "19",
            }
        ],
    }
    r = ctx.api("post", REQ, ctx.visor, json=payload)
    ctx.check("requisicion VISOR POST 403", r.status_code == 403, r.status_code)
    # Politica de aprobacion (2026-10-24): lo que crea un ADMIN queda aprobado solo, asi que el flujo
    # BORRADOR -> enviar -> aprobar se recorre con un OPERADOR; el ADMIN es quien aprueba.
    r = ctx.api("post", REQ, ctx.admin, json=payload)
    if ctx.check("requisicion de ADMIN POST 201", r.status_code == 201, r.text[:300]):
        uuids["requisicion_admin"] = r.json()["uuid"]
        # El numero lo da la plantilla, y un intento rechazado no lo gasta
        plantilla = datos["plantilla_req"]
        ctx.check(
            "numero de la requisicion segun su plantilla",
            r.json().get("numero_documento") == f"{plantilla.prefijo}-1",
            r.json().get("numero_documento"),
        )
        fallido = ctx.api(
            "post", REQ, ctx.admin, json={**payload, "cotizaciones": [str(uuid.uuid4())]}
        )
        ctx.check(
            "requisicion con cotizacion invalida 400",
            fallido.status_code == 400,
            fallido.text[:300],
        )
        plantilla.refresh_from_db()
        ctx.check(
            "intento rechazado no gasta consecutivo",
            plantilla.consecutivo_actual == 2,
            plantilla.consecutivo_actual,
        )
        formulario = ctx.api("get", REQ + "render-offcanvas/crear/", ctx.admin)
        ctx.check(
            "formulario anuncia el proximo numero",
            f'data-proximo="{plantilla.prefijo}-2"' in formulario.text,
            formulario.status_code,
        )
        valores = ctx.api("get", REQ + "render-valores-cotizacion/?uuid=x", ctx.admin)
        ctx.check(
            "valores de cotizacion: uuid invalido 400",
            valores.status_code == 400,
            valores.status_code,
        )
        cotizacion = _modelo("cotizaciones.Cotizacion").order_by("-pk").first()
        if cotizacion:
            valores = ctx.api(
                "get", f"{REQ}render-valores-cotizacion/?uuid={cotizacion.uuid}", ctx.visor
            )
            ctx.check(
                "valores de cotizacion 200 con su numero",
                valores.status_code == 200 and cotizacion.codigo_unico in valores.text,
                valores.status_code,
            )
        ctx.check(
            "requisicion creada por ADMIN nace APROBADA (politica)",
            r.json().get("estado") == "APROBADA",
            r.json().get("estado"),
        )
    r = ctx.api("post", REQ, ctx.operador, json=payload)
    if not ctx.check("requisicion de OPERADOR POST 201", r.status_code == 201, r.text[:300]):
        return
    req = r.json()
    uuids["requisicion"] = req["uuid"]
    url_req = f"{REQ}{req['uuid']}/"
    ctx.check(
        "requisicion creada por OPERADOR nace PENDIENTE_APROBACION (politica)",
        req.get("estado") == "PENDIENTE_APROBACION",
        req.get("estado"),
    )

    r = ctx.api("post", url_req + "crear-orden/", ctx.admin, json={"orden": {}, "items": []})
    ctx.check("crear-orden sin aprobar rechazado (422)", r.status_code == 422, r.status_code)

    r = ctx.api("post", url_req + "enviar-aprobacion/", ctx.visor)
    ctx.check("enviar-aprobacion VISOR 403", r.status_code == 403, r.status_code)
    r = ctx.api("post", url_req + "enviar-aprobacion/", ctx.operador)
    ctx.check("enviar-aprobacion repetido 200 (idempotente)", r.status_code == 200, r.text[:300])
    r = ctx.api("post", url_req + "aprobar/", ctx.operador, json={"comentario": TAG})
    ctx.check("OPERADOR no aprueba su requisicion (403)", r.status_code == 403, r.status_code)
    r = ctx.api("post", url_req + "aprobar/", ctx.admin, json={"comentario": TAG})
    ctx.check("requisicion aprobar 200", r.status_code == 200, r.text[:300])
    req = ctx.api("get", url_req, ctx.admin).json()
    ctx.check("requisicion APROBADA", req.get("estado") == "APROBADA", req.get("estado"))
    item_req = req["items"][0]
    ctx.check(
        "cantidad_aprobada = solicitada",
        Decimal(str(item_req["cantidad_aprobada"])) == Decimal("10"),
        item_req.get("cantidad_aprobada"),
    )

    # ---- Orden de compra desde la requisicion ----
    cuerpo_oc = {
        "orden": {
            "plantilla": str(datos["plantilla_oc"].uuid),
            "proveedor": str(datos["proveedor"].uuid),
            "fecha": HOY,
            "observaciones": f"{TAG} orden",
        },
        "items": [{"requisicion_item_uuid": item_req["uuid"], "cantidad": "11"}],
    }
    r = ctx.api("post", url_req + "crear-orden/", ctx.admin, json=cuerpo_oc)
    ctx.check("crear-orden con exceso rechazado (422)", r.status_code == 422, r.text[:300])
    # Origen obligatorio (2026-12-08): sin proyecto, cotizacion ni factura de venta no hay orden.
    una_unidad = {**cuerpo_oc, "items": [{**cuerpo_oc["items"][0], "cantidad": "1"}]}
    r = ctx.api("post", url_req + "crear-orden/", ctx.admin, json=una_unidad)
    ctx.check(
        "crear-orden sin origen rechazado (422)",
        r.status_code == 422 and "origen_requerido" in r.text,
        r.text[:300],
    )
    _modelo("compras_requisiciones.RequisicionCotizacion").create(
        requisicion=_modelo("compras_requisiciones.RequisicionCompra").get(
            uuid=uuids["requisicion"]
        ),
        cotizacion=datos["cotizacion"],
    )
    sin_fecha = {
        **cuerpo_oc,
        "orden": {k: v for k, v in cuerpo_oc["orden"].items() if k != "fecha"},
    }
    sin_fecha["items"] = [{**cuerpo_oc["items"][0], "cantidad": "1"}]
    r = ctx.api("post", url_req + "crear-orden/", ctx.admin, json=sin_fecha)
    ctx.check(
        "crear-orden sin fecha 400 con el campo",
        r.status_code == 400 and "fecha" in r.text,
        r.text[:200],
    )
    cuerpo_oc["items"][0]["cantidad"] = "10"
    r = ctx.api("post", url_req + "crear-orden/", ctx.visor, json=cuerpo_oc)
    ctx.check("crear-orden VISOR 403", r.status_code == 403, r.status_code)
    r = ctx.api("post", url_req + "crear-orden/", ctx.admin, json=cuerpo_oc)
    if not ctx.check("crear-orden 201", r.status_code == 201, r.text[:300]):
        return
    orden = r.json()
    uuids["orden"] = orden["uuid"]
    url_oc = f"{OC}{orden['uuid']}/"
    ctx.check("OC en BORRADOR", orden.get("estado") == "BORRADOR", orden.get("estado"))
    req = ctx.api("get", url_req, ctx.admin).json()
    ctx.check("requisicion ATENDIDA", req.get("estado") == "ATENDIDA", req.get("estado"))

    r = ctx.api("get", url_oc, ctx.admin)
    ctx.check("OC GET 200", r.status_code == 200, r.text[:200])
    item_oc = r.json()["items"][0]

    # ---- Aprobacion de la OC (solo por el Centro de Aprobaciones) ----
    r = ctx.api("post", url_oc + "cambiar-estado/", ctx.admin, json={"estado": "APROBADA"})
    ctx.check("OC APROBADA directa 403", r.status_code == 403, r.text[:200])
    r = ctx.api("post", url_oc + "cambiar-estado/", ctx.visor, json={"estado": "PENDIENTE"})
    ctx.check("OC cambiar-estado VISOR 403", r.status_code == 403, r.status_code)
    r = ctx.api("post", url_oc + "cambiar-estado/", ctx.admin, json={"estado": "PENDIENTE"})
    ctx.check("OC a PENDIENTE 200", r.status_code == 200, r.text[:300])

    solicitud = (
        _modelo("approvals.SolicitudAprobacion")
        .filter(objeto_uuid=orden["uuid"], estado="PENDIENTE")
        .first()
    )
    if not ctx.check("SolicitudAprobacion PENDIENTE creada", solicitud is not None):
        return
    url_sol = f"{APR}{solicitud.uuid}/"
    r = ctx.api("get", url_sol, ctx.admin)
    ctx.check("solicitud GET 200", r.status_code == 200, r.text[:200])
    r = ctx.api("post", url_sol + "aprobar/", ctx.visor, json={"observacion": TAG})
    ctx.check("aprobar solicitud VISOR 403", r.status_code == 403, r.status_code)
    r = ctx.api("post", url_sol + "aprobar/", otro_admin, json={"observacion": TAG})
    ctx.check("aprobar solicitud 200", r.status_code == 200, r.text[:300])
    estado_oc = ctx.api("get", url_oc, ctx.admin).json().get("estado")
    ctx.check("OC APROBADA tras el Centro de Aprobaciones", estado_oc == "APROBADA", estado_oc)

    # ---- Recepciones ----
    def recepcion(cantidad, user=None):
        return ctx.api(
            "post",
            REC,
            user or ctx.admin,
            json={
                "orden_compra": orden["uuid"],
                "fecha": HOY,
                "observaciones": f"{TAG} recepcion",
                "items": [{"item_orden_compra": item_oc["uuid"], "cantidad_recibida": cantidad}],
            },
        )

    r = recepcion("4", ctx.visor)
    ctx.check("recepcion VISOR POST 403", r.status_code == 403, r.status_code)
    r = recepcion("4")
    if not ctx.check("recepcion parcial POST 201", r.status_code == 201, r.text[:300]):
        return
    url_rec1 = f"{REC}{r.json()['uuid']}/"
    ctx.check("recepcion en BORRADOR", r.json().get("estado") == "BORRADOR", r.json().get("estado"))
    producto.refresh_from_db()
    ctx.check("BORRADOR no mueve stock", producto.stock_actual == 0, producto.stock_actual)
    r = ctx.api("post", url_rec1 + "confirmar/", ctx.admin)
    ctx.check("confirmar recepcion parcial 200", r.status_code == 200, r.text[:300])
    estado_oc = ctx.api("get", url_oc, ctx.admin).json().get("estado")
    ctx.check("OC PARCIAL", estado_oc == "PARCIAL", estado_oc)
    r = ctx.api("post", url_rec1 + "anular/", ctx.admin)
    ctx.check("anular recepcion confirmada rechazado", 400 <= r.status_code < 500, r.status_code)

    r = recepcion("7")
    ctx.check(
        "recepcion que excede lo pendiente rechazada", 400 <= r.status_code < 500, r.text[:200]
    )
    r = recepcion("6")
    if not ctx.check("recepcion del saldo POST 201", r.status_code == 201, r.text[:300]):
        return
    r = ctx.api("post", f"{REC}{r.json()['uuid']}/confirmar/", ctx.admin)
    ctx.check("confirmar recepcion del saldo 200", r.status_code == 200, r.text[:300])

    estado_oc = ctx.api("get", url_oc, ctx.admin).json().get("estado")
    ctx.check("OC RECIBIDA", estado_oc == "RECIBIDA", estado_oc)
    producto.refresh_from_db()
    ctx.check(
        "stock del producto = 10", producto.stock_actual == Decimal("10"), producto.stock_actual
    )
    movs = _modelo("inventario.MovimientoInventario").filter(producto=producto).count()
    ctx.check("2 movimientos ENTRADA_COMPRA", movs == 2, movs)
    r = ctx.api("get", f"{REC}?orden_compra={orden['uuid']}", ctx.admin)
    ctx.check(
        "recepciones de la OC: 2", r.status_code == 200 and r.json().get("count") == 2, r.text[:200]
    )

    # ---- Eliminacion en cascada (solo ADMIN) ----
    def anunciado(url):
        r = ctx.api("get", url + "vista-previa-eliminacion/", ctx.admin)
        registros = r.json().get("registros", []) if r.status_code == 200 else []
        return r, {x["modelo"]: x["cantidad"] for x in registros}

    r, cantidades = anunciado(url_oc)
    ctx.check(
        "vista previa de la OC recibida anuncia recepciones e inventario",
        cantidades.get("compras.RecepcionCompra") == 2
        and cantidades.get("inventario.MovimientoInventario") == 2,
        r.text[:200],
    )
    producto.refresh_from_db()
    ctx.check(
        "la vista previa no borra", producto.stock_actual == Decimal("10"), producto.stock_actual
    )
    r = ctx.api("delete", url_rec1, ctx.operador)
    ctx.check("recepcion DELETE OPERADOR 403", r.status_code == 403, r.status_code)
    r = ctx.api("delete", url_rec1, ctx.admin)
    ctx.check("recepcion DELETE ADMIN 200", r.status_code == 200, r.text[:200])
    estado_oc = ctx.api("get", url_oc, ctx.admin).json().get("estado")
    producto.refresh_from_db()
    ctx.check(
        "borrar la recepcion deja la OC PARCIAL y el stock en 6",
        (estado_oc, producto.stock_actual) == ("PARCIAL", Decimal("6")),
        f"{estado_oc} {producto.stock_actual}",
    )
    r = ctx.api("delete", url_oc, ctx.admin)
    ctx.check("OC DELETE ADMIN 200", r.status_code == 200, r.text[:200])
    ctx.check("la OC da 404", ctx.api("get", url_oc, ctx.admin).status_code == 404)
    producto.refresh_from_db()
    ctx.check("el stock vuelve a 0", producto.stock_actual == 0, producto.stock_actual)
    url_req = f"/api/v1/compras/requisiciones/{uuids['requisicion']}/"
    ctx.check("la requisicion se conserva", ctx.api("get", url_req, ctx.admin).status_code == 200)
    r = ctx.api("delete", url_req, ctx.admin)
    ctx.check("requisicion DELETE ADMIN 200", r.status_code == 200, r.text[:200])
