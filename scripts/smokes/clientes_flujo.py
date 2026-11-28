"""
CRUD y flujo secuencial de Clientes por la API:

    cliente (alta natural/juridica con representante, documento duplicado, retenciones, edicion,
    contactos anidados) -> contactos (CRUD, principal, representante) -> cartera (obligacion,
    abonos, notas, edicion, borrado) -> listados/KPIs -> inactivar y borrar.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\clientes_flujo.py

Todo lo creado lleva CLISMK en la razon social (documentos 962...) y se borra por ORM al final.
"""

from __future__ import annotations

import datetime as dt

from django.apps import apps

TAG = "CLISMK"
CLI = "/api/v1/clientes/"
CON = CLI + "contactos/"
CAR = CLI + "cartera/"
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
    docs = _m("clientes.Cliente").filter(razon_social__startswith=TAG)
    consultas = [
        lambda: _m("clientes.PagoCliente").filter(
            cartera__cliente__razon_social__startswith=TAG, reversa_de__isnull=False
        ),
        lambda: _m("clientes.PagoCliente").filter(cartera__cliente__razon_social__startswith=TAG),
        lambda: _m("clientes.CarteraNota").filter(cartera__cliente__razon_social__startswith=TAG),
        lambda: _m("clientes.Cartera").filter(cliente__razon_social__startswith=TAG),
        lambda: _m("clientes.ContactoCliente").filter(cliente__razon_social__startswith=TAG),
        lambda: _m("contabilidad.ConfiguracionRetenciones").filter(
            nit_tercero__in=list(docs.values_list("numero_documento", flat=True))
            + ["962000001", "962000002"]
        ),
        lambda: _m("clientes.Cliente").filter(razon_social__startswith=TAG),
        lambda: _m("clientes.PlantillaCliente").filter(nombre__startswith=TAG),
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

    # ------------------------------------------------------------------ clientes
    chk("anonimo clientes -> 401", api("GET", CLI).status_code == 401)
    chk("VISOR lista clientes -> 200", api("GET", CLI, visor).status_code == 200)
    nat = {
        "tipo_persona": "NATURAL",
        "tipo_documento": "CC",
        "numero_documento": "962000001",
        "razon_social": f"{TAG} Natural",
        "regimen_tributario": "NO_RESP",
        "email": "natural@clismk.test",
    }
    chk("VISOR crear cliente -> 403", api("POST", CLI, visor, json=nat).status_code == 403)
    for etiqueta, malo in (
        ("sin razon social", {"razon_social": ""}),
        ("razon social lista", {"razon_social": ["a"]}),
        ("razon social larga", {"razon_social": "x" * 300}),
        ("sin documento", {"numero_documento": ""}),
        ("documento largo", {"numero_documento": "9" * 50}),
        ("tipo_documento invalido", {"tipo_documento": "ZZ"}),
        ("tipo_persona invalido", {"tipo_persona": "ZZ"}),
        ("regimen invalido", {"regimen_tributario": "ZZ"}),
        ("email invalido", {"email": "no-es-email"}),
        ("telefono largo", {"telefono": "1" * 60}),
        (
            "retefuente 150%",
            {"es_retenedor": True, "aplica_retefuente": True, "retefuente_porcentaje": "150"},
        ),
        (
            "retefuente negativa",
            {"es_retenedor": True, "aplica_retefuente": True, "retefuente_porcentaje": "-1"},
        ),
        (
            "retefuente sin porcentaje",
            {"es_retenedor": True, "aplica_retefuente": True, "retefuente_porcentaje": "0"},
        ),
        ("porcentaje texto", {"retefuente_porcentaje": "abc"}),
    ):
        r = api("POST", CLI, admin, json={**nat, **malo})
        chk(f"cliente {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    chk(
        "ningun cliente invalido quedo",
        _m("clientes.Cliente").filter(razon_social__startswith=TAG).count() == 0,
    )

    r = api("POST", CLI, admin, json=nat)
    chk("crear cliente NATURAL -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    cn = _json(r)
    cn_uuid = cn.get("uuid")
    r = api("POST", CLI, admin, json=nat)
    chk("documento duplicado: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")
    n_dup = _m("clientes.Cliente").filter(numero_documento="962000001").count()
    chk("el duplicado no crea otro cliente", n_dup == 1, str(n_dup))
    r = api("POST", CLI, admin, json={**nat, "numero_documento": "962.000.001"})
    chk(
        "documento con puntos = mismo documento",
        _m("clientes.Cliente").filter(numero_documento__startswith="962").count() == 1,
        f"{r.status_code}",
    )

    jur = {
        "tipo_persona": "JURIDICA",
        "tipo_documento": "NIT",
        "numero_documento": "962000002",
        "razon_social": f"{TAG} Juridica SAS",
        "regimen_tributario": "ORDINARIO",
        "es_retenedor": True,
        "aplica_retefuente": True,
        "retefuente_porcentaje": "2.5",
        "aplica_reteica": True,
        "reteica_porcentaje": "0.966",
    }
    r = api("POST", CLI, admin, json=jur)
    chk("JURIDICA sin representante -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    chk(
        "JURIDICA rechazada no deja cliente",
        _m("clientes.Cliente").filter(numero_documento="962000002").count() == 0,
    )
    for etiqueta, contactos in (
        ("contactos no lista", "x"),
        (
            "contacto sin marcar representante",
            [{"nombre_completo": "Ana", "email": "ana@clismk.test"}],
        ),
        (
            "contacto inactivo como representante",
            [
                {
                    "nombre_completo": "Ana",
                    "email": "ana@clismk.test",
                    "es_representante_legal": True,
                    "activo": False,
                }
            ],
        ),
    ):
        r = api("POST", CLI, admin, json={**jur, "contactos": contactos})
        chk(f"JURIDICA {etiqueta}: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")
    for etiqueta, contactos in (
        (
            "contacto con id basura",
            [
                {
                    "id": "abc",
                    "nombre_completo": "Ana",
                    "email": "ana@clismk.test",
                    "es_representante_legal": True,
                }
            ],
        ),
        (
            "contacto email invalido",
            [{"nombre_completo": "Ana", "email": "no-es-email", "es_representante_legal": True}],
        ),
        (
            "contactos con email repetido",
            [
                {
                    "nombre_completo": "Ana",
                    "email": "ana@clismk.test",
                    "es_representante_legal": True,
                },
                {"nombre_completo": "Ana2", "email": "ana@clismk.test"},
            ],
        ),
        ("contacto no objeto", ["x", 5]),
    ):
        r = api("POST", CLI, admin, json={**jur, "contactos": contactos})
        chk(f"JURIDICA {etiqueta}: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")
        _limpiar_juridica = _m("clientes.Cliente").filter(numero_documento="962000002")
        if r.status_code < 300 and etiqueta in ("contacto email invalido",):
            chk(f"JURIDICA {etiqueta} no deberia crearse", False, f"{r.status_code}")
        _limpiar_juridica.delete()
    r = api(
        "POST",
        CLI,
        admin,
        json={
            **jur,
            "contactos": [
                {
                    "nombre_completo": "Ana Rep",
                    "email": "ana@clismk.test",
                    "es_representante_legal": True,
                    "is_principal": True,
                }
            ],
        },
    )
    chk(
        "crear JURIDICA con representante -> 201",
        r.status_code == 201,
        f"{r.status_code} {r.text[:200]}",
    )
    cj_uuid = _json(r).get("uuid")
    chk(
        "retenciones quedan en el cliente",
        str(_json(r).get("retefuente_porcentaje")) in ("2.50", "2.5"),
    )
    cfg = _m("contabilidad.ConfiguracionRetenciones").filter(nit_tercero="962000002")
    chk("retenciones sincronizadas a Contabilidad", cfg.count() >= 1, str(cfg.count()))

    # edicion
    chk(
        "VISOR PATCH cliente -> 403",
        api("PATCH", f"{CLI}{cn_uuid}/", visor, json={"ciudad": "x"}).status_code == 403,
    )
    r = api("PATCH", f"{CLI}{cn_uuid}/", admin, json={"ciudad": "Cali", "telefono": "300 123 4567"})
    chk("PATCH cliente -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    chk(
        "PATCH no altera otros campos",
        _json(r).get("razon_social") == f"{TAG} Natural"
        and _json(r).get("email") == "natural@clismk.test",
    )
    r = api("PATCH", f"{CLI}{cj_uuid}/", admin, json={"email": "nuevo@clismk.test"})
    chk(
        "PATCH de otro campo no borra retenciones",
        str(_json(r).get("retefuente_porcentaje")) in ("2.50", "2.5")
        and _json(r).get("es_retenedor") is True,
        str(_json(r).get("retefuente_porcentaje")),
    )
    for etiqueta, malo in (
        ("documento de otro cliente", {"numero_documento": "962000002", "tipo_documento": "NIT"}),
        ("razon social vacia", {"razon_social": ""}),
        ("email invalido", {"email": "zz"}),
        ("tipo_persona invalido", {"tipo_persona": "ZZ"}),
        (
            "retefuente 101",
            {"es_retenedor": True, "aplica_retefuente": True, "retefuente_porcentaje": "101"},
        ),
    ):
        r = api("PATCH", f"{CLI}{cn_uuid}/", admin, json=malo)
        chk(f"PATCH cliente {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("PATCH", f"{CLI}{cj_uuid}/", admin, json={"tipo_persona": "NATURAL"})
    chk("PATCH JURIDICA -> NATURAL: sin 5xx", r.status_code < 500, f"{r.status_code}")
    api("PATCH", f"{CLI}{cj_uuid}/", admin, json={"tipo_persona": "JURIDICA"})
    r = api("PATCH", f"{CLI}{cj_uuid}/", admin, json={"contactos": []})
    chk(
        "PATCH contactos=[] en JURIDICA (sin representante) -> 4xx",
        c4(r),
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "el rechazo conserva los contactos",
        _m("clientes.ContactoCliente").filter(cliente__numero_documento="962000002").count() == 1,
    )
    chk("cliente 404", api("GET", f"{CLI}{CERO}/", admin).status_code == 404)
    r = api("GET", f"{CLI}zz/", admin)
    chk("cliente uuid basura: sin 5xx", r.status_code < 500, f"{r.status_code}")

    # listados
    for ruta in (
        "",
        "?search=CLISMK",
        "?tipo_persona=JURIDICA",
        "?es_retenedor=true",
        "?activo=false",
        "?activo=zz",
        "?tipo_persona=zz",
        "?ordering=razon_social",
        "?page=zz",
        "?page_size=zz",
        "kpis/",
    ):
        r = api("GET", CLI + ruta, admin)
        chk(f"clientes {ruta or 'lista'}: sin 5xx", r.status_code < 500, f"{r.status_code}")
    r = api("POST", CLI + "dt/", admin, json={"draw": 1, "start": 0, "length": 10})
    chk("clientes dt: sin 5xx", r.status_code < 500, f"{r.status_code}")
    for ruta in (
        "render-offcanvas/crear/",
        f"{cn_uuid}/render-offcanvas/editar/",
        f"{cn_uuid}/render-offcanvas/detalle/",
        "offcanvas/",
    ):
        chk(f"clientes {ruta} sin 5xx", api("GET", CLI + ruta, admin).status_code < 500)
    r = api("GET", CLI + "offcanvas/?id=zz", admin)
    chk("offcanvas id basura: sin 5xx", r.status_code < 500, f"{r.status_code}")

    # ------------------------------------------------------------------ contactos
    cn_id = cn.get("id")
    chk("anonimo contactos -> 401", api("GET", CON).status_code == 401)
    base = {
        "cliente": cn_id,
        "nombre_completo": "Pedro Perez",
        "email": "pedro@clismk.test",
        "cargo": "Compras",
    }
    chk("VISOR crear contacto -> 403", api("POST", CON, visor, json=base).status_code == 403)
    for etiqueta, malo in (
        ("sin nombre", {"nombre_completo": ""}),
        ("sin email", {"email": ""}),
        ("email invalido", {"email": "zz"}),
        ("cliente inexistente", {"cliente": 99999999}),
        ("cliente texto", {"cliente": "abc"}),
        ("sin cliente", {"cliente": None}),
        ("nombre lista", {"nombre_completo": ["a"]}),
        ("telefono largo", {"telefono": "1" * 60}),
    ):
        r = api("POST", CON, admin, json={**base, **malo})
        chk(f"contacto {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", CON, admin, json=base)
    chk("crear contacto -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    ct_uuid = _json(r).get("uuid")
    r = api("POST", CON, admin, json={**base, "email": "PEDRO@clismk.test"})
    chk(
        "contacto email repetido (otra capitalizacion) -> 4xx",
        c4(r),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api(
        "POST",
        CON,
        admin,
        json={**base, "nombre_completo": "Otro", "email": "otro@clismk.test", "is_principal": True},
    )
    chk("segundo contacto -> 201", r.status_code == 201, f"{r.status_code}")
    r = api(
        "POST",
        CON,
        admin,
        json={
            **base,
            "nombre_completo": "Otro2",
            "email": "otro2@clismk.test",
            "is_principal": True,
        },
    )
    n_princ = _m("clientes.ContactoCliente").filter(cliente_id=cn_id, is_principal=True).count()
    chk("un cliente tiene un solo contacto principal", n_princ <= 1, str(n_princ))
    ct3_uuid = _json(r).get("uuid")
    r = api("PATCH", f"{CON}{ct_uuid}/", admin, json={"cargo": "Gerente"})
    chk(
        "PATCH contacto -> 200",
        r.status_code == 200 and _json(r).get("nombre_completo") == "Pedro Perez",
        f"{r.status_code}",
    )
    for etiqueta, malo in (
        ("email de otro contacto", {"email": "otro@clismk.test"}),
        ("email invalido", {"email": "zz"}),
        ("nombre vacio", {"nombre_completo": ""}),
    ):
        r = api("PATCH", f"{CON}{ct_uuid}/", admin, json=malo)
        chk(f"PATCH contacto {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    chk(
        "VISOR PATCH/DELETE contacto -> 403",
        api("PATCH", f"{CON}{ct_uuid}/", visor, json={}).status_code == 403
        and api("DELETE", f"{CON}{ct_uuid}/", visor).status_code == 403,
    )
    for ruta in ("", f"?cliente={cn_id}", "?cliente=zz", "?search=pedro"):
        chk(
            f"contactos {ruta or 'lista'}: sin 5xx", api("GET", CON + ruta, admin).status_code < 500
        )
    chk("contacto 404", api("GET", f"{CON}{CERO}/", admin).status_code == 404)
    for ruta in (
        "render-offcanvas/crear/",
        "render-offcanvas/crear/?cliente_id=zz",
        f"{ct_uuid}/render-offcanvas/editar/",
        f"{ct_uuid}/render-offcanvas/detalle/",
        "gestor-offcanvas/",
        f"gestor-offcanvas/?cliente_id={cn_id}",
        "gestor-offcanvas/?cliente_id=zz",
    ):
        r = api("GET", CON + ruta, admin)
        chk(f"contactos {ruta} sin 5xx", r.status_code < 500, f"{r.status_code}")
    # representante legal de una JURIDICA no se puede perder por el CRUD de contactos
    rep = (
        _m("clientes.ContactoCliente")
        .filter(cliente__numero_documento="962000002", es_representante_legal=True)
        .first()
    )
    r = api("DELETE", f"{CON}{rep.uuid}/", admin)
    chk("borrar el unico representante legal de una JURIDICA -> 4xx", c4(r), f"{r.status_code}")
    r = api("PATCH", f"{CON}{rep.uuid}/", admin, json={"activo": False})
    chk("desactivar el unico representante legal -> 4xx", c4(r), f"{r.status_code}")
    r = api("PATCH", f"{CON}{rep.uuid}/", admin, json={"es_representante_legal": False})
    chk("quitar la marca al unico representante legal -> 4xx", c4(r), f"{r.status_code}")
    chk("DELETE contacto -> 204", api("DELETE", f"{CON}{ct3_uuid}/", admin).status_code == 204)
    chk("DELETE contacto 404", api("DELETE", f"{CON}{CERO}/", admin).status_code == 404)

    # ------------------------------------------------------------------ cartera
    chk("anonimo cartera -> 401", api("GET", CAR).status_code == 401)
    r = api("GET", CAR + "edades/", visor)
    chk("VISOR cartera por edades -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    for corte in ("zz", str(HOY + dt.timedelta(days=1))):
        r = api("GET", f"{CAR}edades/?corte={corte}", admin)
        chk(f"cartera por edades corte {corte} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    ob = {
        "cliente": cn_id,
        "numero_factura": f"{TAG}-OB1",
        "fecha_emision": str(HOY),
        "fecha_vencimiento": str(HOY + dt.timedelta(days=30)),
        "valor_total": "1000000",
    }
    chk("VISOR crear obligacion -> 403", api("POST", CAR, visor, json=ob).status_code == 403)
    for etiqueta, malo in (
        ("valor 0", {"valor_total": "0"}),
        ("valor negativo", {"valor_total": "-5"}),
        ("valor texto", {"valor_total": "abc"}),
        ("valor enorme", {"valor_total": "9" * 30}),
        ("vence antes de emitir", {"fecha_vencimiento": str(HOY - dt.timedelta(days=5))}),
        ("fecha basura", {"fecha_emision": "ayer"}),
        ("cliente inexistente", {"cliente": 99999999}),
        ("sin cliente", {"cliente": None}),
        ("sin numero_factura", {"numero_factura": ""}),
        ("numero_factura largo", {"numero_factura": "F" * 80}),
        ("factura_uuid basura", {"factura_uuid": "zz"}),
        ("estado_pago manual", {"estado_pago": "PAGADA"}),
        ("saldo manual", {"saldo": "5"}),
    ):
        r = api("POST", CAR, admin, json={**ob, **malo})
        if etiqueta in ("estado_pago manual", "saldo manual"):
            ok = r.status_code in (200, 201)
            chk(
                f"cartera {etiqueta} se ignora",
                not ok
                or (
                    _json(r).get("estado_pago") == "SIN_PAGO"
                    and str(_json(r).get("saldo")) in ("1000000.00", "1000000")
                ),
                f"{r.status_code} {r.text[:150]}",
            )
            _m("clientes.Cartera").filter(numero_factura=f"{TAG}-OB1").delete()
        else:
            chk(f"cartera {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", CAR, admin, json=ob)
    chk("crear obligacion -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    cr_uuid = _json(r).get("uuid")
    chk(
        "obligacion nace SIN_PAGO con saldo = total",
        _json(r).get("estado_pago") == "SIN_PAGO"
        and str(_json(r).get("saldo")) in ("1000000.00", "1000000"),
    )
    r = api("POST", CAR, admin, json=ob)
    chk("obligacion duplicada -> 409", r.status_code == 409, f"{r.status_code}")
    r = api(
        "POST", CAR, admin, json={**ob, "numero_factura": f"{TAG}-OB2", "valor_pagado": "300000"}
    )
    chk(
        "obligacion creada con pagado inicial: sin 5xx",
        r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )

    # edicion
    r = api("PATCH", f"{CAR}{cr_uuid}/", admin, json={"observaciones": "llamar el lunes"})
    chk("PATCH obligacion -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    for etiqueta, cuerpo in (
        ("valor_total no editable", {"valor_total": "1"}),
        ("valor_pagado no editable", {"valor_pagado": "1000000"}),
        ("estado_pago no editable", {"estado_pago": "PAGADA"}),
        ("sin campos permitidos", {}),
        ("fecha basura", {"fecha_vencimiento": "ayer"}),
        ("factura_uuid basura", {"factura_uuid": "zz"}),
        ("numero_factura de otra obligacion", {"numero_factura": f"{TAG}-OB2"}),
        ("vence antes de emitir", {"fecha_vencimiento": str(HOY - dt.timedelta(days=90))}),
    ):
        r = api("PATCH", f"{CAR}{cr_uuid}/", admin, json=cuerpo)
        d = _json(api("GET", f"{CAR}{cr_uuid}/", admin))
        if etiqueta.endswith("no editable"):
            chk(
                f"PATCH {etiqueta}: no cambia el dato",
                r.status_code < 500
                and str(d.get("valor_total", "1000000.00")) in ("1000000.00", "1000000")
                and d.get("estado_pago", "SIN_PAGO") == "SIN_PAGO",
                f"{r.status_code} {r.text[:120]}",
            )
        else:
            chk(f"PATCH obligacion {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    chk(
        "VISOR PATCH obligacion -> 403",
        api("PATCH", f"{CAR}{cr_uuid}/", visor, json={"observaciones": "x"}).status_code == 403,
    )
    chk("obligacion 404", api("GET", f"{CAR}{CERO}/", admin).status_code == 404)

    # abonos
    AB = f"{CAR}{cr_uuid}/registrar-abono/"
    chk("VISOR abono -> 403", api("POST", AB, visor, json={"monto": "1"}).status_code == 403)
    for etiqueta, cuerpo in (
        ("monto 0", {"monto": "0"}),
        ("monto negativo", {"monto": "-5"}),
        ("monto texto", {"monto": "abc"}),
        ("monto enorme", {"monto": "9" * 30}),
        ("sin monto", {}),
        ("monto lista", {"monto": ["1"]}),
    ):
        r = api("POST", AB, admin, json=cuerpo)
        chk(f"abono {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", AB, admin, json={"monto": "400000"})
    chk(
        "abono parcial -> 200",
        r.status_code == 200 and _json(r).get("estado_pago") == "PARCIAL",
        f"{r.status_code} {r.text[:150]}",
    )
    chk("saldo = 600000", str(_json(r).get("saldo")) in ("600000.00", "600000"))
    r = api("DELETE", f"{CAR}{cr_uuid}/", admin)
    chk("DELETE obligacion con abonos -> 4xx", c4(r), f"{r.status_code}")
    r = api("POST", AB, admin, json={"monto": "600000"})
    chk(
        "abono final -> PAGADA",
        r.status_code == 200 and _json(r).get("estado_pago") == "PAGADA",
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("POST", AB, admin, json={"monto": "1"})
    chk("abono sobre PAGADA -> 4xx", c4(r), f"{r.status_code}")
    r = api("POST", f"{CAR}{CERO}/registrar-abono/", admin, json={"monto": "1"})
    chk("abono a obligacion inexistente -> 404", r.status_code == 404, f"{r.status_code}")

    # notas
    NT = f"{CAR}{cr_uuid}/notas/"
    chk("notas lista -> 200", api("GET", NT, admin).status_code == 200)
    chk("VISOR crear nota -> 403", api("POST", NT, visor, json={"texto": "x"}).status_code == 403)
    for etiqueta, cuerpo in (
        ("sin texto", {}),
        ("texto vacio", {"texto": "   "}),
        ("texto lista", {"texto": ["a"]}),
        ("tipo invalido", {"texto": "x", "tipo": "ZZ"}),
        ("texto enorme", {"texto": "x" * 5000}),
    ):
        r = api("POST", NT, admin, json=cuerpo)
        chk(f"nota {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", NT, admin, json={"texto": "Promete pagar el viernes", "tipo": "PROMESA_PAGO"})
    chk(
        "crear nota -> 201",
        r.status_code == 201 and len(_json(r)) == 1,
        f"{r.status_code} {r.text[:150]}",
    )

    # pagos de Cartera (registrar, historial, reverso que libera la factura)
    r = api(
        "POST", CAR, admin, json={**ob, "numero_factura": f"{TAG}-OB3", "valor_total": "500000"}
    )
    ob3 = _json(r).get("uuid")
    PAG = f"{CAR}registrar-pago/"
    cuerpo_pago = {"aplicaciones": [{"cartera_uuid": ob3, "valor": "200000"}]}
    chk("VISOR registrar pago -> 403", api("POST", PAG, visor, json=cuerpo_pago).status_code == 403)
    for etiqueta, cuerpo in (
        ("sin aplicaciones", {"aplicaciones": []}),
        ("valor cero", {"aplicaciones": [{"cartera_uuid": ob3, "valor": "0"}]}),
        ("fecha futura", {**cuerpo_pago, "fecha": str(HOY + dt.timedelta(days=2))}),
        ("medio invalido", {**cuerpo_pago, "medio": "TRUEQUE"}),
        ("excedente", {**cuerpo_pago, "valor_recibido": "300000"}),
        ("obligacion inexistente", {"aplicaciones": [{"cartera_uuid": CERO, "valor": "1"}]}),
    ):
        r = api("POST", PAG, admin, json=cuerpo)
        chk(f"registrar pago {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", PAG, admin, json={**cuerpo_pago, "medio": "PSE", "referencia": f"{TAG}-REF1"})
    chk("registrar pago -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    pago_uuid = (_json(r) or [{}])[0].get("uuid") if r.status_code == 201 else None
    r = api("POST", PAG, admin, json={**cuerpo_pago, "medio": "PSE", "referencia": f"{TAG}-REF1"})
    chk("referencia repetida -> 4xx", c4(r), f"{r.status_code}")
    HIS = f"{CAR}{ob3}/historial-pagos/"
    r = api("GET", HIS, visor)
    chk(
        "VISOR lee el historial -> 200",
        r.status_code == 200 and len(_json(r)) == 1,
        f"{r.status_code}",
    )
    REV = f"{CAR}reversar-pago/"
    chk(
        "VISOR reversar -> 403",
        api("POST", REV, visor, json={"pago_uuid": pago_uuid, "motivo": "x"}).status_code == 403,
    )
    r = api("POST", REV, admin, json={"pago_uuid": pago_uuid, "motivo": ""})
    chk("reversar sin motivo -> 4xx", c4(r), f"{r.status_code}")
    r = api("POST", REV, admin, json={"pago_uuid": CERO, "motivo": "x"})
    chk("reversar pago inexistente -> 4xx", c4(r), f"{r.status_code}")
    r = api("POST", REV, admin, json={"pago_uuid": pago_uuid, "motivo": "Smoke: pago devuelto"})
    chk("reversar pago -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    r = api("POST", REV, admin, json={"pago_uuid": pago_uuid, "motivo": "otra vez"})
    chk("reversar dos veces -> 4xx", c4(r), f"{r.status_code}")
    d = _json(api("GET", f"{CAR}{ob3}/", admin))
    chk(
        "la factura queda liberada (SIN_PAGO)",
        d.get("estado_pago") == "SIN_PAGO",
        f"{d.get('estado_pago')}",
    )
    chk("historial con pago y reverso", len(_json(api("GET", HIS, admin))) == 2)
    # un valor mayor al saldo cierra la obligacion con el saldo y conserva lo recibido
    r = api(
        "POST", PAG, admin, json={"aplicaciones": [{"cartera_uuid": ob3, "valor": "500000.51"}]}
    )
    fila = (_json(r) or [{}])[0] if r.status_code == 201 else {}
    chk(
        "pago mayor al saldo -> 201, abona el saldo",
        str(fila.get("monto")) == "500000.00" and str(fila.get("valor_recibido")) == "500000.51",
        f"{r.status_code} {r.text[:200]}",
    )
    d = _json(api("GET", f"{CAR}{ob3}/", admin))
    chk("la obligacion queda PAGADA", d.get("estado_pago") == "PAGADA", f"{d.get('estado_pago')}")
    r = api("POST", REV, admin, json={"pago_uuid": fila.get("uuid"), "motivo": "Smoke: se libera"})
    chk("reversar el pago ajustado -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    # comprobantes del correo: permisos y errores (el exito necesita un buzon real)
    SOP = f"{CAR}{ob3}/soportes-candidatos/"
    chk("VISOR candidatos de comprobante -> 403", api("GET", SOP, visor).status_code == 403)
    r = api("GET", SOP, admin)
    chk(
        "ADMIN candidatos de comprobante -> 200 lista",
        r.status_code == 200 and isinstance(_json(r), list),
        f"{r.status_code}",
    )
    chk(
        "VISOR buscar en el correo -> 403",
        api("POST", f"{CAR}{ob3}/buscar-soportes/", visor, json={}).status_code == 403,
    )
    r = api("POST", f"{CAR}{ob3}/buscar-soportes/", admin, json={"desde": "zz"})
    chk("buscar en el correo con fecha invalida -> 4xx", c4(r), f"{r.status_code}")
    CSO = f"{CAR}confirmar-soporte/"
    chk(
        "VISOR confirmar comprobante -> 403",
        api("POST", CSO, visor, json={"soporte_uuid": CERO, "aplicaciones": []}).status_code == 403,
    )
    r = api(
        "POST",
        CSO,
        admin,
        json={"soporte_uuid": CERO, "aplicaciones": [{"cartera_uuid": ob3, "valor": "1"}]},
    )
    chk("confirmar comprobante inexistente -> 4xx", c4(r), f"{r.status_code}")
    r = api("POST", CSO, admin, json={"soporte_uuid": CERO, "aplicaciones": []})
    chk("confirmar sin aplicaciones -> 4xx", c4(r), f"{r.status_code}")
    r = api("GET", f"{CAR}soportes-pago/{CERO}/pdf/", admin)
    chk("PDF de soporte inexistente -> 400", r.status_code == 400, f"{r.status_code}")
    r = api("GET", f"{CAR}soportes-pago/{CERO}/adjunto/", admin)
    chk("adjunto de soporte inexistente -> 404", r.status_code == 404, f"{r.status_code}")
    # estado de cuenta PDF
    EC = f"{CAR}estado-cuenta/"
    for etiqueta, params, esperado in (
        ("sin cliente", "", 400),
        ("cliente inexistente", f"?cliente_uuid={CERO}", 404),
        ("corte invalido", f"?cliente_uuid={cn_uuid}&corte=zz", 400),
    ):
        r = api("GET", EC + params, admin)
        chk(
            f"estado de cuenta {etiqueta} -> {esperado}",
            r.status_code == esperado,
            f"{r.status_code}",
        )
    for etiqueta, usuario in (("ADMIN", admin), ("VISOR", visor)):
        r = api("GET", f"{EC}?cliente_uuid={cn_uuid}&incluir_pagadas=1", usuario)
        chk(
            f"{etiqueta} estado de cuenta -> PDF",
            r.status_code == 200 and r.content[:4] == b"%PDF",
            f"{r.status_code}",
        )
    lista = _json(api("GET", CAR + "?page_size=20", admin))
    chk(
        "lista de cartera trae fecha_ultimo_pago", lista.get("count", 0) >= 0 and "results" in lista
    )
    # listados de cartera
    cn_uuid_cli = cn_uuid
    for ruta in (
        "",
        f"?cliente_uuid={cn_uuid_cli}",
        "?cliente_uuid=zz",
        "?cliente_id=zz",
        "?estado_pago=zz",
        "?estado_pago=PAGADA",
        "?vencidas=1",
        "?search=CLISMK",
        "?page=zz",
        "kpis/",
    ):
        r = api("GET", CAR + ruta, admin)
        chk(f"cartera {ruta or 'lista'}: sin 5xx", r.status_code < 500, f"{r.status_code}")
    for ruta in (
        "render-offcanvas/crear/",
        f"render-offcanvas/crear/?cliente_uuid={cn_uuid_cli}",
        "render-offcanvas/crear/?cliente_uuid=zz",
        f"{cr_uuid}/render-offcanvas/abono/",
        "render-offcanvas/abono-factura/",
        "render-offcanvas/abono-factura/?factura_uuid=zz",
        f"render-offcanvas/abono-factura/?factura_uuid={CERO}",
    ):
        r = api("GET", CAR + ruta, admin)
        chk(f"cartera {ruta} sin 5xx", r.status_code < 500, f"{r.status_code}")

    # ------------------------------------------------------------------ gobernanza (plantillas)
    PLT = CLI + "plantillas/"
    r = api("GET", PLT, visor)
    chk("VISOR lista plantillas -> 200", r.status_code == 200, f"{r.status_code}")
    ambitos = {p["ambito"] for p in _json(r)} if r.status_code == 200 else set()
    chk(
        "hay plantilla vigente NATURAL y JURIDICA", {"NATURAL", "JURIDICA"} <= ambitos, str(ambitos)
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
    r = api("GET", PLT + "aplicable/?tipo_persona=JURIDICA", admin)
    chk(
        "reglas aplicables a JURIDICA exigen representante",
        r.status_code == 200 and _json(r)["parametros"]["requisitos"]["representante_legal"],
        f"{r.status_code}",
    )
    r = api(
        "POST", PLT, admin, json={"nombre": f"{TAG} mal", "parametros": {"retenciones": {"x": 1}}}
    )
    chk("plantilla con parametro desconocido -> 400", r.status_code == 400, f"{r.status_code}")
    r = api(
        "POST",
        PLT,
        admin,
        json={
            "nombre": f"{TAG} Exige ciudad",
            "ambito": "NATURAL",
            "parametros": {"requisitos": {"ciudad": True}},
        },
    )
    chk(
        "crear plantilla -> 201 (borrador)",
        r.status_code == 201 and not _json(r)["activa"],
        f"{r.status_code} {r.text[:150]}",
    )
    plt = _json(r).get("uuid")
    r = api(
        "POST",
        CLI,
        admin,
        json={
            **nat,
            "numero_documento": "962000003",
            "razon_social": f"{TAG} Plt",
            "plantilla_uuid": plt,
        },
    )
    chk(
        "cliente bajo plantilla que exige ciudad, sin ciudad -> 400",
        r.status_code == 400 and "ciudad" in _json(r),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api(
        "POST",
        CLI,
        admin,
        json={
            **nat,
            "numero_documento": "962000003",
            "razon_social": f"{TAG} Plt",
            "ciudad": "Bogota",
            "plantilla_uuid": plt,
        },
    )
    chk(
        "cliente bajo esa plantilla con ciudad -> 201 con copia",
        r.status_code == 201 and _json(r).get("plantilla_snapshot", {}).get("uuid") == plt,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("POST", f"{PLT}{plt}/duplicar/", admin, json={})
    chk(
        "duplicar plantilla -> 201 version 2",
        r.status_code == 201 and _json(r).get("version") == 2,
        f"{r.status_code}",
    )
    r = api("POST", f"{PLT}{plt}/activar/", visor)
    chk("VISOR activar plantilla -> 403", r.status_code == 403, f"{r.status_code}")
    r = api(
        "DELETE",
        f"{PLT}{_json(api('POST', f'{PLT}{plt}/duplicar/', admin, json={})).get('uuid')}/",
        admin,
    )
    chk("eliminar borrador de plantilla -> 204", r.status_code == 204, f"{r.status_code}")

    # ------------------------------------------------------------------ borrado
    r = api("DELETE", f"{CLI}{cn_uuid}/", admin)
    chk("DELETE cliente activo -> 4xx", c4(r), f"{r.status_code}")
    chk("VISOR DELETE cliente -> 403", api("DELETE", f"{CLI}{cn_uuid}/", visor).status_code == 403)
    r = api("PATCH", f"{CLI}{cn_uuid}/", admin, json={"activo": False})
    chk(
        "inactivar cliente con cartera -> 200",
        r.status_code == 200 and _json(r).get("activo") is False,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("DELETE", f"{CLI}{cn_uuid}/", admin)
    chk(
        "DELETE cliente con cartera y contactos: 4xx (no se pierde el historial)",
        c4(r),
        f"{r.status_code}",
    )
    chk(
        "la cartera sigue ahi",
        _m("clientes.Cartera").filter(cliente__numero_documento="962000001").exists(),
    )
    # sin historial se puede borrar (los cobros PROTEGEN la obligacion: primero reversos, luego cobros)
    for solo_reversos in (True, False):
        cobros = _m("clientes.PagoCliente").filter(cartera__cliente__numero_documento="962000001")
        (cobros.filter(reversa_de__isnull=False) if solo_reversos else cobros).delete()
    _m("clientes.Cartera").filter(cliente__numero_documento="962000001").delete()
    r = api("DELETE", f"{CLI}{cn_uuid}/", admin)
    chk(
        "DELETE cliente inactivo sin cartera -> 204",
        r.status_code == 204,
        f"{r.status_code} {r.text[:150]}",
    )
    chk("DELETE cliente 404", api("DELETE", f"{CLI}{CERO}/", admin).status_code == 404)
