"""
CRUD y flujo secuencial de Contabilidad por la API:

    cuentas contables (CRUD, jerarquia, borrado protegido) -> tipos de comprobante ->
    periodo -> asiento BORRADOR con movimientos -> aprobar -> inmutabilidad -> contabilizar-manual
    -> retenciones / configuracion -> libro diario y reportes -> cierre de periodo.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\contabilidad_flujo.py

Todo lo creado lleva CTBSMK (cuentas con codigo CTB..., periodos 2097-xx) y se borra por ORM.
"""

from __future__ import annotations

import datetime as dt

from django.apps import apps

TAG = "CTBSMK"
BASE = "/api/v1/contabilidad/"
CUENTAS = BASE + "cuentas-contables/"
ASIENTOS = BASE + "asientos-contables/"
MOVS = BASE + "movimientos-contables/"
PERIODOS = BASE + "periodos-contables/"
TIPOS = BASE + "tipos-comprobante/"
PENDIENTES = BASE + "pendientes/"
RETEN = BASE + "retenciones/"


def _m(label):
    return apps.get_model(label)._default_manager


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def _limpiar():
    # Borra datos de prueba que pueden estar en un periodo cerrado: se autoriza solo aqui.
    from apps.contabilidad.guarda import periodo_cerrado_autorizado, reapertura_autorizada

    with periodo_cerrado_autorizado(), reapertura_autorizada():
        _borrar_datos_de_prueba()


