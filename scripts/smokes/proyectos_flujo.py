"""
CRUD y flujo secuencial de Proyectos por la API:

    proyecto (alta con validaciones) -> edicion -> items de presupuesto, cotizaciones de costo e
    inversiones de Inicio -> enviar aprobacion de Inicio (Centro de Aprobaciones) -> fases
    BORRADOR -> INICIO -> PLANEACION -> EJECUCION (tareas, avance) -> CIERRE (gate) -> solo lectura.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\proyectos_flujo.py

Todo lo creado lleva PRYSMK en el nombre y se borra por ORM al final.
"""

from __future__ import annotations

import datetime as dt

from django.apps import apps

TAG = "PRYSMK"
PRY = "/api/v1/proyectos/"
ITEMS = PRY + "items-presupuesto/"
COSTOS = PRY + "cotizaciones-costos/"
INVERS = PRY + "inversiones-inicio/"
TAREAS = PRY + "tareas-diarias/"
CORTAS = PRY + "tareas-cortas/"
APR = "/api/v1/dashboard/aprobaciones/"
HOY = dt.date.today()
OTRO_ADMIN_EMAIL = f"{TAG}-otro-admin@sintel.local".lower()


def _m(label):
    return apps.get_model(label)._default_manager


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


UUIDS_CREADOS: list[str] = []  # el DELETE del smoke borra el proyecto antes de la limpieza


