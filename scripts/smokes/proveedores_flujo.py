"""
CRUD y flujo secuencial de Proveedores por la API:

    proveedor (alta natural/juridica con representante, documento duplicado, retenciones, edicion)
    -> representantes (CRUD, principal unico) -> cuentas por pagar (obligacion, abonos, edicion,
    borrado) -> importacion masiva CSV (preview/validate/commit) -> exportar -> listados ->
    inactivar y borrar.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\proveedores_flujo.py

Todo lo creado lleva PRVSMK en la razon social (documentos 963...) y se borra por ORM al final.
"""

from __future__ import annotations

import datetime as dt

from django.apps import apps
from django.utils import timezone

TAG = "PRVSMK"
PRV = "/api/v1/proveedores/"
REP = PRV + "representantes/"
CXP = PRV + "cuentas-pagar/"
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
        lambda: _m("proveedores.ProveedorImportRow").filter(
            normalized_data__razon_social__startswith=TAG
        ),
        lambda: _m("proveedores.ProveedorImportBatch").filter(filename__startswith=TAG),
        # primero los reversos (PROTECT de reversa_de), luego el resto de los pagos
        lambda: _m("proveedores.PagoProveedor").filter(
            cuenta_pagar__proveedor__razon_social__startswith=TAG, reversa_de__isnull=False
        ),
        lambda: _m("proveedores.PagoProveedor").filter(
            cuenta_pagar__proveedor__razon_social__startswith=TAG
        ),
        # borrar el proveedor cierra (CANCELADA) y conserva la solicitud del Centro de Aprobaciones:
        # se localiza por el solicitante de prueba, porque la solicitud de pago ya no existe
        lambda: _m("approvals.SolicitudAprobacion").filter(
            tipo_documento="PAGO_PROVEEDOR", solicitante__user__email__startswith="smk-"
        ),
        lambda: _m("approvals.SolicitudAprobacion").filter(
            tipo_documento="PAGO_PROVEEDOR",
            objeto_uuid__in=list(
                _m("proveedores.SolicitudPagoProveedor")
                .filter(proveedor__razon_social__startswith=TAG)
                .values_list("uuid", flat=True)
            ),
        ),
        lambda: _m("proveedores.SolicitudPagoProveedor").filter(
            proveedor__razon_social__startswith=TAG
        ),
        lambda: _m("proveedores.CuentasPagar").filter(proveedor__razon_social__startswith=TAG),
        lambda: _m("facturas.Factura").filter(numero__startswith=TAG),
        lambda: _m("proveedores.Representante").filter(proveedor__razon_social__startswith=TAG),
        lambda: _m("contabilidad.ConfiguracionRetenciones").filter(nit_tercero__startswith="963"),
        lambda: _m("proveedores.Proveedor").filter(razon_social__startswith=TAG),
        lambda: _m("proveedores.PlantillaProveedor").filter(nombre__startswith=TAG),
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

    # ------------------------------------------------------------------ proveedores
    chk("anonimo proveedores -> 401", api("GET", PRV).status_code == 401)
    chk("VISOR lista proveedores -> 200", api("GET", PRV, visor).status_code == 200)
    rep = {"tipo_documento": "CC", "numero_documento": "963111", "nombre_completo": "Rosa Rep"}
    jur = {
        "tipo_persona": "JURIDICA",
        "tipo_documento": "NIT",
        "numero_documento": "963000001",
        "razon_social": f"{TAG} Juridica SAS",
        "regimen_tributario": "ORDINARIO",
        "tipos_suministro": ["EQUIPOS", "MATERIALES"],
        "email_contacto": "juridica@prvsmk.test",
        "plazo_pago_dias": 45,
        "representante": rep,
    }
    chk("VISOR crear proveedor -> 403", api("POST", PRV, visor, json=jur).status_code == 403)
    for etiqueta, malo in (
        ("sin razon social", {"razon_social": ""}),
        ("razon social lista", {"razon_social": ["a"]}),
        ("razon social larga", {"razon_social": "x" * 300}),
        ("sin documento", {"numero_documento": ""}),
        ("documento largo", {"numero_documento": "9" * 50}),
        ("tipo_documento invalido", {"tipo_documento": "ZZ"}),
        ("tipo_persona invalido", {"tipo_persona": "ZZ"}),
        ("regimen invalido", {"regimen_tributario": "ZZ"}),
        ("email invalido", {"email_contacto": "zz"}),
        ("plazo negativo", {"plazo_pago_dias": -5}),
        ("plazo texto", {"plazo_pago_dias": "abc"}),
        ("tipo_cuenta invalido", {"tipo_cuenta": "ZZ"}),
        (
            "retefuente 150%",
            {"es_retenedor": True, "aplica_retefuente": True, "retefuente_porcentaje": "150"},
        ),
        (
            "retefuente negativa",
            {"es_retenedor": True, "aplica_retefuente": True, "retefuente_porcentaje": "-1"},
        ),
        ("sin representante", {"representante": None}),
        ("representante sin documento", {"representante": {"nombre_completo": "x"}}),
        ("representante sin nombre", {"representante": {"numero_documento": "1"}}),
        ("representante lista", {"representante": ["x"]}),
        ("representante texto", {"representante": "x"}),
    ):
        r = api("POST", PRV, admin, json={**jur, **malo})
        chk(f"proveedor {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    chk(
        "ningun proveedor invalido quedo",
        _m("proveedores.Proveedor").filter(razon_social__startswith=TAG).count() == 0,
    )

    # Una compra cargada antes de registrar a su proveedor queda enlazada y con su deuda al registrarlo.
    compra = _m("facturas.Factura").create(
        numero=f"{TAG}-C1",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="COMPRA",
        fecha_emision=timezone.now(),
        emisor_nit=jur["numero_documento"],
        emisor_razon_social=jur["razon_social"],
        receptor_nit="901000000",
        receptor_razon_social=f"{TAG} Empresa",
        subtotal=1000,
        total=1000,
    )
    r = api("POST", PRV, admin, json=jur)
    compra.refresh_from_db()
    deuda = _m("proveedores.CuentasPagar").filter(factura_uuid=compra.uuid).first()
    chk(
        "la compra pendiente queda enlazada y con cuenta por pagar",
        str(compra.proveedor_uuid) == _json(r).get("uuid")
        and deuda is not None
        and deuda.saldo == 1000,
        f"{compra.proveedor_uuid} {deuda}",
    )
    # Se retira para que las comprobaciones siguientes partan de un proveedor sin deudas.
    _m("proveedores.CuentasPagar").filter(factura_uuid=compra.uuid).delete()
    compra.delete()
    chk(
        "crear JURIDICA con representante -> 201",
        r.status_code == 201,
        f"{r.status_code} {r.text[:200]}",
    )
    pj = _json(r)
    pj_uuid = pj.get("uuid")
    pj_id = pj.get("id")
    chk(
        "nace con 1 representante principal",
        _m("proveedores.Representante")
        .filter(proveedor__numero_documento="963000001", es_principal=True)
        .count()
        == 1,
    )
    r = api("POST", PRV, admin, json=jur)
    chk("documento duplicado -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    # Tipo de suministro: obligatorio al crear, catalogo cerrado y filtro del directorio.
    sin_tipo = {k: v for k, v in jur.items() if k != "tipos_suministro"}
    r = api("POST", PRV, admin, json={**sin_tipo, "numero_documento": "963000099"})
    chk("proveedor sin tipo de suministro -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api(
        "POST", PRV, admin,
        json={**jur, "numero_documento": "963000098", "tipos_suministro": ["HERRAMIENTAS"]},
    )
    chk("tipo de suministro fuera del catalogo -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("GET", PRV + "?suministra=EQUIPOS", admin)
    nombres = [f.get("razon_social", "") for f in (_json(r).get("results") or _json(r) or [])]
    chk(
        "filtro suministra=EQUIPOS trae al proveedor y no al de mano de obra",
        r.status_code == 200 and f"{TAG} Juridica SAS" in nombres and f"{TAG} Natural" not in nombres,
        str(nombres)[:200],
    )
    r = api("POST", PRV, admin, json={**jur, "numero_documento": "963.000.001"})
    chk("documento con puntos = mismo documento -> 4xx", c4(r), f"{r.status_code}")
    nat = {
        "tipo_persona": "NATURAL",
        "tipo_documento": "CC",
        "numero_documento": "963000002",
        "razon_social": f"{TAG} Natural",
        "regimen_tributario": "NO_RESP",
        "tipos_suministro": ["MANO_OBRA"],
        "representante": {"numero_documento": "963000002"},
        "es_retenedor": True,
        "aplica_retefuente": True,
        "retefuente_porcentaje": "3.5",
    }
    r = api("POST", PRV, admin, json=nat)
    chk(
        "crear NATURAL (representante autogenerado) -> 201",
        r.status_code == 201,
        f"{r.status_code} {r.text[:200]}",
    )
    pn_uuid = _json(r).get("uuid")
    cfg = _m("contabilidad.ConfiguracionRetenciones").filter(nit_tercero="963000002")
    chk("retenciones sincronizadas a Contabilidad", cfg.count() >= 1, str(cfg.count()))

    # edicion
    chk(
        "VISOR PATCH proveedor -> 403",
        api("PATCH", f"{PRV}{pj_uuid}/", visor, json={"ciudad": "x"}).status_code == 403,
    )
    r = api("PATCH", f"{PRV}{pj_uuid}/", admin, json={"ciudad": "Bogota", "plazo_pago_dias": 60})
    chk("PATCH proveedor -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    chk(
        "PATCH no altera otros campos",
        _json(r).get("razon_social") == f"{TAG} Juridica SAS"
        and _json(r).get("email_contacto") == "juridica@prvsmk.test",
    )
    r = api("PATCH", f"{PRV}{pn_uuid}/", admin, json={"email_contacto": "nuevo@prvsmk.test"})
    chk(
        "PATCH de otro campo no borra retenciones",
        str(_json(r).get("retefuente_porcentaje")) in ("3.50", "3.5")
        and _json(r).get("es_retenedor") is True,
        str(_json(r).get("retefuente_porcentaje")),
    )
    for etiqueta, malo in (
        ("documento de otro", {"numero_documento": "963000002", "tipo_documento": "CC"}),
        ("razon social vacia", {"razon_social": ""}),
        ("email invalido", {"email_contacto": "zz"}),
        ("plazo negativo", {"plazo_pago_dias": -1}),
        (
            "retefuente 101",
            {"es_retenedor": True, "aplica_retefuente": True, "retefuente_porcentaje": "101"},
        ),
        ("tipo_persona invalido", {"tipo_persona": "ZZ"}),
    ):
        r = api("PATCH", f"{PRV}{pj_uuid}/", admin, json=malo)
        chk(f"PATCH proveedor {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    chk("proveedor 404", api("GET", f"{PRV}{CERO}/", admin).status_code == 404)
    for basura in ("zz", "zzzzzzzzzzzzzz", "99999999999999999999"):
        r = api("GET", f"{PRV}{basura}/", admin)
        chk(f"proveedor id basura '{basura}': 4xx", c4(r), f"{r.status_code}")
    r = api(
        "PUT",
        f"{PRV}{pj_uuid}/",
        admin,
        json={k: v for k, v in jur.items() if k != "representante"},
    )
    chk("PUT proveedor completo -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")

    # listados
    for ruta in (
        "",
        "?search=PRVSMK",
        "?search=963",
        "?page=zz",
        "?page_size=zz",
        "?ordering=razon_social",
        "exportar/",
        "import/plantilla/",
    ):
        r = api("GET", PRV + ruta, admin)
        chk(f"proveedores {ruta or 'lista'}: sin 5xx", r.status_code < 500, f"{r.status_code}")
    r = api("POST", PRV + "dt/", admin, json={"draw": 1, "start": 0, "length": 10})
    chk("proveedores dt: sin 5xx", r.status_code < 500, f"{r.status_code}")
    for ruta in (
        "render-offcanvas/crear/",
        f"render-offcanvas/editar/?id={pj_uuid}",
        f"render-offcanvas/detalle/?id={pj_uuid}",
        "render-offcanvas/editar/?id=zz",
        "render-offcanvas/importar/",
        "gestor-offcanvas/",
    ):
        r = api("GET", PRV + ruta, admin)
        chk(f"proveedores {ruta} sin 5xx", r.status_code < 500, f"{r.status_code}")

    # ------------------------------------------------------------------ representantes
    chk("anonimo representantes -> 401", api("GET", REP).status_code == 401)
    base = {
        "proveedor_uuid": pj_uuid,
        "tipo_documento": "CC",
        "numero_documento": "963222",
        "nombre_completo": "Pedro Rep",
        "email_contacto": "pedro@prvsmk.test",
        "es_principal": False,
    }
    chk("VISOR crear representante -> 403", api("POST", REP, visor, json=base).status_code == 403)
    for etiqueta, malo in (
        ("sin proveedor", {"proveedor_uuid": None}),
        ("proveedor inexistente", {"proveedor_uuid": CERO}),
        ("proveedor basura", {"proveedor_uuid": "zz"}),
        ("sin documento", {"numero_documento": ""}),
        ("sin nombre", {"nombre_completo": ""}),
        ("email invalido", {"email_contacto": "zz"}),
        ("tipo_documento invalido", {"tipo_documento": "ZZ"}),
        ("documento repetido", {"numero_documento": "963111"}),
        ("nombre lista", {"nombre_completo": ["a"]}),
    ):
        r = api("POST", REP, admin, json={**base, **malo})
        chk(f"representante {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", REP, admin, json=base)
    chk("crear representante -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    r2_uuid = _json(r).get("uuid")
    r = api(
        "POST",
        REP,
        admin,
        json={
            **base,
            "numero_documento": "963333",
            "nombre_completo": "Nuevo Principal",
            "email_contacto": "np@prvsmk.test",
            "es_principal": True,
        },
    )
    r3_uuid = _json(r).get("uuid")
    n_princ = (
        _m("proveedores.Representante")
        .filter(proveedor__numero_documento="963000001", es_principal=True)
        .count()
    )
    chk("un solo representante principal", n_princ == 1, str(n_princ))
    r = api("PATCH", f"{REP}{r3_uuid}/", admin, json={"es_principal": False})
    n_princ = (
        _m("proveedores.Representante")
        .filter(proveedor__numero_documento="963000001", es_principal=True)
        .count()
    )
    chk(
        "no se puede dejar al proveedor sin principal por PATCH",
        c4(r) or n_princ >= 1,
        f"{r.status_code} principales={n_princ}",
    )
    r = api("PATCH", f"{REP}{r2_uuid}/", admin, json={"cargo": "Gerente"})
    chk(
        "PATCH representante -> 200",
        r.status_code == 200 and _json(r).get("nombre_completo") == "Pedro Rep",
        f"{r.status_code} {r.text[:150]}",
    )
    for etiqueta, malo in (
        ("documento repetido", {"numero_documento": "963111"}),
        ("email invalido", {"email_contacto": "zz"}),
        ("nombre vacio", {"nombre_completo": ""}),
        ("tipo_documento invalido", {"tipo_documento": "ZZ"}),
    ):
        r = api("PATCH", f"{REP}{r2_uuid}/", admin, json=malo)
        chk(f"PATCH representante {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    chk(
        "VISOR PATCH/DELETE representante -> 403",
        api("PATCH", f"{REP}{r2_uuid}/", visor, json={}).status_code == 403
        and api("DELETE", f"{REP}{r2_uuid}/", visor).status_code == 403,
    )
    for ruta in ("", f"?proveedor_uuid={pj_uuid}", "?proveedor_uuid=zz", "?page=zz"):
        r = api("GET", REP + ruta, admin)
        chk(f"representantes {ruta or 'lista'}: sin 5xx", r.status_code < 500, f"{r.status_code}")
    chk(
        "representantes dt: sin 5xx",
        api("POST", REP + "dt/", admin, json={"draw": 1, "start": 0, "length": 5}).status_code
        < 500,
    )
    chk("representante 404", api("GET", f"{REP}{CERO}/", admin).status_code == 404)
    r = api("GET", f"{REP}zz/", admin)
    chk("representante uuid basura: sin 5xx", r.status_code < 500, f"{r.status_code}")
    principal = (
        _m("proveedores.Representante")
        .filter(proveedor__numero_documento="963000001", es_principal=True)
        .first()
    )
    r = api("GET", f"{REP}{principal.uuid}/vista-previa-eliminacion/", admin)
    chk(
        "el unico principal: la vista previa avisa que queda sin principal y no borra",
        r.status_code == 200
        and any("principal" in a for a in _json(r).get("avisos", []))
        and _m("proveedores.Representante").filter(pk=principal.pk).exists(),
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "DELETE representante secundario -> 200",
        api("DELETE", f"{REP}{r2_uuid}/", admin).status_code == 200,
    )
    chk("DELETE representante 404/4xx", c4(api("DELETE", f"{REP}{CERO}/", admin)))

    # ------------------------------------------------------------------ cuentas por pagar
    chk("anonimo cxp -> 401", api("GET", CXP).status_code == 401)
    ob = {
        "proveedor_uuid": pj_uuid,
        "numero_factura": f"{TAG}-OB1",
        "fecha_emision": str(HOY),
        "fecha_vencimiento": str(HOY + dt.timedelta(days=30)),
        "valor_total": "1000000",
    }
    chk("VISOR crear cxp -> 403", api("POST", CXP, visor, json=ob).status_code == 403)
    for etiqueta, malo in (
        ("sin proveedor", {"proveedor_uuid": None}),
        ("proveedor inexistente", {"proveedor_uuid": CERO}),
        ("proveedor basura", {"proveedor_uuid": "zz"}),
        ("valor 0", {"valor_total": "0"}),
        ("valor negativo", {"valor_total": "-5"}),
        ("valor texto", {"valor_total": "abc"}),
        ("valor enorme", {"valor_total": "9" * 30}),
        ("sin valor", {"valor_total": None}),
        ("vence antes de emitir", {"fecha_vencimiento": str(HOY - dt.timedelta(days=5))}),
        ("fecha basura", {"fecha_emision": "ayer"}),
        ("sin numero", {"numero_factura": ""}),
        ("numero largo", {"numero_factura": "F" * 80}),
    ):
        r = api("POST", CXP, admin, json={**ob, **malo})
        chk(f"cxp {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    chk(
        "ninguna cxp invalida quedo",
        _m("proveedores.CuentasPagar").filter(proveedor__razon_social__startswith=TAG).count() == 0,
        str(_m("proveedores.CuentasPagar").filter(proveedor__razon_social__startswith=TAG).count()),
    )
    _m("proveedores.CuentasPagar").filter(proveedor__razon_social__startswith=TAG).delete()
    r = api("POST", CXP, admin, json=ob)
    chk("crear cxp -> 201", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    cx_uuid = _json(r).get("uuid")
    chk(
        "nace SIN_PAGO con saldo = total",
        _json(r).get("estado_pago") == "SIN_PAGO"
        and str(_json(r).get("saldo")) in ("1000000.00", "1000000"),
    )
    r = api("POST", CXP, admin, json={**ob, "valor_total": "5"})
    chk(
        "cxp duplicada (mismo numero) no cambia el valor",
        c4(r) or str(_json(r).get("valor_total")) in ("1000000.00", "1000000"),
        f"{r.status_code} {_json(r).get('valor_total')}",
    )
    r = api(
        "POST", CXP, admin, json={**ob, "numero_factura": f"{TAG}-OB2", "valor_pagado": "300000"}
    )
    chk(
        "crear cxp con pagado inicial: no evade los abonos",
        c4(r) or str(_json(r).get("valor_pagado")) in ("0.00", "0"),
        f"{r.status_code} {_json(r).get('valor_pagado')}",
    )

    # edicion (PATCH/PUT)
    for etiqueta, cuerpo in (("valor_pagado", {"valor_pagado": "1000000"}),):
        r = api("PATCH", f"{CXP}{cx_uuid}/", admin, json=cuerpo)
        d = _json(api("GET", f"{CXP}{cx_uuid}/", admin))
        chk(
            f"PATCH cxp {etiqueta} no evade los abonos",
            c4(r)
            or (
                d.get("estado_pago") == "SIN_PAGO"
                and str(d.get("valor_total")) in ("1000000.00", "1000000")
            ),
            f"{r.status_code} estado={d.get('estado_pago')} total={d.get('valor_total')}",
        )
    r = api("PATCH", f"{CXP}{cx_uuid}/", admin, json={"observaciones": "llamar el lunes"})
    chk("PATCH cxp observaciones -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    for etiqueta, cuerpo in (
        ("vence antes de emitir", {"fecha_vencimiento": str(HOY - dt.timedelta(days=90))}),
        ("fecha basura", {"fecha_vencimiento": "ayer"}),
        ("numero de otra cxp", {"numero_factura": f"{TAG}-OB2"}),
    ):
        r = api("PATCH", f"{CXP}{cx_uuid}/", admin, json=cuerpo)
        chk(f"PATCH cxp {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    chk(
        "VISOR PATCH cxp -> 403",
        api("PATCH", f"{CXP}{cx_uuid}/", visor, json={"observaciones": "x"}).status_code == 403,
    )
    chk("cxp 404", api("GET", f"{CXP}{CERO}/", admin).status_code == 404)
    r = api("GET", f"{CXP}zz/", admin)
    chk("cxp uuid basura: sin 5xx", r.status_code < 500, f"{r.status_code}")

    # abonos
    AB = f"{CXP}{cx_uuid}/registrar-abono/"
    chk("VISOR abono -> 403", api("POST", AB, visor, json={"monto": "1"}).status_code == 403)
    for etiqueta, cuerpo in (
        ("monto 0", {"monto": "0"}),
        ("monto negativo", {"monto": "-5"}),
        ("monto texto", {"monto": "abc"}),
        ("monto enorme", {"monto": "9" * 30}),
        ("sin monto", {}),
        ("monto mayor al saldo", {"monto": "1000000.01"}),
        ("monto lista", {"monto": ["1"]}),
    ):
        r = api("POST", AB, admin, json=cuerpo)
        chk(f"abono {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    r = api("POST", AB, admin, json={"monto": "400000", "observaciones": "transferencia"})
    chk(
        "abono parcial -> 200 PARCIAL",
        r.status_code == 200 and _json(r).get("estado_pago") == "PARCIAL",
        f"{r.status_code} {r.text[:150]}",
    )
    chk("saldo = 600000", str(_json(r).get("saldo")) in ("600000.00", "600000"))
    r = api("GET", f"{CXP}{cx_uuid}/vista-previa-eliminacion/", admin)
    chk(
        "cxp con pagos: la vista previa avisa y no borra",
        r.status_code == 200
        and any("pagos" in a for a in _json(r).get("avisos", []))
        and _m("proveedores.CuentasPagar").filter(uuid=cx_uuid).exists(),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("PATCH", f"{CXP}{cx_uuid}/", admin, json={"valor_total": "1"})
    chk("PATCH valor_total con pagos registrados -> 4xx", c4(r), f"{r.status_code} {r.text[:120]}")
    r = api("POST", AB, admin, json={"monto": "600000"})
    chk(
        "abono final -> PAGADA",
        r.status_code == 200 and _json(r).get("estado_pago") == "PAGADA",
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("POST", AB, admin, json={"monto": "1"})
    chk("abono sobre PAGADA -> 4xx", c4(r), f"{r.status_code}")
    r = api("POST", f"{CXP}{CERO}/registrar-abono/", admin, json={"monto": "1"})
    chk("abono a cxp inexistente -> 4xx", c4(r), f"{r.status_code}")
    r = api("POST", f"{CXP}zz/registrar-abono/", admin, json={"monto": "1"})
    chk("abono a uuid basura: sin 5xx", r.status_code < 500, f"{r.status_code}")

    # pago con detalle (paridad con Cartera): registrar-pago -> historial -> reverso -> estado de cuenta
    r = api(
        "POST", CXP, admin, json={**ob, "numero_factura": f"{TAG}-OB9", "valor_total": "500000"}
    )
    pg_uuid = _json(r).get("uuid")
    chk(
        "crear cxp para pago con detalle -> 201",
        r.status_code == 201 and pg_uuid,
        f"{r.status_code}",
    )
    RP = f"{CXP}registrar-pago/"
    cuerpo_pago = {
        "aplicaciones": [{"cuenta_pagar_uuid": pg_uuid, "valor": "200000"}],
        "medio": "TRANSFERENCIA",
        "referencia": f"{TAG}-REF1",
    }
    chk("VISOR registrar-pago -> 403", api("POST", RP, visor, json=cuerpo_pago).status_code == 403)
    for etiqueta, malo in (
        ("sin aplicaciones", {"aplicaciones": []}),
        ("medio invalido", {"medio": "TRUEQUE"}),
        ("sin medio (D-P4)", {"medio": ""}),
        ("transferencia sin referencia (D-P4)", {"referencia": ""}),
        ("efectivo sin observacion (D-P4)", {"medio": "EFECTIVO", "observaciones": ""}),
        ("fecha futura", {"fecha": str(HOY + dt.timedelta(days=3))}),
        (
            "excede el saldo",
            {"aplicaciones": [{"cuenta_pagar_uuid": pg_uuid, "valor": "500000.01"}]},
        ),
        ("uuid basura", {"aplicaciones": [{"cuenta_pagar_uuid": "zz", "valor": "1"}]}),
    ):
        r = api("POST", RP, admin, json={**cuerpo_pago, **malo})
        chk(f"registrar-pago {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    # D-P2: el OPERADOR pide el pago (202, pendiente de aprobacion): no mueve saldos y se puede retirar
    r = api("POST", RP, ctx.operador, json=cuerpo_pago)
    sol = _json(r) if r.status_code == 202 else {}
    chk(
        "OPERADOR registrar-pago -> 202 PENDIENTE",
        r.status_code == 202 and sol.get("estado") == "PENDIENTE",
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("GET", f"{CXP}{pg_uuid}/historial-pagos/", visor)
    chk("la solicitud pendiente no crea pago", r.status_code == 200 and len(_json(r)) == 0)
    r = api("POST", RP, ctx.operador, json={**cuerpo_pago, "referencia": f"{TAG}-REF1B"})
    chk("segunda solicitud de la misma factura -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    chk(
        "VISOR cancelar solicitud -> 403",
        api("POST", f"{CXP}solicitudes-pago/{sol.get('uuid', CERO)}/cancelar/", visor).status_code
        == 403,
    )
    r = api("POST", f"{CXP}solicitudes-pago/{sol.get('uuid', CERO)}/cancelar/", ctx.operador)
    chk(
        "OPERADOR cancela su solicitud -> 200 CANCELADA",
        r.status_code == 200 and _json(r).get("estado") == "CANCELADA",
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("POST", RP, admin, json=cuerpo_pago)
    pagos = _json(r) if r.status_code == 201 else []
    chk(
        "ADMIN registrar-pago -> 201",
        r.status_code == 201 and len(pagos) == 1,
        f"{r.status_code} {r.text[:150]}",
    )
    pago_uuid = pagos[0]["uuid"] if pagos else CERO
    r = api("POST", RP, admin, json=cuerpo_pago)
    chk("misma referencia y medio -> 4xx (duplicado)", c4(r), f"{r.status_code}")
    r = api("GET", f"{CXP}{pg_uuid}/historial-pagos/", visor)
    chk(
        "VISOR historial-pagos -> 200 con 1 pago",
        r.status_code == 200 and len(_json(r)) == 1,
        f"{r.status_code}",
    )
    # pago manual sin soporte en Bancos: queda marcado "sin respaldo" y aparece en el informe
    SR = f"{CXP}pagos-sin-respaldo/"
    chk("anonimo pagos-sin-respaldo -> 401", api("GET", SR, None).status_code == 401)
    r = api("GET", SR, visor)
    cuerpo_sr = _json(r) if r.status_code == 200 else {}
    chk(
        "pagos-sin-respaldo incluye el pago manual",
        any(p.get("pago_uuid") == pago_uuid for p in cuerpo_sr.get("pagos", [])),
        f"{r.status_code}",
    )
    RS = f"{CXP}respaldar-pago/"
    cuerpo_rs = {
        "pago_uuid": pago_uuid,
        "transaccion_uuid": CERO,
        "motivo": "vinculo de prueba smoke",
    }
    chk(
        "OPERADOR respaldar-pago -> 403",
        api("POST", RS, ctx.operador, json=cuerpo_rs).status_code == 403,
    )
    chk("VISOR respaldar-pago -> 403", api("POST", RS, visor, json=cuerpo_rs).status_code == 403)
    for etiqueta, malo in (
        ("debito inexistente", {}),
        ("sin motivo", {"motivo": ""}),
        ("uuid basura", {"pago_uuid": "zz"}),
    ):
        r = api("POST", RS, admin, json={**cuerpo_rs, **malo})
        chk(f"respaldar-pago {etiqueta} -> 4xx", c4(r), f"{r.status_code} {r.text[:150]}")
    # comprobantes de pago saliente del correo (Entrega 4): permisos, validaciones y PDF
    chk(
        "anonimo soportes-candidatos -> 401",
        api("GET", f"{CXP}{pg_uuid}/soportes-candidatos/", None).status_code == 401,
    )
    chk(
        "VISOR soportes-candidatos -> 403",
        api("GET", f"{CXP}{pg_uuid}/soportes-candidatos/", visor).status_code == 403,
    )
    r = api("GET", f"{CXP}{pg_uuid}/soportes-candidatos/", ctx.operador)
    chk(
        "OPERADOR soportes-candidatos -> 200 lista",
        r.status_code == 200 and isinstance(_json(r), list),
        f"{r.status_code}",
    )
    chk(
        "VISOR buscar-soportes -> 403",
        api("POST", f"{CXP}{pg_uuid}/buscar-soportes/", visor, json={}).status_code == 403,
    )
    CS = f"{CXP}confirmar-soporte/"
    cuerpo_cs = {
        "soporte_uuid": CERO,
        "aplicaciones": [{"cuenta_pagar_uuid": pg_uuid, "valor": "1000"}],
    }
    chk("VISOR confirmar-soporte -> 403", api("POST", CS, visor, json=cuerpo_cs).status_code == 403)
    chk("confirmar-soporte inexistente -> 4xx", c4(api("POST", CS, ctx.operador, json=cuerpo_cs)))
    chk(
        "confirmar-soporte sin aplicaciones -> 4xx",
        c4(api("POST", CS, ctx.operador, json={**cuerpo_cs, "aplicaciones": []})),
    )
    chk(
        "confirmar-soporte uuid basura: sin 5xx",
        api("POST", CS, ctx.operador, json={**cuerpo_cs, "soporte_uuid": "zz"}).status_code < 500,
    )
    r = api("GET", f"{CXP}soportes-pago/{CERO}/pdf/", ctx.operador)
    chk("PDF de soporte inexistente -> 4xx", c4(r), f"{r.status_code}")
    r = api("GET", f"{CXP}soportes-pago/{CERO}/adjunto/", ctx.operador)
    chk("adjunto de soporte inexistente -> 404", r.status_code == 404, f"{r.status_code}")
    RV = f"{CXP}reversar-pago/"
    chk(
        "OPERADOR reversar-pago -> 403",
        api("POST", RV, ctx.operador, json={"pago_uuid": pago_uuid, "motivo": "x"}).status_code
        == 403,
    )
    chk(
        "reversar sin motivo -> 4xx",
        c4(api("POST", RV, admin, json={"pago_uuid": pago_uuid, "motivo": ""})),
    )
    r = api("POST", RV, admin, json={"pago_uuid": pago_uuid, "motivo": "pago mal registrado"})
    chk(
        "ADMIN reversar-pago -> 200 monto negativo",
        r.status_code == 200 and str(_json(r).get("monto")).startswith("-200000"),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("POST", RV, admin, json={"pago_uuid": pago_uuid, "motivo": "otra vez"})
    chk("reversar dos veces -> 4xx", c4(r), f"{r.status_code}")
    r = api("GET", f"{CXP}{pg_uuid}/", admin)
    chk(
        "tras el reverso el saldo vuelve a 500000",
        str(_json(r).get("saldo")) in ("500000.00", "500000"),
        f"{r.status_code} {r.text[:120]}",
    )
    r = api("GET", f"{CXP}{pg_uuid}/historial-pagos/", admin)
    chk(
        "historial: pago REVERSADO + reverso",
        r.status_code == 200 and len(_json(r)) == 2,
        f"{r.status_code}",
    )
    r = api("GET", f"{CXP}estado-cuenta/?proveedor_uuid={pj_uuid}", admin)
    chk(
        "estado de cuenta PDF -> 200",
        r.status_code == 200 and r.content[:4] == b"%PDF",
        f"{r.status_code}",
    )
    chk("estado de cuenta sin proveedor -> 4xx", c4(api("GET", f"{CXP}estado-cuenta/", admin)))
    r = api("DELETE", f"{CXP}{pg_uuid}/", admin)
    chk(
        "DELETE cxp con pagos reversados -> 200 (se lleva sus pagos y reversos)",
        r.status_code == 200
        and not _m("proveedores.CuentasPagar").filter(uuid=pg_uuid).exists()
        and not _m("proveedores.PagoProveedor").filter(cuenta_pagar__uuid=pg_uuid).exists(),
        f"{r.status_code} {r.text[:150]}",
    )

    # listados cxp
    for ruta in (
        "",
        f"?proveedor_uuid={pj_uuid}",
        "?proveedor_uuid=zz",
        "?estado_pago=zz",
        "?estado_pago=PAGADA",
        "?vencidas=true",
        "?search=PRVSMK",
        "?page=zz",
        "dashboard-kpis/",
        f"render-offcanvas/?uuid={cx_uuid}",
        "render-offcanvas/?uuid=zz",
        "render-offcanvas/",
    ):
        r = api("GET", CXP + ruta, admin)
        chk(f"cxp {ruta or 'lista'}: sin 5xx", r.status_code < 500, f"{r.status_code}")
    for etiqueta, cuerpo in (
        ("normal", {"draw": 1, "start": 0, "length": 10}),
        ("draw texto", {"draw": "x", "start": 0, "length": 10}),
        ("start texto", {"draw": 1, "start": "x", "length": 10}),
        ("length texto", {"draw": 1, "start": 0, "length": "x"}),
        (
            "order basura",
            {"draw": 1, "start": 0, "length": 10, "order": [{"column": "x", "dir": "asc"}]},
        ),
        ("order no lista", {"draw": 1, "start": 0, "length": 10, "order": "x"}),
        ("search no objeto", {"draw": 1, "start": 0, "length": 10, "search": "x"}),
    ):
        r = api("POST", CXP + "dt/", admin, json=cuerpo)
        chk(f"cxp dt {etiqueta}: sin 5xx", r.status_code < 500, f"{r.status_code}")
    # borrar una cxp manual sin pagos
    r = api("POST", CXP, admin, json={**ob, "numero_factura": f"{TAG}-OB3"})
    ob3 = _json(r).get("uuid")
    chk(
        "DELETE cxp manual sin pagos -> 200",
        api("DELETE", f"{CXP}{ob3}/", admin).status_code == 200,
    )
    chk("DELETE cxp 404/4xx", c4(api("DELETE", f"{CXP}{CERO}/", admin)))

    # ------------------------------------------------------------------ importacion masiva
    IMP = PRV + "import/"
    csv_ok = (
        "tipo_persona,tipo_documento,numero_documento,razon_social,regimen_tributario,email_contacto,plazo_pago_dias\n"
        f"JURIDICA,NIT,963000010,{TAG} Imp Uno,ORDINARIO,uno@prvsmk.test,30\n"
        f"JURIDICA,NIT,963000011,{TAG} Imp Dos,ORDINARIO,dos@prvsmk.test,45\n"
        f"JURIDICA,NIT,963000001,{TAG} Duplicado Del Sistema,ORDINARIO,dup@prvsmk.test,30\n"
        f"JURIDICA,NIT,963000012,,ORDINARIO,malo@prvsmk.test,30\n"
        f"JURIDICA,NIT,963000013,{TAG} Plazo Malo,ORDINARIO,x@prvsmk.test,abc\n"
    ).encode()
    chk(
        "VISOR import preview -> 403",
        api(
            "POST", IMP + "preview/", visor, files={"file": (f"{TAG}.csv", csv_ok, "text/csv")}
        ).status_code
        == 403,
    )
    chk(
        "import preview sin archivo -> 400", api("POST", IMP + "preview/", admin).status_code == 400
    )
    chk(
        "import preview extension invalida -> 415",
        api(
            "POST",
            IMP + "preview/",
            admin,
            files={"file": (f"{TAG}.exe", b"MZ", "application/octet-stream")},
        ).status_code
        == 415,
    )
    r = api(
        "POST",
        IMP + "preview/",
        admin,
        files={"file": (f"{TAG}.csv", b"\xff\xfe basura \x00", "text/csv")},
    )
    chk("import preview archivo basura -> 4xx", c4(r), f"{r.status_code} {r.text[:120]}")
    r = api(
        "POST",
        IMP + "preview/",
        admin,
        files={"file": (f"{TAG}.csv", b"columna_x,otra\n1,2\n", "text/csv")},
    )
    chk("import preview sin columnas conocidas -> 4xx", c4(r), f"{r.status_code} {r.text[:120]}")
    r = api("POST", IMP + "preview/", admin, files={"file": (f"{TAG}.csv", csv_ok, "text/csv")})
    chk("import preview -> 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
    b_uuid = _json(r).get("uuid")
    chk(
        "preview no crea proveedores",
        _m("proveedores.Proveedor").filter(numero_documento__in=["963000010", "963000011"]).count()
        == 0,
    )
    for ruta in ("validate/", "commit/"):
        chk(
            f"import {ruta} sin batch -> 400",
            api("POST", IMP + ruta, admin, json={}).status_code == 400,
        )
        r = api("POST", IMP + ruta, admin, json={"batch_uuid": CERO})
        chk(f"import {ruta} batch inexistente -> 404", r.status_code == 404, f"{r.status_code}")
        r = api("POST", IMP + ruta, admin, json={"batch_uuid": "zz"})
        chk(f"import {ruta} batch basura: sin 5xx", r.status_code < 500, f"{r.status_code}")
    chk(
        "VISOR import commit -> 403",
        api("POST", IMP + "commit/", visor, json={"batch_uuid": b_uuid}).status_code == 403,
    )
    r = api("POST", IMP + "commit/", admin, json={"batch_uuid": b_uuid})
    chk("commit sin validar -> 409", r.status_code == 409, f"{r.status_code} {r.text[:150]}")
    r = api("POST", IMP + "validate/", admin, json={"batch_uuid": b_uuid})
    chk("import validate -> 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
    chk(
        "validate separa validas e invalidas",
        _json(r).get("rows_valid") == 2 and _json(r).get("rows_invalid") >= 2,
        str(_json(r)),
    )
    r = api("GET", f"{IMP}{b_uuid}/", admin)
    chk("import detalle -> 200", r.status_code == 200, f"{r.status_code}")
    r = api("GET", f"{IMP}zz/", admin)
    chk("import detalle uuid basura: sin 5xx", r.status_code < 500, f"{r.status_code}")
    for qs in ("", "?status=INVALID", "?status=zz", "?page=zz"):
        r = api("GET", f"{IMP}{b_uuid}/rows/{qs}", admin)
        chk(f"import rows {qs or 'lista'}: sin 5xx", r.status_code < 500, f"{r.status_code}")
    r = api("GET", f"{IMP}zz/rows/", admin)
    chk("import rows uuid basura: sin 5xx", r.status_code < 500, f"{r.status_code}")
    r = api("POST", IMP + "commit/", admin, json={"batch_uuid": b_uuid})
    chk("import commit -> 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
    chk(
        "commit crea solo las 2 validas",
        _m("proveedores.Proveedor").filter(numero_documento__in=["963000010", "963000011"]).count()
        == 2
        and _json(r).get("rows_created") == 2,
        str(_json(r)),
    )
    r = api("POST", IMP + "commit/", admin, json={"batch_uuid": b_uuid})
    chk("commit repetido -> 409 (no duplica)", r.status_code == 409, f"{r.status_code}")
    r = api("POST", IMP + "preview/", admin, files={"file": (f"{TAG}.csv", csv_ok, "text/csv")})
    chk(
        "mismo archivo reutiliza el lote",
        r.status_code == 200 and _json(r).get("reused") is True,
        f"{r.status_code} {r.text[:120]}",
    )
    r = api("GET", PRV + "exportar/", admin)
    chk(
        "exportar CSV incluye los importados",
        r.status_code == 200 and "963000010" in r.text,
        f"{r.status_code}",
    )

    # ------------------------------------------------------------------ gobernanza (plantillas)
    PLT = PRV + "plantillas/"
    r = api("GET", PLT, visor)
    chk("VISOR lista plantillas -> 200", r.status_code == 200, f"{r.status_code}")
    ambitos = {p["ambito"] for p in _json(r)} if r.status_code == 200 else set()
    chk(
        "hay plantilla vigente NATURAL y JURIDICA", {"NATURAL", "JURIDICA"} <= ambitos, str(ambitos)
    )
    r = api("POST", PLT, visor, json={"nombre": f"{TAG} x"})
    chk("VISOR crear plantilla -> 403", r.status_code == 403)
    r = api("GET", PLT + "esquema/", admin)
    chk(
        "esquema de plantillas -> 200",
        r.status_code == 200 and _json(r).get("esquema"),
        f"{r.status_code}",
    )
    r = api("GET", PLT + "aplicable/?tipo_persona=JURIDICA", admin)
    chk(
        "reglas aplicables a JURIDICA exigen representante",
        r.status_code == 200 and _json(r)["parametros"]["requisitos"]["representante"],
        f"{r.status_code}",
    )
    r = api(
        "POST", PLT, admin, json={"nombre": f"{TAG} mal", "parametros": {"comercial": {"x": 1}}}
    )
    chk("plantilla con parametro desconocido -> 400", r.status_code == 400, f"{r.status_code}")
    r = api(
        "POST",
        PLT,
        admin,
        json={
            "nombre": f"{TAG} Plazo corto",
            "ambito": "NATURAL",
            "parametros": {"comercial": {"plazo_pago_max_dias": 30}},
        },
    )
    chk(
        "crear plantilla -> 201 (borrador)",
        r.status_code == 201 and not _json(r)["activa"],
        f"{r.status_code} {r.text[:150]}",
    )
    plt = _json(r).get("uuid")
    nat = {
        "tipo_persona": "NATURAL",
        "tipo_documento": "CC",
        "numero_documento": "963000009",
        "razon_social": f"{TAG} Natural Plt",
        "regimen_tributario": "NO_RESP",
        "tipos_suministro": ["MANO_OBRA"],
        "plazo_pago_dias": 60,
        "plantilla_uuid": plt,
    }
    r = api("POST", PRV, admin, json=nat)
    chk(
        "proveedor bajo plantilla con plazo maximo 30, plazo 60 -> 400",
        r.status_code == 400 and "plazo_pago_dias" in _json(r),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("POST", PRV, admin, json={**nat, "plazo_pago_dias": 30})
    chk(
        "proveedor con plazo 30 -> 201 con copia",
        r.status_code == 201 and _json(r).get("plantilla_snapshot", {}).get("uuid") == plt,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("POST", f"{PLT}{plt}/duplicar/", admin, json={})
    chk(
        "duplicar plantilla -> 201 version 2",
        r.status_code == 201 and _json(r).get("version") == 2,
        f"{r.status_code}",
    )
    dup = _json(r).get("uuid")
    r = api("POST", f"{PLT}{plt}/activar/", visor)
    chk("VISOR activar plantilla -> 403", r.status_code == 403, f"{r.status_code}")
    r = api("DELETE", f"{PLT}{dup}/", admin)
    chk("eliminar borrador de plantilla -> 200", r.status_code == 200, f"{r.status_code}")

    # ------------------------------------------------------------------ borrado en cascada
    chk(
        "VISOR DELETE proveedor -> 403", api("DELETE", f"{PRV}{pj_uuid}/", visor).status_code == 403
    )
    cuentas = _m("proveedores.CuentasPagar").filter(proveedor__numero_documento="963000001")
    pagos = _m("proveedores.PagoProveedor").filter(
        cuenta_pagar__proveedor__numero_documento="963000001"
    )
    facturas_ligadas = list(cuentas.values_list("factura_uuid", flat=True))
    r = api("GET", f"{PRV}{pj_uuid}/vista-previa-eliminacion/", admin)
    chk(
        "vista previa del proveedor 200 y no borra",
        r.status_code == 200 and cuentas.exists(),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("DELETE", f"{PRV}{pj_uuid}/", admin)
    chk(
        "DELETE proveedor con cuentas por pagar y pagos -> 200",
        r.status_code == 200,
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "la cuenta por pagar y sus pagos se fueron con el proveedor",
        not cuentas.exists() and not pagos.exists(),
    )
    chk(
        "las facturas de compra se conservan sin el vinculo",
        all(
            _m("facturas.Factura").filter(uuid=u, proveedor_uuid__isnull=True).exists()
            for u in facturas_ligadas
            if _m("facturas.Factura").filter(uuid=u).exists()
        ),
    )
    r = api("DELETE", f"{PRV}{pn_uuid}/", admin)
    chk(
        "DELETE proveedor sin cuentas -> 200",
        r.status_code == 200,
        f"{r.status_code} {r.text[:150]}",
    )
    chk("DELETE proveedor 404", api("DELETE", f"{PRV}{CERO}/", admin).status_code == 404)
    del pj_id