def _borrar_datos_de_prueba():
    consultas = [
        lambda: _m("facturas.Factura").filter(numero__startswith=TAG),
        lambda: _m("contabilidad.MovimientoContable").filter(asiento__descripcion__startswith=TAG),
        lambda: _m("contabilidad.AsientoContable").filter(descripcion__startswith=TAG),
        lambda: _m("contabilidad.AsientoContable").filter(
            id__in=_m("contabilidad.MovimientoContable")
            .filter(cuenta__nombre__startswith=TAG)
            .values("asiento_id")
        ),
        lambda: _m("contabilidad.Retencion").filter(documento_origen_modelo__startswith=TAG),
        lambda: _m("contabilidad.ConfiguracionRetenciones").filter(nit_tercero__startswith="97"),
        lambda: _m("contabilidad.TipoComprobante").filter(codigo__startswith="CTB"),
        lambda: _m("contabilidad.BitacoraPeriodo").filter(periodo__periodo__startswith="2097-"),
        lambda: _m("contabilidad.PeriodoContable").filter(periodo__startswith="2097-"),
        lambda: _m("contabilidad.CuentaContable").filter(cuenta_padre__nombre__startswith=TAG),
        lambda: _m("contabilidad.CuentaContable").filter(nombre__startswith=TAG),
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


def _factura(n):
    return (
        _m("facturas.Factura")
        .create(
            numero=f"{TAG}-F{n:03d}",
            prefijo="CT",
            consecutivo=n,
            tipo="FE",
            naturaleza="VENTA",
            estado="ACEPTADA",
            fecha_emision=dt.date(2097, 1, 15),
            emisor_nit="900123456",
            emisor_razon_social="Empresa",
            receptor_nit="900298074",
            receptor_razon_social=f"{TAG} receptor",
            subtotal=1000,
            impuestos=0,
            total=1000,
            cufe=f"{TAG}cufe{n:03d}",
        )
        .id
    )


def run(ctx):
    fid = _factura
    ctx.cleanup(_limpiar)
    _limpiar()

    api = ctx.api
    chk = ctx.check
    admin, visor = ctx.admin, ctx.visor
    Cuenta = _m("contabilidad.CuentaContable")
    Asiento = _m("contabilidad.AsientoContable")
    Periodo = _m("contabilidad.PeriodoContable")

    # ---- 0. Acceso ----
    for ruta in (CUENTAS, ASIENTOS, PERIODOS, TIPOS, RETEN, BASE + "libro-diario/"):
        chk(f"anonimo {ruta} -> 401", api("GET", ruta).status_code == 401)
        chk(f"VISOR lee {ruta} -> 200", api("GET", ruta, visor).status_code == 200)

    # ---- 1. Cuentas contables ----
    cuerpo = {
        "codigo": "97",
        "nombre": f"{TAG} raiz",
        "tipo": "ACTIVO",
        "nivel": 1,
    }
    r = api("POST", CUENTAS, admin, json=cuerpo)
    chk("crear cuenta -> 201", r.status_code == 201, r.text[:250])
    uc = _json(r).get("uuid")
    uc_id0 = _json(r).get("id")
    chk(
        "VISOR crear cuenta -> 403",
        api("POST", CUENTAS, visor, json={**cuerpo, "codigo": "CTB999"}).status_code == 403,
    )
    r = api("POST", CUENTAS, admin, json=cuerpo)
    chk("codigo duplicado -> 4xx", 400 <= r.status_code < 500, f"{r.status_code} {r.text[:200]}")
    for etiqueta, parche in (
        ("sin codigo", {"codigo": ""}),
        ("tipo invalido", {"tipo": "XX"}),
        ("nivel 0", {"nivel": 0}),
        ("nivel 9", {"nivel": 9}),
        ("nivel negativo", {"nivel": -1}),
        ("codigo largo", {"codigo": "CTB" + "9" * 30}),
        ("codigo con espacios", {"codigo": "CTB 77"}),
        ("nombre vacio", {"nombre": ""}),
        ("padre inexistente", {"cuenta_padre": 99999999}),
        ("padre basura", {"cuenta_padre": "xx"}),
    ):
        r = api("POST", CUENTAS, admin, json={**cuerpo, "codigo": "CTB901", **parche})
        chk(
            f"cuenta {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:200]}",
        )
        Cuenta.filter(codigo__in=["CTB901", "CTB 77"]).delete()
    # hijas / auxiliar nivel 6
    r = api(
        "POST",
        CUENTAS,
        admin,
        json={
            "codigo": "970001",
            "nombre": f"{TAG} aux deb",
            "tipo": "ACTIVO",
            "nivel": 6,
            "cuenta_padre": uc_id0,
        },
    )
    chk("crear auxiliar con padre -> 201", r.status_code == 201, r.text[:250])
    ua1 = _json(r).get("uuid")
    r = api(
        "POST",
        CUENTAS,
        admin,
        json={"codigo": "970002", "nombre": f"{TAG} aux hab", "tipo": "INGRESO", "nivel": 6},
    )
    chk("crear auxiliar sin padre -> 201", r.status_code == 201, r.text[:250])
    ua2 = _json(r).get("uuid")
    if not (uc and ua1 and ua2):
        print("   sin cuentas base: se omite el resto")
        return
    chk("detalle cuenta -> 200", api("GET", f"{CUENTAS}{uc}/", admin).status_code == 200)
    chk(
        "cuenta uuid inexistente -> 404",
        api("GET", f"{CUENTAS}00000000-0000-0000-0000-000000000000/", admin).status_code == 404,
    )
    chk("cuenta uuid basura -> 404", api("GET", f"{CUENTAS}zz/", admin).status_code == 404)
    for qs in (
        "search=CTB",
        "tipo=ACTIVO",
        "activa=true",
        "codigo_prefix=CTB",
        "solo_auxiliares=true",
        "app_origen=gastos",
        "ordering=-codigo",
        "uuid=zz",
    ):
        r = api("GET", f"{CUENTAS}?{qs}", admin)
        chk(f"lista cuentas ?{qs}: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")
    chk(
        "cuentas-proveedor -> 200",
        api("GET", f"{CUENTAS}cuentas-proveedor/", admin).status_code == 200,
    )
    r = api("PATCH", f"{CUENTAS}{uc}/", admin, json={"nombre": f"{TAG} raiz editada"})
    chk("PATCH nombre -> 200", r.status_code == 200, r.text[:200])
    chk(
        "PATCH VISOR -> 403",
        api("PATCH", f"{CUENTAS}{uc}/", visor, json={"nombre": "x"}).status_code == 403,
    )
    uc_id = Cuenta.get(uuid=uc).id
    for campo, valor in (
        ("id", 999999),
        ("uuid", "00000000-0000-0000-0000-000000000000"),
        ("tipo", "XX"),
        ("nivel", 99),
        ("cuenta_padre", uc_id0),
    ):
        r = api("PATCH", f"{CUENTAS}{uc}/", admin, json={campo: valor})
        chk(
            f"PATCH {campo}={valor}: 4xx o ignorado, sin 5xx",
            r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
        chk(f"PATCH {campo} no cambia la identidad", Cuenta.filter(id=uc_id, uuid=uc).exists())
    Cuenta.filter(id=uc_id).update(cuenta_padre=None, tipo="ACTIVO", nivel=1)
    r = api("GET", f"{CUENTAS}{uc}/vista-previa-eliminacion/", admin)
    chk(
        "vista previa de borrar una cuenta -> 200",
        r.status_code == 200,
        f"{r.status_code} {r.text[:150]}",
    )
    chk("VISOR borrar cuenta -> 403", api("DELETE", f"{CUENTAS}{uc}/", visor).status_code == 403)
    chk(
        "sincronizar catalogo: sin 5xx",
        api("POST", f"{CUENTAS}sincronizar/", admin).status_code < 500,
    )
    chk("VISOR sincronizar -> 403", api("POST", f"{CUENTAS}sincronizar/", visor).status_code == 403)

    # ---- 2. Catalogo NIIF y tipos de comprobante ----
    chk("catalogo-niif lista -> 200", api("GET", BASE + "catalogo-niif/", admin).status_code == 200)
    chk(
        "catalogo buscar-por-tipo sin param: sin 5xx",
        api("GET", BASE + "catalogo-niif/buscar-por-tipo/", admin).status_code < 500,
    )
    chk(
        "catalogo buscar-por-tipo ACTIVO: sin 5xx",
        api("GET", BASE + "catalogo-niif/buscar-por-tipo/?tipo=ACTIVO", admin).status_code < 500,
    )
    r = api("POST", TIPOS, admin, json={"codigo": "CTB1", "nombre": f"{TAG} tipo", "prefijo": "CT"})
    chk("crear tipo comprobante -> 201", r.status_code == 201, r.text[:250])
    ut = _json(r).get("uuid")
    TC = _m("contabilidad.TipoComprobante")
    r = api("POST", TIPOS, admin, json={"codigo": "CTB1", "nombre": "dup"})
    chk(
        "tipo codigo duplicado -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("POST", TIPOS, admin, json={"codigo": "CTB2", "nombre": "x", "prefijo": "PREFIJOLARGO"})
    chk("tipo prefijo largo -> 4xx", 400 <= r.status_code < 500, f"{r.status_code} {r.text[:150]}")
    r = api("POST", TIPOS, admin, json={"codigo": "CTB3", "nombre": "x", "consecutivo_actual": -5})
    chk(
        "tipo consecutivo negativo -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "VISOR crear tipo -> 403",
        api("POST", TIPOS, visor, json={"codigo": "CTB4", "nombre": "x"}).status_code == 403,
    )
    if ut:
        r = api("PATCH", f"{TIPOS}{ut}/", admin, json={"consecutivo_actual": 0})
        chk(
            "tipo PATCH consecutivo_actual=0: sin 5xx",
            r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
        TC.filter(uuid=ut).update(consecutivo_actual=1)
        r = api("DELETE", f"{TIPOS}{ut}/", admin)
        chk("tipo DELETE: sin 5xx", r.status_code < 500 or r.status_code == 405, f"{r.status_code}")
        if r.status_code in (204,):
            r = api(
                "POST",
                TIPOS,
                admin,
                json={"codigo": "CTB1", "nombre": f"{TAG} tipo", "prefijo": "CT"},
            )
            ut = _json(r).get("uuid")
    tipo = TC.filter(codigo="CTB1").first()

    # ---- 3. Periodos ----
    Periodo.filter(periodo__startswith="2097-").delete()
    r = api(
        "POST",
        PERIODOS,
        admin,
        json={"periodo": "2097-01", "fecha_inicio": "2097-01-01", "fecha_fin": "2097-01-31"},
    )
    chk(
        "crear periodo 2097-01: 201 o 4xx por anterior abierto, sin 5xx",
        r.status_code < 500,
        f"{r.status_code} {r.text[:200]}",
    )
    p = Periodo.filter(periodo="2097-01").first()
    if p is None:
        p = Periodo.create(
            periodo="2097-01",
            fecha_inicio=dt.date(2097, 1, 1),
            fecha_fin=dt.date(2097, 1, 31),
            estado="ABIERTO",
        )
    up = str(p.uuid)
    for etiqueta, cuerpo_p in (
        (
            "fechas invertidas",
            {"periodo": "2097-02", "fecha_inicio": "2097-02-28", "fecha_fin": "2097-02-01"},
        ),
        (
            "formato malo",
            {"periodo": "xx", "fecha_inicio": "2097-02-01", "fecha_fin": "2097-02-28"},
        ),
        (
            "fecha invalida",
            {"periodo": "2097-03", "fecha_inicio": "2097-13-01", "fecha_fin": "2097-03-31"},
        ),
        (
            "duplicado",
            {"periodo": "2097-01", "fecha_inicio": "2097-01-01", "fecha_fin": "2097-01-31"},
        ),
    ):
        r = api("POST", PERIODOS, admin, json=cuerpo_p)
        chk(
            f"periodo {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:200]}",
        )
    chk(
        "VISOR crear periodo -> 403",
        api("POST", PERIODOS, visor, json={"periodo": "2097-05"}).status_code == 403,
    )
    chk("detalle periodo -> 200", api("GET", f"{PERIODOS}{up}/", admin).status_code == 200)

    # ---- 4. Asientos ----
    hoy = "2097-01-15"
    mov = lambda cod, d, h: {"cuenta_codigo": cod, "debe": d, "haber": h}  # noqa: E731
    base = {"fecha": hoy, "descripcion": f"{TAG} asiento uno"}
    r = api(
        "POST",
        ASIENTOS,
        admin,
        json={
            **base,
            "movimientos": [mov("970001", "1000", "0"), mov("970002", "0", "1000")],
        },
    )
    chk("crear asiento cuadrado -> 201", r.status_code == 201, r.text[:250])
    ua = _json(r).get("uuid")
    casos = (
        (
            "movimientos con cuenta inexistente",
            [mov("NOEXISTE", "10", "0"), mov("970002", "0", "10")],
        ),
        ("cuenta no auxiliar (nivel 1)", [mov("97", "10", "0"), mov("970002", "0", "10")]),
        ("linea en cero", [mov("970001", "0", "0"), mov("970002", "0", "10")]),
        ("debe y haber a la vez", [mov("970001", "5", "5"), mov("970002", "0", "10")]),
        ("monto negativo", [mov("970001", "-10", "0"), mov("970002", "0", "-10")]),
        ("monto no numerico", [mov("970001", "abc", "0"), mov("970002", "0", "10")]),
        (
            "monto desmesurado",
            [
                mov("970001", "99999999999999999999", "0"),
                mov("970002", "0", "99999999999999999999"),
            ],
        ),
    )
    for etiqueta, movs in casos:
        r = api(
            "POST",
            ASIENTOS,
            admin,
            json={**base, "descripcion": f"{TAG} {etiqueta}", "movimientos": movs},
        )
        chk(
            f"asiento {etiqueta} -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:200]}",
        )
    r = api(
        "POST",
        ASIENTOS,
        admin,
        json={
            **base,
            "descripcion": f"{TAG} descuadrado",
            "estado": "APROBADO",
            "movimientos": [mov("970001", "10", "0"), mov("970002", "0", "5")],
        },
    )
    chk(
        "asiento APROBADO descuadrado -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:200]}",
    )
    r = api(
        "POST",
        ASIENTOS,
        admin,
        json={"fecha": "2097-13-45", "descripcion": f"{TAG} fecha", "movimientos": []},
    )
    chk(
        "asiento fecha invalida -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:200]}",
    )
    r = api("POST", ASIENTOS, admin, json={"descripcion": f"{TAG} sin fecha", "movimientos": []})
    chk("asiento sin fecha -> 4xx", 400 <= r.status_code < 500, f"{r.status_code} {r.text[:200]}")
    r = api(
        "POST",
        ASIENTOS,
        admin,
        json={
            **base,
            "descripcion": f"{TAG} fuera de periodo",
            "fecha": "2097-06-15",
            "movimientos": [],
        },
    )
    chk(
        "asiento fuera de todo periodo: sin 5xx",
        r.status_code < 500,
        f"{r.status_code} {r.text[:200]}",
    )
    chk("VISOR crear asiento -> 403", api("POST", ASIENTOS, visor, json=base).status_code == 403)
    if not ua:
        print("   sin asiento base: se omite el resto")
        return
    r = api("GET", f"{ASIENTOS}{ua}/", admin)
    chk("detalle asiento -> 200", r.status_code == 200)
    for qs in (
        "search=CTBSMK",
        "estado=BORRADOR",
        "estado=ZZ",
        "fecha__gte=2097-01-01",
        "ordering=-fecha",
        "page=0",
    ):
        r = api("GET", f"{ASIENTOS}?{qs}", admin)
        chk(
            f"lista asientos ?{qs}: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}"
        )
    # edicion en BORRADOR
    r = api("PATCH", f"{ASIENTOS}{ua}/", admin, json={"descripcion": f"{TAG} asiento uno editado"})
    chk("PATCH descripcion BORRADOR -> 200", r.status_code == 200, r.text[:200])
    r = api("PATCH", f"{ASIENTOS}{ua}/", admin, json={"fecha": "2097-01-20"})
    chk("PATCH fecha dentro del periodo -> 200", r.status_code == 200, r.text[:200])
    r = api("PATCH", f"{ASIENTOS}{ua}/", admin, json={"estado": "XX"})
    chk(
        "PATCH estado invalido -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    for campo, valor in (
        ("numero", f"{TAG}-HACK"),
        ("total_debe", "1"),
        ("documento_origen_id", 5),
    ):
        antes = Asiento.get(uuid=ua)
        r = api("PATCH", f"{ASIENTOS}{ua}/", admin, json={campo: valor})
        despues = Asiento.get(uuid=ua)
        chk(f"PATCH {campo}: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")
        chk(
            f"PATCH {campo} no altera lo derivado",
            getattr(antes, campo) == getattr(despues, campo),
            f"{getattr(antes, campo)} -> {getattr(despues, campo)}",
        )
    # movimientos sueltos
    a_id = Asiento.get(uuid=ua).id
    r = api("GET", MOVS + f"?asiento={a_id}", admin)
    chk("lista movimientos -> 200", r.status_code == 200)
    # aprobar
    chk("VISOR aprobar -> 403", api("POST", f"{ASIENTOS}{ua}/aprobar/", visor).status_code == 403)
    r = api("POST", f"{ASIENTOS}{ua}/aprobar/", admin)
    chk("aprobar -> 200", r.status_code == 200, r.text[:200])
    chk(
        "aprobar de nuevo (idempotente) -> 200",
        api("POST", f"{ASIENTOS}{ua}/aprobar/", admin).status_code == 200,
    )
    chk("asiento APROBADO", Asiento.get(uuid=ua).estado == "APROBADO")
    r = api("PATCH", f"{ASIENTOS}{ua}/", admin, json={"descripcion": "x"})
    chk("PATCH asiento APROBADO -> 4xx", 400 <= r.status_code < 500, f"{r.status_code}")
    chk("aprobar asigna consecutivo", bool(Asiento.get(uuid=ua).numero_comprobante))
    # sin reversos: se corrige borrando y generando de nuevo (se prueba sobre un segundo asiento)
    r = api(
        "POST",
        ASIENTOS,
        admin,
        json={
            "fecha": hoy,
            "descripcion": f"{TAG} asiento para eliminar",
            "movimientos": [mov("970001", "5", "0"), mov("970002", "0", "5")],
        },
    )
    chk("crear asiento a eliminar -> 201", r.status_code == 201, r.text[:250])
    ub = _json(r).get("uuid")
    if ub:
        uno = f"{ASIENTOS}{ub}/"
        chk("aprobar el segundo -> 200", api("POST", f"{uno}aprobar/", admin).status_code == 200)
        chk("VISOR recrear -> 403", api("POST", f"{uno}recrear/", visor).status_code == 403)
        r = api("POST", f"{uno}recrear/", ctx.operador)
        chk("OPERADOR recrear -> 403", r.status_code == 403, f"{r.status_code}")
        r = api("POST", f"{uno}recrear/", admin)
        chk(
            "recrear asiento sin documento -> 422",
            r.status_code == 422,
            f"{r.status_code} {r.text[:150]}",
        )
        chk("recrear fallido no borra", Asiento.filter(uuid=ub).exists())
        chk("VISOR eliminar APROBADO -> 403", api("DELETE", uno, visor).status_code == 403)
        chk(
            "OPERADOR eliminar APROBADO -> 403", api("DELETE", uno, ctx.operador).status_code == 403
        )
        r = api("DELETE", uno, admin)
        chk(
            "ADMIN eliminar APROBADO -> 200",
            r.status_code == 200,
            f"{r.status_code} {r.text[:150]}",
        )
        chk("el asiento eliminado no existe", not Asiento.filter(uuid=ub).exists())
    # reportes
    for sufijo in (
        "reporte/",
        "reporte-balance-prueba/",
        "reporte-conciliaciones/",
        "reporte-estado-resultados/",
        "reporte-retenciones/",
        "reporte-auxiliar-terceros/",
    ):
        for qs in (
            "",
            "?periodo=2097-01",
            "?fecha_inicio=2097-01-01&fecha_fin=2097-01-31",
            "?fecha_inicio=xx",
            "?periodo=zz",
            "?anio=2097",
            "?anio=zz",
        ):
            r = api("GET", f"{ASIENTOS}{sufijo}{qs}", admin)
            chk(f"{sufijo}{qs}: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")
    auxiliar = f"{ASIENTOS}reporte-libro-auxiliar/?fecha_inicio=2097-01-01&fecha_fin=2097-12-31"
    r = api("GET", f"{auxiliar}&cuentas=22,2335", visor)
    chk(
        "libro auxiliar -> 200 con saldo corrido",
        r.status_code == 200 and "saldo_final" in r.json(),
        f"{r.status_code} {r.text[:150]}",
    )
    for qs in ("", "&cuentas=abc", "&cuentas=1305&tercero=%27"):
        r = api("GET", f"{auxiliar}{qs}", admin)
        chk(
            f"libro auxiliar {qs or 'sin cuentas'} -> rechazado",
            r.status_code in (400, 422),
            f"{r.status_code}",
        )
    # clasificar el concepto de las retenciones (ADMIN; un rango sin retenciones no cambia nada)
    cls = f"{BASE}retenciones/clasificar/"
    r = api("POST", cls, admin, json={"concepto": "SERVICIOS", "porcentaje": "97.00"})
    chk(
        "clasificar retenciones sin coincidencias -> 200 con 0",
        r.status_code == 200 and r.json().get("actualizadas") == 0,
        f"{r.status_code} {r.text[:120]}",
    )
    r = api("POST", cls, admin, json={"concepto": "INVENTADO", "porcentaje": "4"})
    chk("clasificar concepto invalido -> 400", r.status_code == 400, f"{r.status_code}")
    r = api("POST", cls, visor, json={"concepto": "SERVICIOS", "porcentaje": "4"})
    chk("VISOR clasificar retenciones -> 403", r.status_code == 403, f"{r.status_code}")
    for qs in (
        "",
        "?periodo=2097-01",
        "?periodo=zz",
        "?fecha_inicio=xx&fecha_fin=yy",
        "?fecha_inicio=2097-02-01&fecha_fin=2097-01-01",
    ):
        r = api("GET", f"{BASE}libro-diario/{qs}", admin)
        chk(f"libro-diario{qs}: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")

    # ---- 5. contabilizar-manual ----
    if tipo is not None:
        lin = lambda cod, d, h: {"cuenta_codigo": cod, "debe": d, "haber": h}  # noqa: E731
        man = {
            "app_label": "facturas",
            "modelo": "Factura",
            "documento_id": fid(0),
            "documento_numero": f"{TAG}-DOC",
            "tipo_comprobante_id": tipo.id,
            "periodo_uuid": up,
            "fecha": hoy,
            "descripcion": f"{TAG} manual",
            "lineas": [lin("970001", "500", "0"), lin("970002", "0", "500")],
        }
        r = api("POST", PENDIENTES + "contabilizar-manual/", admin, json=man)
        chk("contabilizar-manual -> 201", r.status_code == 201, r.text[:250])
        r = api("POST", PENDIENTES + "contabilizar-manual/", admin, json=man)
        chk(
            "contabilizar-manual repetido -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
        chk(
            "VISOR contabilizar-manual -> 403",
            api("POST", PENDIENTES + "contabilizar-manual/", visor, json=man).status_code == 403,
        )
        for etiqueta, parche in (
            (
                "descuadrado",
                {
                    "documento_id": fid(55),
                    "lineas": [lin("970001", "500", "0"), lin("970002", "0", "400")],
                },
            ),
            ("fecha fuera del periodo", {"documento_id": fid(56), "fecha": "2097-03-15"}),
            (
                "periodo inexistente",
                {"documento_id": fid(57), "periodo_uuid": "00000000-0000-0000-0000-000000000000"},
            ),
            (
                "tipo comprobante inexistente",
                {"documento_id": fid(58), "tipo_comprobante_id": 99999999},
            ),
            ("una sola linea", {"documento_id": fid(59), "lineas": [lin("970001", "500", "0")]}),
            (
                "cuenta de codigo basura",
                {
                    "documento_id": fid(60),
                    "lineas": [lin("ZZ ??", "500", "0"), lin("970002", "0", "500")],
                },
            ),
            (
                "cuenta no auxiliar",
                {
                    "documento_id": fid(61),
                    "lineas": [lin("97", "500", "0"), lin("970002", "0", "500")],
                },
            ),
            (
                "documento inexistente",
                {"documento_id": 987662, "documento_numero": f"{TAG}-NOEXISTE"},
            ),
        ):
            r = api("POST", PENDIENTES + "contabilizar-manual/", admin, json={**man, **parche})
            chk(
                f"manual {etiqueta} -> 4xx",
                400 <= r.status_code < 500,
                f"{r.status_code} {r.text[:200]}",
            )
    chk("pendientes lista: sin 5xx", api("GET", PENDIENTES, admin).status_code < 500)

    # ---- 6. Retenciones ----
    chk("retenciones lista -> 200", api("GET", RETEN, admin).status_code == 200)
    chk(
        "obtener-por-tercero sin nit -> 400",
        api("GET", RETEN + "obtener-por-tercero/", admin).status_code == 400,
    )
    r = api("GET", RETEN + "obtener-por-tercero/?nit=97000001&tipo_tercero=ZZ&naturaleza=ZZ", admin)
    chk(
        "obtener-por-tercero con tipo basura: sin 5xx",
        r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "obtener-por-documento sin params -> 400",
        api("GET", RETEN + "obtener-por-documento/", admin).status_code == 400,
    )
    r = api("GET", RETEN + "obtener-por-documento/?app=gastos&modelo=X&id=abc", admin)
    chk(
        "obtener-por-documento id no numerico -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api(
        "POST",
        RETEN,
        admin,
        json={
            "tipo": "RETEFUENTE",
            "porcentaje": "4",
            "base": "1000",
            "monto": "40",
            "naturaleza": "COMPRA",
            "documento_origen_app": "gastos",
            "documento_origen_modelo": f"{TAG}X",
            "documento_origen_id": 1,
        },
    )
    chk("retencion POST manual: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:200]}")
    r = api(
        "POST",
        RETEN,
        admin,
        json={
            "tipo": "RETEFUENTE",
            "porcentaje": "400",
            "base": "1000",
            "monto": "-40",
            "naturaleza": "COMPRA",
            "documento_origen_app": "gastos",
            "documento_origen_modelo": f"{TAG}Y",
            "documento_origen_id": 1,
        },
    )
    chk(
        "retencion con % 400 y monto negativo -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:200]}",
    )
    r = api("GET", BASE + "configuraciones-retenciones/", admin)
    chk("configuracion-retenciones lista: sin 5xx", r.status_code < 500, f"{r.status_code}")
    cfg = {
        "tipo_tercero": "PROVEEDOR",
        "nit_tercero": "97000001",
        "tipo_retencion": "RETEFUENTE",
        "porcentaje_por_defecto": "4",
        "naturaleza": "COMPRA",
    }
    r = api("POST", BASE + "configuraciones-retenciones/", admin, json=cfg)
    chk("configuracion POST: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:200]}")
    r = api(
        "POST",
        BASE + "configuraciones-retenciones/",
        admin,
        json={**cfg, "nit_tercero": "97000002", "porcentaje_por_defecto": "150"},
    )
    chk(
        "configuracion con % 150 -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:200]}",
    )
    r = api(
        "POST",
        BASE + "configuraciones-retenciones/",
        admin,
        json={**cfg, "nit_tercero": "97000003", "porcentaje_por_defecto": "-3"},
    )
    chk(
        "configuracion con % negativo -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:200]}",
    )

    # ---- 7. Plantillas ----
    chk(
        "plantillas lista -> 200",
        api("GET", BASE + "plantillas-contables/", admin).status_code == 200,
    )
    r = api("POST", BASE + "plantillas-contables/", admin, json={})
    chk(
        "plantilla POST vacio -> 4xx", 400 <= r.status_code < 500, f"{r.status_code} {r.text[:150]}"
    )

    # ---- 8. Cierre de periodo ----
    chk(
        "VISOR cerrar periodo -> 403",
        api("POST", f"{PERIODOS}{up}/cerrar/", visor).status_code == 403,
    )
    r = api("POST", f"{PERIODOS}{up}/cerrar/", admin)
    chk("cerrar periodo: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:250]}")
    estado = Periodo.get(uuid=up).estado
    if estado == "CERRADO":
        r = api(
            "POST",
            ASIENTOS,
            admin,
            json={**base, "descripcion": f"{TAG} en cerrado", "movimientos": []},
        )
        chk(
            "crear asiento en periodo CERRADO -> 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
        r = api("POST", f"{PERIODOS}{up}/cerrar/", admin)
        chk(
            "cerrar periodo ya CERRADO: sin 5xx",
            r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
        r = api("GET", f"{PERIODOS}{up}/vista-previa-eliminacion/", admin)
        chk(
            "vista previa de borrar un periodo CERRADO -> 200",
            r.status_code == 200,
            f"{r.status_code} {r.text[:150]}",
        )
    else:
        print(f"   periodo quedo {estado} tras cerrar: se omiten checks del periodo cerrado")

    # ---- 8b. Informe del periodo ----
    r = api("GET", f"{PERIODOS}{up}/informe/", visor)
    chk(
        "informe del periodo: 200 y preliminar",
        r.status_code == 200 and r.json()["definitivo"] is False,
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "VISOR aprobar informe -> 403",
        api("POST", f"{PERIODOS}{up}/aprobar-informe/", visor, json={}).status_code == 403,
    )
    r = api("POST", f"{PERIODOS}{up}/aprobar-informe/", admin, json={"preparado_por": f"{TAG}"})
    chk(
        "aprobar informe de un periodo abierto o sin terminar -> 422",
        r.status_code == 422,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api(
        "POST",
        f"{PERIODOS}{up}/anular-informe/",
        admin,
        json={"motivo": "no hay aprobacion que anular"},
    )
    chk(
        "anular informe sin aprobacion -> 422",
        r.status_code == 422,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("GET", f"{PERIODOS}{up}/render-offcanvas/detalle/", admin)
    chk(
        "detalle del periodo con el informe -> 200",
        r.status_code == 200 and "Informe del periodo" in r.text,
        f"{r.status_code} {r.text[:150]}",
    )

    # ---- 9. Borrados finales ----
    from apps.contabilidad.guarda import periodo_cerrado_autorizado

    with periodo_cerrado_autorizado():
        Asiento.filter(descripcion__startswith=TAG).exclude(estado="BORRADOR").update(
            estado="BORRADOR"
        )
    r = api("DELETE", f"{ASIENTOS}{ua}/", admin)
    chk(
        "DELETE asiento (devuelto a BORRADOR) -> 200",
        r.status_code == 200,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("DELETE", f"{CUENTAS}{ua1}/", admin)
    chk(
        "DELETE cuenta sin movimientos: sin 5xx",
        r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