def _limpiar():
    consultas = [
        lambda: _m("approvals.SolicitudAprobacion").filter(objeto_uuid__in=UUIDS_CREADOS),
        lambda: _m("approvals.SolicitudAprobacion").filter(
            objeto_uuid__in=list(
                _m("proyectos.Proyecto")
                .filter(nombre__startswith=TAG)
                .values_list("uuid", flat=True)
            )
        ),
        lambda: _m("proyectos.Proyecto").filter(nombre__startswith=TAG),
        lambda: _m("proyectos.PlantillaProyecto").filter(nombre__startswith=TAG),
        lambda: _m("facturas.Factura").filter(numero__startswith=TAG),
        lambda: _m("clientes.Cliente").filter(razon_social__startswith=TAG),
        # Hallazgo A7 (2026-10-30): el motor generico de aprobaciones ya no permite
        # aprobador == solicitante -- "aprobar Inicio" necesita un segundo ADMIN (ver run()).
        lambda: _m("usuarios.User").filter(email=OTRO_ADMIN_EMAIL),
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
    # Hallazgo A7 (2026-10-30): el motor generico de aprobaciones ya no permite
    # aprobador == solicitante -- un segundo ADMIN para aprobar de verdad el Inicio que
    # envia `admin` mas abajo. `get_or_create` en el manager base deja `username`
    # vacio (colisiona con su UNIQUE) -- hay que pasar por `create_user`, que lo
    # genera solo.
    from django.contrib.auth import get_user_model

    otro_admin = get_user_model().objects.filter(email__iexact=OTRO_ADMIN_EMAIL).first()
    if otro_admin is None:
        otro_admin = get_user_model().objects.create_user(
            email=OTRO_ADMIN_EMAIL, password=ctx._clave, rol="ADMIN"
        )
    Pry = _m("proyectos.Proyecto")

    cli = _m("clientes.Cliente").create(
        razon_social=f"{TAG} cliente", tipo_documento="CC", numero_documento="96300001", activo=True
    )

    # ---- 0. Acceso ----
    chk("anonimo lista -> 401", api("GET", PRY).status_code == 401)
    chk("VISOR lista -> 200", api("GET", PRY, visor).status_code == 200)
    base = {
        "nombre": f"{TAG} proyecto uno",
        "tipo_servicio": "INSTALACION",
        "cliente_id": cli.id,
        "responsable_comercial_id": 1,
        "responsable_comercial_nombre": f"{TAG} asesor",
        "valor_contrato_proyectado": "10000000",
        "fecha_inicio": str(HOY),
        "fecha_fin_estimada": str(HOY + dt.timedelta(days=60)),
    }
    chk("VISOR crear -> 403", api("POST", PRY, visor, json=base).status_code == 403)
    # Fase 0 (Registro): cliente, fecha de inicio y comercial son obligatorios
    r = api("POST", PRY, admin, json={"nombre": f"{TAG} incompleto"})
    chk(
        "Fase 0 sin cliente/fecha/comercial -> 400",
        r.status_code == 400,
        f"{r.status_code} {r.text[:150]}",
    )

    # ---- 1. Alta y validaciones ----
    r = api("POST", PRY, admin, json=base)
    chk("crear proyecto -> 201", r.status_code == 201, r.text[:300])
    d = _json(r)
    up = d.get("uuid")
    if up:
        UUIDS_CREADOS.append(up)
    if not up:
        print("   sin proyecto base: se omite el resto")
        return
    URL = f"{PRY}{up}/"
    chk(
        "nace en BORRADOR con codigo generado",
        d.get("fase_actual") == "BORRADOR" and bool(d.get("codigo")),
        d.get("codigo"),
    )
    for etiqueta, parche in (
        ("sin nombre", {"nombre": ""}),
        ("tipo de servicio invalido", {"tipo_servicio": "XX"}),
        ("fin antes del inicio", {"fecha_fin_estimada": str(HOY - dt.timedelta(days=5))}),
        ("valor de contrato negativo", {"valor_contrato_proyectado": "-1"}),
        ("valor desmesurado", {"valor_contrato_proyectado": "99999999999999999999"}),
        ("fecha invalida", {"fecha_inicio": "2026-13-45"}),
        ("porcentaje_avance 150", {"porcentaje_avance": 150}),
        ("fase_actual invalida", {"fase_actual": "XX"}),
        ("codigo duplicado", {"codigo": d.get("codigo")}),
        ("cliente_id basura", {"cliente_id": "abc"}),
    ):
        r = api("POST", PRY, admin, json={**base, "nombre": f"{TAG} {etiqueta}", **parche})
        chk(
            f"crear {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:200]}",
        )
    chk(
        "los rechazos no dejan proyectos",
        Pry.filter(nombre__startswith=TAG).count() == 1,
        Pry.filter(nombre__startswith=TAG).count(),
    )

    # ---- 2. Lectura ----
    chk("detalle -> 200", api("GET", URL, admin).status_code == 200)
    chk(
        "uuid inexistente -> 404",
        api("GET", f"{PRY}00000000-0000-0000-0000-000000000000/", admin).status_code == 404,
    )
    for qs in (
        "search=PRYSMK",
        "page=0",
        "page=abc",
        "page_size=-1",
        "ordering=-created_at",
        "fase_actual=XX",
    ):
        r = api("GET", f"{PRY}?{qs}", admin)
        chk(f"lista ?{qs}: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")
    for sufijo in (
        "inicio/",
        "cierre/",
        "historial-fases/",
        "gastos/",
        "gastos-no-facturables/",
        "ordenes-compra/",
        "ordenes-compra/disponibles/",
        "cotizacion-planeacion/",
        "facturas-venta/disponibles/",
        "documentos/",
    ):
        r = api("GET", URL + sufijo, admin)
        chk(f"GET {sufijo} -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")

    # ---- 3. Edicion ----
    r = api("PATCH", URL, admin, json={"descripcion": f"{TAG} descripcion"})
    chk("PATCH descripcion -> 200", r.status_code == 200, r.text[:200])
    chk(
        "VISOR PATCH -> 403", api("PATCH", URL, visor, json={"descripcion": "x"}).status_code == 403
    )
    for etiqueta, parche in (
        ("fin antes del inicio", {"fecha_fin_estimada": str(HOY - dt.timedelta(days=5))}),
        ("valor negativo", {"valor_contrato_proyectado": "-5"}),
        ("avance fuera de EJECUCION", {"porcentaje_avance": 10}),
        ("estado_tarea fuera de EJECUCION", {"estado_tarea": "EN_PROCESO"}),
        ("estado_tarea invalido", {"estado_tarea": "XX"}),
    ):
        r = api("PATCH", URL, admin, json=parche)
        chk(
            f"PATCH {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    for campo, valor in (
        ("costo_gastos_real", "999"),
        ("utilidad_estimada", "1"),
        ("uuid", "00000000-0000-0000-0000-000000000000"),
        ("fecha_cierre_real", str(HOY)),
    ):
        antes = getattr(Pry.get(uuid=up), campo)
        r = api("PATCH", URL, admin, json={campo: valor})
        chk(
            f"PATCH {campo} no cambia",
            getattr(Pry.get(uuid=up), campo) == antes and r.status_code < 500,
            f"{r.status_code}",
        )

    # ---- 4. Items de presupuesto, costos e inversiones ----
    item = {
        "proyecto_uuid": up,
        "categoria": "MATERIALES",
        "descripcion": f"{TAG} cable",
        "cantidad": "10",
        "valor_unitario": "1000",
    }
    r = api("POST", ITEMS, admin, json=item)
    chk("item presupuesto -> 201", r.status_code == 201, r.text[:250])
    ui = _json(r).get("uuid")
    chk("subtotal = 10 x 1000", _json(r).get("subtotal") == "10000.00", _json(r).get("subtotal"))
    for etiqueta, parche in (
        ("cantidad 0", {"cantidad": "0"}),
        ("cantidad negativa", {"cantidad": "-2"}),
        ("valor negativo", {"valor_unitario": "-5"}),
        ("categoria invalida", {"categoria": "XX"}),
        ("sin proyecto", {"proyecto_uuid": None}),
        ("proyecto inexistente", {"proyecto_uuid": "00000000-0000-0000-0000-000000000000"}),
    ):
        r = api("POST", ITEMS, admin, json={**item, **parche})
        chk(
            f"item {etiqueta} -> 4xx", 400 <= r.status_code < 500, f"{r.status_code} {r.text[:150]}"
        )
    if ui:
        r = api("PATCH", f"{ITEMS}{ui}/", admin, json={"cantidad": "20"})
        chk(
            "item PATCH cantidad recalcula subtotal",
            _json(r).get("subtotal") == "20000.00",
            r.text[:200],
        )
        chk("item VISOR DELETE -> 403", api("DELETE", f"{ITEMS}{ui}/", visor).status_code == 403)
    r = api(
        "POST",
        COSTOS,
        admin,
        json={
            "proyecto_uuid": up,
            "categoria": "MATERIALES",
            "descripcion": f"{TAG} cot costo",
            "valor": "5000000",
            "fecha": str(HOY),
            "numero_documento": "C-1",
            "moneda": "COP",
        },
    )
    chk("cotizacion de costo -> 201", r.status_code == 201, r.text[:250])
    for etiqueta, parche in (
        ("valor negativo", {"valor": "-1"}),
        ("moneda larga", {"moneda": "PESOSCOLOMBIANOS"}),
        ("fecha invalida", {"fecha": "2026-13-01"}),
    ):
        r = api(
            "POST",
            COSTOS,
            admin,
            json={
                "proyecto_uuid": up,
                "categoria": "MATERIALES",
                "descripcion": "x",
                "valor": "1",
                "fecha": str(HOY),
                "moneda": "COP",
                **parche,
            },
        )
        chk(
            f"costo {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    r = api(
        "POST",
        INVERS,
        admin,
        json={
            "proyecto_uuid": up,
            "categoria": "MATERIALES",
            "descripcion": f"{TAG} inversion",
            "valor": "1000000",
            "fecha": str(HOY),
        },
    )
    chk("inversion de inicio -> 201", r.status_code == 201, r.text[:250])
    r = api(
        "POST",
        INVERS,
        admin,
        json={
            "proyecto_uuid": up,
            "categoria": "MATERIALES",
            "descripcion": "x",
            "valor": "-1",
            "fecha": str(HOY),
        },
    )
    chk(
        "inversion valor negativo -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )

    # ---- 5. Fases: maquina de estados ----
    AV = URL + "avanzar-fase/"
    chk("avanzar sin fase -> 400", api("POST", AV, admin, json={}).status_code == 400)
    chk(
        "avanzar a fase invalida -> 400",
        api("POST", AV, admin, json={"fase": "XX"}).status_code == 400,
    )
    chk("VISOR avanzar -> 403", api("POST", AV, visor, json={"fase": "INICIO"}).status_code == 403)
    r = api("POST", AV, admin, json={"fase": "EJECUCION"})
    chk("saltar BORRADOR -> EJECUCION -> 400", r.status_code == 400, r.text[:150])
    r = api("POST", AV, admin, json={"fase": ["INICIO"]})
    chk("fase como lista: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")
    r = api("POST", AV, admin, json={"fase": "INICIO", "motivo": TAG})
    chk("BORRADOR -> INICIO -> 200", r.status_code == 200, r.text[:200])
    chk("INICIO idempotente", api("POST", AV, admin, json={"fase": "INICIO"}).status_code == 200)
    r = api("POST", AV, admin, json={"fase": "PLANEACION"})
    chk(
        "Fase 1 sin alcance ni responsable tecnico -> 400",
        r.status_code == 400 and "alcance_incompleto" in r.text,
        r.text[:200],
    )
    r = api(
        "PATCH",
        URL,
        admin,
        json={
            "alcance_vendido": f"{TAG} cableado de 40 puntos; excluye obra civil",
            "actividades_comprometidas": f"{TAG} tender y certificar",
            "responsabilidades_cliente": f"{TAG} acceso libre",
            "exclusiones": "Obra civil",
            "criterios_aceptacion": "Certificacion de puntos",
            "sitio_direccion": "Calle 1 # 2-3",
            "sitio_municipio": "Bogota",
            "sitio_departamento": "Cundinamarca",
            "contacto_sitio_nombre": f"{TAG} encargado",
            "contacto_sitio_telefono": "3001112233",
            "fecha_fin_estimada": "2027-12-31",
            "horario_por_coordinar": True,
            "tipos_trabajo": ["INSTALACION"],
            "modalidad_trabajo": "NORMAL",
            "requiere_permisos_especiales": False,
            "responsable_tecnico_id": 2,
            "responsable_tecnico_nombre": f"{TAG} tecnico",
        },
    )
    chk("Fase 1: alcance y responsable tecnico -> 200", r.status_code == 200, r.text[:200])
    r = api("POST", AV, admin, json={"fase": "PLANEACION"})
    chk(
        "PLANEACION sin aprobacion de Inicio -> 400",
        r.status_code == 400 and "aprobacion" in r.text.lower(),
        r.text[:200],
    )
    r = api("POST", URL + "enviar-aprobacion/", admin)
    chk(
        "enviar-aprobacion sin factura de venta -> 422",
        r.status_code == 422,
        f"{r.status_code} {r.text[:150]}",
    )
    Factura = _m("facturas.Factura")

    def _factura(n, naturaleza, estado="ACEPTADA"):
        return Factura.create(
            numero=f"{TAG}-F{n}",
            prefijo="PR",
            consecutivo=n,
            tipo="FE",
            naturaleza=naturaleza,
            estado=estado,
            fecha_emision=HOY,
            emisor_nit="900123456",
            emisor_razon_social="Empresa",
            receptor_nit="96300001",
            receptor_razon_social=f"{TAG} receptor",
            subtotal=8000000,
            impuestos=1520000,
            total=9520000,
            cufe=f"{TAG}cufe{n}",
        )

    fv = _factura(1, "VENTA")
    fc = _factura(2, "COMPRA")
    fb = _factura(3, "VENTA", "BORRADOR")
    VINC = URL + "facturas-venta/vincular/"
    for etiqueta, cuerpo_v in (
        ("sin uuid", {}),
        ("inexistente", {"factura_uuid": "00000000-0000-0000-0000-000000000000"}),
        ("uuid basura", {"factura_uuid": "zz"}),
        ("de COMPRA", {"factura_uuid": str(fc.uuid)}),
        ("no ACEPTADA", {"factura_uuid": str(fb.uuid)}),
    ):
        r = api("POST", VINC, admin, json=cuerpo_v)
        chk(
            f"vincular factura {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    chk(
        "VISOR vincular -> 403",
        api("POST", VINC, visor, json={"factura_uuid": str(fv.uuid)}).status_code == 403,
    )
    r = api("POST", VINC, admin, json={"factura_uuid": str(fv.uuid)})
    chk("vincular factura de venta -> 2xx", r.status_code < 300, f"{r.status_code} {r.text[:200]}")
    r = api("POST", VINC, admin, json={"factura_uuid": str(fv.uuid)})
    chk("vincular repetida: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")
    chk(
        "VISOR enviar-aprobacion -> 403",
        api("POST", URL + "enviar-aprobacion/", visor).status_code == 403,
    )
    r = api("POST", URL + "enviar-aprobacion/", admin)
    chk("enviar-aprobacion: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:200]}")
    solicitud = (
        _m("approvals.SolicitudAprobacion").filter(objeto_uuid=up, estado="PENDIENTE").first()
    )
    if solicitud is not None:
        r = api("POST", f"{APR}{solicitud.uuid}/aprobar/", otro_admin, json={"observacion": TAG})
        chk(
            "aprobar Inicio en el Centro de Aprobaciones -> 200", r.status_code == 200, r.text[:200]
        )
    else:
        r = api("POST", URL + "aprobar-inicio/", otro_admin, json={"observacion": TAG})
        chk("aprobar-inicio -> 2xx", r.status_code < 300, f"{r.status_code} {r.text[:200]}")
    r = api("PATCH", URL, admin, json={"supervisor_nombre": "Otro"})
    chk(
        "cambiar supervisor tras aprobar: sin 5xx",
        r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("POST", AV, admin, json={"fase": "PLANEACION"})
    if r.status_code != 200:
        api("POST", URL + "aprobar-inicio/", admin, json={"observacion": TAG})
        r = api("POST", AV, admin, json={"fase": "PLANEACION"})
    chk("INICIO -> PLANEACION con aprobacion -> 200", r.status_code == 200, r.text[:250])
    r = api("POST", AV, admin, json={"fase": "INICIO"})
    chk("retroceder de fase -> 400", r.status_code == 400, r.text[:150])
    # Fase 2: abastecimiento y checklist SST
    r = api("GET", URL + "abastecimiento/", admin)
    chk("abastecimiento -> 200", r.status_code == 200 and "semaforo" in r.text, r.text[:150])
    r = api("POST", URL + "generar-requisiciones/", admin, json={"items": []})
    chk("requisiciones sin items -> 400", r.status_code == 400, f"{r.status_code} {r.text[:120]}")
    r = api("POST", AV, admin, json={"fase": "EJECUCION"})
    chk(
        "PLANEACION -> EJECUCION sin checklist SST -> 400",
        r.status_code == 400 and "planeacion_incompleta" in r.text,
        r.text[:200],
    )
    r = api("PATCH", URL + "planeacion-checklist/", admin, json={"pila_verificada": "XX"})
    chk("checklist valor invalido -> 400", r.status_code == 400, f"{r.status_code}")
    r = api(
        "PATCH",
        URL + "planeacion-checklist/",
        admin,
        json={
            "nivel_riesgo_cliente": "MEDIO",
            "cantidad_personal": 2,
            "pila_verificada": "CUMPLIDO",
            "epp_completo": "CUMPLIDO",
            "ats_charla": "CUMPLIDO",
        },
    )
    chk("checklist SST guardado (borrador) -> 200", r.status_code == 200, r.text[:200])
    chk("guardar checklist no avanza de fase", Pry.get(uuid=up).fase_actual == "PLANEACION")
    api(
        "PATCH",
        URL,
        admin,
        json={"responsable_operativo_id": 3, "responsable_operativo_nombre": f"{TAG} op"},
    )
    r = api("POST", AV, admin, json={"fase": "EJECUCION"})
    chk(
        "PLANEACION -> EJECUCION sin visita ni acta -> 400",
        r.status_code == 400 and "preinstalacion_incompleta" in r.text,
        r.text[:250],
    )
    # Visita tecnica y acta de preinstalacion (lote 1 de la Fase 2)
    r = api(
        "POST",
        URL + "visitas/",
        admin,
        json={"fecha_visita": "2026-12-01", "tecnico_nombre": f"{TAG} tec", "hallazgos": "ok"},
    )
    chk("visita tecnica creada -> 201", r.status_code == 201, r.text[:150])
    vuuid = r.json()["visitas"][0]["uuid"] if r.status_code == 201 else ""
    png = bytes.fromhex("89504e470d0a1a0a") + b"0" * 20
    r = api(
        "POST",
        f"{URL}visitas/{vuuid}/adjuntos/",
        admin,
        files={"archivo": ("sitio.png", png, "image/png")},
    )
    chk("foto de la visita -> 201", r.status_code == 201, r.text[:150])
    r = api("POST", f"{URL}visitas/{vuuid}/realizar/", admin)
    chk("visita realizada -> 200", r.status_code == 200, r.text[:150])
    # Diseno de instalacion (lote 2): zona, punto y plano
    r = api("POST", URL + "zonas/", admin, json={"nombre": f"{TAG} lobby", "altura_trabajo_m": "3"})
    chk("zona de instalacion -> 201", r.status_code == 201, r.text[:150])
    zuuid = r.json()["zonas"][0]["uuid"] if r.status_code == 201 else ""
    r = api(
        "POST",
        f"{URL}zonas/{zuuid}/puntos/",
        admin,
        json={"descripcion": "Camara", "cantidad": "2"},
    )
    chk("punto de instalacion -> 201", r.status_code == 201, r.text[:150])
    r = api(
        "POST",
        f"{URL}zonas/{zuuid}/adjuntos/",
        admin,
        files={"archivo": ("plano.png", png, "image/png")},
    )
    chk("plano de la zona -> 201", r.status_code == 201, r.text[:150])
    r = api("POST", URL + "acta/generar/", admin)
    chk("acta generada -> 201", r.status_code == 201, r.text[:150])
    r = api("POST", URL + "acta/aprobar/", admin)
    chk("acta aprobada -> 200", r.status_code == 200, r.text[:200])
    r = api("GET", URL + "acta/pdf/", admin)
    chk("acta PDF -> 200", r.status_code == 200 and r.content[:5] == b"%PDF-", f"{r.status_code}")
    r = api("POST", AV, admin, json={"fase": "EJECUCION"})
    chk("PLANEACION -> EJECUCION -> 200", r.status_code == 200, r.text[:250])

    # ---- 6. Ejecucion: avance y tareas ----
    for etiqueta, parche in (
        ("avance 150", {"porcentaje_avance": 150}),
        ("avance negativo", {"porcentaje_avance": -5}),
        ("estado invalido", {"estado_tarea": "XX"}),
    ):
        r = api("PATCH", URL, admin, json=parche)
        chk(
            f"PATCH {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    r = api("PATCH", URL, admin, json={"porcentaje_avance": 50, "estado_tarea": "EN_PROCESO"})
    chk("PATCH avance 50 en EJECUCION -> 200", r.status_code == 200, r.text[:200])
    tarea = {
        "proyecto_uuid": up,
        "titulo": f"{TAG} tarea",
        "fecha_inicio": str(HOY),
        "fecha_fin": str(HOY + dt.timedelta(days=5)),
        "prioridad": "NORMAL",
    }
    r = api("POST", TAREAS, admin, json=tarea)
    chk("tarea diaria -> 201", r.status_code == 201, r.text[:250])
    ut = _json(r).get("uuid")
    for etiqueta, parche in (
        ("fin antes del inicio", {"fecha_fin": str(HOY - dt.timedelta(days=1))}),
        ("fin despues del proyecto", {"fecha_fin": str(HOY + dt.timedelta(days=400))}),
        ("prioridad invalida", {"prioridad": "XX"}),
        ("sin titulo", {"titulo": ""}),
        ("avance 150", {"avance": 150}),
        ("avance negativo", {"avance": -1}),
    ):
        r = api("POST", TAREAS, admin, json={**tarea, **parche})
        chk(
            f"tarea {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    if ut:
        TU = f"{TAREAS}{ut}/"
        r = api("POST", TU + "cambiar-estado/", admin, json={"nuevo_estado": "XX"})
        chk(
            "tarea estado invalido -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
        r = api("POST", TU + "cambiar-estado/", admin, json={"nuevo_estado": ["EN_PROCESO"]})
        chk(
            "tarea estado como lista: sin 5xx",
            r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
        r = api("POST", TU + "cambiar-estado/", admin, json={"nuevo_estado": "EN_PROCESO"})
        chk("tarea -> EN_PROCESO", r.status_code == 200, r.text[:150])
        r = api("POST", TU + "cambiar-estado/", admin, json={"nuevo_estado": "COMPLETADA"})
        chk("tarea -> COMPLETADA", r.status_code == 200, r.text[:150])
        r = api("PATCH", TU, admin, json={"titulo": "otro"})
        chk("PATCH tarea completada: sin 5xx", r.status_code < 500, f"{r.status_code}")
        chk("VISOR DELETE tarea -> 403", api("DELETE", TU, visor).status_code == 403)
    chk("tareas-cortas lista -> 200", api("GET", CORTAS, admin).status_code == 200)

    # ---- 7. Cierre ----
    r = api("GET", URL + "cierre/", admin)
    chk("resumen de cierre -> 200", r.status_code == 200)
    r = api("POST", AV, admin, json={"fase": "CIERRE"})
    chk(
        "EJECUCION -> CIERRE con ejecucion incompleta -> 400 con bloqueos",
        r.status_code == 400 and len(_json(r).get("bloqueos_cierre", [])) >= 2,
        f"{r.status_code} {r.text[:250]}",
    )
    chk("la fase sigue en EJECUCION", Pry.get(uuid=up).fase_actual == "EJECUCION")
    # cumple el gate de Ejecucion: avance 100 % y COMPLETADO (el acta firmada ya NO se pide aqui)
    r = api("PATCH", URL, admin, json={"porcentaje_avance": 100, "estado_tarea": "COMPLETADO"})
    chk("avance 100 y COMPLETADO -> 200", r.status_code == 200, r.text[:200])
    chk("sin acta de entrega en Fase 3", not Pry.get(uuid=up).acta_entrega_archivo)
    r = api("POST", AV, admin, json={"fase": "CIERRE"})
    chk(
        "EJECUCION -> CIERRE cumpliendo el gate -> 200",
        r.status_code == 200,
        f"{r.status_code} {r.text[:250]}",
    )
    if r.status_code == 200:
        chk("fecha_cierre_real asignada", Pry.get(uuid=up).fecha_cierre_real is not None)
        # Fase 4: cierre definitivo exige acta firmada, informe y retroalimentacion
        r = api("POST", URL + "cerrar-definitivamente/", admin)
        chk(
            "cierre definitivo sin acta -> 400",
            r.status_code == 400 and "cierre_definitivo_bloqueado" in r.text,
            f"{r.status_code} {r.text[:200]}",
        )
        r = api(
            "PATCH",
            URL,
            admin,
            json={
                "retroalimentacion": f"{TAG} salio bien; desviacion por permisos",
                "acciones_mejora": [{"accion": "Ajustar tiempos", "tipo": "PREVENTIVA"}],
            },
        )
        chk("retroalimentacion en Fase 4 -> 200", r.status_code == 200, r.text[:200])
        Pry.filter(uuid=up).update(
            acta_entrega_archivo="proyectos/entregas/pryshk.pdf",
            informe_final_archivo="proyectos/finales/pryshk.pdf",
        )
        r = api("GET", URL + "cierre/", admin)
        chk(
            "balance de cierre expone utilidad y dias",
            "balance" in r.text and "dias_reales" in r.text,
        )
        r = api("POST", URL + "cerrar-definitivamente/", admin)
        chk("cierre definitivo -> 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
        chk(
            "estado CERRADO",
            _json(r).get("estado_general") == "CERRADO",
            _json(r).get("estado_general"),
        )
        r = api("PATCH", URL, admin, json={"descripcion": "x"})
        chk("PATCH en CIERRE -> 4xx (solo lectura)", 400 <= r.status_code < 500, f"{r.status_code}")
        r = api("POST", TAREAS, admin, json={**tarea, "titulo": f"{TAG} tarde"})
        chk(
            "tarea nueva en CIERRE -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
        r = api("POST", ITEMS, admin, json=item)
        chk(
            "item de presupuesto en CIERRE -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    else:
        print(f"   gate de cierre activo ({r.status_code}): se omiten los checks de solo lectura")
    hist = _json(api("GET", URL + "historial-fases/", admin))
    chk("historial de fases registrado", isinstance(hist, list) and len(hist) >= 3, hist)

    # ---- 7b. Gobernanza (plantillas por tipo de servicio) ----
    PLT = PRY + "plantillas/"
    r = api("GET", PLT, visor)
    chk("VISOR lista plantillas -> 200", r.status_code == 200, f"{r.status_code}")
    ambitos = {p["ambito"] for p in _json(r)} if r.status_code == 200 else set()
    chk(
        "hay plantilla vigente GENERAL y por tipo de servicio",
        {"GENERAL", "INSTALACION", "CONSULTORIA"} <= ambitos,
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
    r = api("GET", PLT + "aplicable/?tipo=INSTALACION", admin)
    chk(
        "reglas aplicables a INSTALACION -> 200",
        r.status_code == 200 and "fases" in _json(r).get("parametros", {}),
        f"{r.status_code}",
    )
    r = api("POST", PLT, admin, json={"nombre": f"{TAG} mal", "parametros": {"fases": {"x": 1}}})
    chk("plantilla con parametro desconocido -> 400", r.status_code == 400, f"{r.status_code}")
    r = api(
        "POST",
        PLT,
        admin,
        json={
            "nombre": f"{TAG} Instalacion con cliente",
            "ambito": "INSTALACION",
            "parametros": {"requisitos": {"cliente": True}},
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
    r = api("POST", PRY, admin, json={**base, "nombre": f"{TAG} con copia"})
    chk(
        "proyecto nuevo guarda la copia de la plantilla de su tipo",
        r.status_code == 201 and _json(r).get("plantilla_snapshot", {}).get("ambito"),
        f"{r.status_code} {r.text[:200]}",
    )

    # ---- 8. Borrado ----
    r2 = api("POST", PRY, admin, json={**base, "nombre": f"{TAG} proyecto dos"})
    u2 = _json(r2).get("uuid")
    if u2:
        U2 = f"{PRY}{u2}/"
        chk("VISOR DELETE proyecto -> 403", api("DELETE", U2, visor).status_code == 403)
        chk("DELETE proyecto -> 200", api("DELETE", U2, admin).status_code == 200)
        chk("ya no existe", not Pry.filter(uuid=u2).exists())
        chk("DELETE de nuevo -> 404", api("DELETE", U2, admin).status_code == 404)
    r = api("DELETE", URL, admin)
    chk(
        "DELETE proyecto con historial y presupuesto: sin 5xx",
        r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
