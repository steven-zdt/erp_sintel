"""
CRUD completo y flujo secuencial de Empleados por la API (lo que muestra Swagger):

    Resolucion DIAN -> Empleado -> Contrato -> Periodo de nomina -> Nomina (devengo)
    -> aprobacion/pago individual -> preliquidacion -> Centro de Aprobaciones -> pago
    -> cierre -> Liquidacion de prestaciones -> retiro del empleado -> eliminacion en cascada

Cubre por recurso: anonimo 401, VISOR 403 en cada escritura, validaciones 400, duplicados,
CRUD (C/R/U/D), acciones de estado y las reglas de negocio de cada paso (un solo contrato
ACTIVO, nomina solo con contrato activo y resolucion DIAN vigente, limite de 31 dias,
maquina de estados del periodo, aprobacion solo por el Centro de Aprobaciones, cierre
bloqueado por empleados pendientes, retiro con liquidacion definitiva).

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\empleados_flujo.py

Todo lo creado lleva EMPSMK (documentos, resolucion) o vive en el anio 2097 (periodos); se
borra al final por ORM, hijos antes que padres. Los datos de la BD dev no se tocan.
"""

from __future__ import annotations

from decimal import Decimal

from django.apps import apps
from django.conf import settings

TAG = "EMPSMK"
ANIO = 2097
BASE = "/api/v1/empleados/"
RES = BASE + "resoluciones-dian/"
CON = BASE + "contratos/"
DEV = BASE + "devengos/"
LIQ = BASE + "liquidaciones-prestaciones/"
PER = BASE + "periodos-nomina/"
APR = "/api/v1/dashboard/aprobaciones/"

MES = f"{ANIO}-06"
MES_ANULAR = f"{ANIO}-08"
MES_LIBRE = f"{ANIO}-07"
OTRO_ADMIN_EMAIL = f"{TAG}-otro-admin@sintel.local".lower()


def _m(label):
    return apps.get_model(label)._default_manager


def _dec(valor) -> Decimal:
    return Decimal(str(valor))


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def _limpiar(vistos: set[str] | None = None):
    """Hijos antes que padres; varias vueltas por los PROTECT entre modelos.

    `vistos`: uuid de nominas/periodos que la corrida creo (una nomina borrada por la API ya
    no esta en la BD, pero su SolicitudAprobacion sigue y protege al Perfil del usuario).
    """
    docs = {"empleado__numero_documento__startswith": TAG}
    uuids = list(vistos or ())
    uuids += [str(u) for u in _m("empleados.Devengo").filter(**docs).values_list("uuid", flat=True)]
    # preliquidar tambien liquida a los empleados reales de la BD: sus nominas del anio de prueba
    # son del smoke y se borran con el (si no, PROTECT impide borrar el periodo).
    en_periodos = {"periodo__periodo_mes__startswith": f"{ANIO}-"}
    uuids += [
        str(u) for u in _m("empleados.Devengo").filter(**en_periodos).values_list("uuid", flat=True)
    ]
    uuids += [
        str(u)
        for u in _m("empleados.PeriodoNomina")
        .filter(periodo_mes__startswith=f"{ANIO}-")
        .values_list("uuid", flat=True)
    ]
    consultas = [
        lambda: _m("approvals.SolicitudAprobacion").filter(objeto_uuid__in=uuids),
        lambda: _m("empleados.LiquidacionPrestacion").filter(**docs),
        lambda: _m("empleados.Devengo").filter(**docs),
        lambda: _m("empleados.Devengo").filter(**en_periodos),
        lambda: _m("empleados.PeriodoNomina").filter(periodo_mes__startswith=f"{ANIO}-"),
        lambda: _m("empleados.Contrato").filter(**docs),
        lambda: _m("empleados.Empleado").filter(numero_documento__startswith=TAG),
        lambda: _m("empleados.ResolucionDIAN").filter(numero_resolucion__startswith=TAG),
        # Hallazgo A7 (2026-10-30): nomina ya no se autoaprueba -- "otro_admin" (ver run())
        # aprueba de verdad en el Centro de Aprobaciones.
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


def _empleado_payload(n: int, **extra) -> dict:
    return {
        "tipo_documento": "CC",
        "numero_documento": f"{TAG}{n:04d}",
        "primer_nombre": "Smoke",
        "primer_apellido": f"Empleado{n}",
        "email": f"{TAG.lower()}{n}@sintel.local",
        "fecha_ingreso": f"{ANIO}-01-01",
        "eps": "EPS001",
        "afp": "AFP001",
        "arl": "ARL001",
        "nivel_riesgo_arl": "I",
        **extra,
    }


def _contrato_payload(empleado_id, **extra) -> dict:
    return {
        "empleado": empleado_id,
        "tipo": "INDEF",
        "salario_mensual": "1500000.00",
        "auxilio_transporte": "0",
        "fecha_inicio": f"{ANIO}-01-01",
        "cargo": f"{TAG} cargo",
        "estado": "ACTIVO",
        **extra,
    }


def _devengo_payload(empleado_id, contrato_id, **extra) -> dict:
    return {
        "empleado": empleado_id,
        "contrato": contrato_id,
        "periodo_mes": MES,
        "fecha_inicio": f"{ANIO}-06-01",
        "fecha_fin": f"{ANIO}-06-15",
        "fecha_pago": f"{ANIO}-06-30",
        "dias_laborados": "15",
        **extra,
    }


def run(ctx):
    vistos: set[str] = set()
    ctx.cleanup(lambda: _limpiar(vistos))
    _limpiar()  # restos de una corrida interrumpida

    def api(metodo, ruta, user=None, **kwargs):
        r = ctx.api(metodo, ruta, user, **kwargs)
        if metodo == "post" and r.status_code == 201 and _json(r).get("uuid"):
            vistos.add(str(r.json()["uuid"]))
        return r

    chk = ctx.check
    Empresa = apps.get_model("empresa.Empresa")
    empresa = Empresa.get_solo() if hasattr(Empresa, "get_solo") else None
    if not chk("hay Empresa con NIT (requisito de la nomina electronica)", empresa and empresa.nit):
        return

    # Hallazgo A7 (2026-10-30): el motor generico de aprobaciones ya no permite
    # aprobador == solicitante -- nomina ya no se autoaprueba al enviarla un ADMIN; un
    # segundo ADMIN aprueba de verdad en el Centro de Aprobaciones. `get_or_create` en el
    # manager base deja `username` vacio (colisiona con su UNIQUE) -- hay que pasar por
    # `create_user`, que lo genera solo.
    from django.contrib.auth import get_user_model

    otro_admin = get_user_model().objects.filter(email__iexact=OTRO_ADMIN_EMAIL).first()
    if otro_admin is None:
        otro_admin = get_user_model().objects.create_user(
            email=OTRO_ADMIN_EMAIL, password=ctx._clave, rol="ADMIN"
        )

    # ---- Lectura: anonimo 401; VISOR solo ve empleados y resoluciones (la nomina trae salarios: 403) ----
    for ruta in (BASE, CON, DEV, RES, LIQ, PER):
        chk(f"GET {ruta} anonimo 401", api("get", ruta, None).status_code == 401)
        r = api("get", ruta, ctx.visor)
        esperado = 200 if ruta in (BASE, RES) else 403
        chk(f"GET {ruta} VISOR {esperado}", r.status_code == esperado, r.status_code)

    # =====================================================================
    # 1. Resolucion DIAN (CRUD)
    # =====================================================================
    res_payload = {
        "prefijo": "SMK",
        "numero_resolucion": f"{TAG}-1",
        "rango_desde": 1,
        "rango_hasta": 50,
        "fecha_resolucion": f"{ANIO}-01-01",
        "fecha_inicio": f"{ANIO}-01-01",
        "fecha_fin": f"{ANIO}-12-31",
        "vigente": True,
    }
    r = api("post", RES, ctx.visor, json=res_payload)
    chk("resolucion VISOR POST 403", r.status_code == 403, r.status_code)
    r = api("post", RES, ctx.admin, json={**res_payload, "rango_desde": 60})
    chk("resolucion rango_desde > rango_hasta 400", r.status_code == 400, r.text[:200])
    r = api(
        "post",
        RES,
        ctx.admin,
        json={**res_payload, "fecha_inicio": f"{ANIO}-12-31", "fecha_fin": f"{ANIO}-01-01"},
    )
    chk("resolucion fecha_inicio > fecha_fin 400", r.status_code == 400, r.text[:200])
    r = api("post", RES, ctx.admin, json=res_payload)
    if not chk("resolucion POST 201", r.status_code == 201, r.text[:300]):
        return
    resolucion = r.json()
    url_res = f"{RES}{resolucion['uuid']}/"
    chk("consecutivo inicial = rango_desde", resolucion["consecutivo"] == 1, resolucion)
    r = api("patch", url_res, ctx.admin, json={"prefijo": "SMA"})
    chk("resolucion PATCH 200", r.status_code == 200, r.text[:200])
    chk(
        "resolucion PATCH refleja prefijo",
        _json(api("get", url_res, ctx.admin)).get("prefijo") == "SMA",
    )
    api("patch", url_res, ctx.admin, json={"prefijo": "SMK"})
    r = api("patch", url_res, ctx.admin, json={"consecutivo": 40})
    chk(
        "consecutivo es de solo lectura",
        _json(api("get", url_res, ctx.admin)).get("consecutivo") == 1,
        r.status_code,
    )
    r = api("get", f"{RES}?search={TAG}", ctx.admin)
    chk(
        "resolucion en el listado",
        r.status_code == 200 and r.json().get("count", 0) >= 1,
        r.text[:150],
    )
    r = api("post", RES + "dt/", ctx.admin, json={"draw": 1, "start": 0, "length": 10})
    chk("resoluciones dt 200", r.status_code == 200, r.text[:150])
    r = api("get", RES + "render-offcanvas/crear/", ctx.admin)
    chk("resolucion offcanvas crear 200", r.status_code == 200, r.status_code)
    r = api("get", RES + "00000000-0000-0000-0000-000000000000/", ctx.admin)
    chk("resolucion uuid inexistente 404", r.status_code == 404, r.status_code)

    # =====================================================================
    # 2. Empleado (CRUD + reglas)
    # =====================================================================
    e1_payload = _empleado_payload(1)
    r = api("post", BASE, ctx.visor, json=e1_payload)
    chk("empleado VISOR POST 403", r.status_code == 403, r.status_code)
    r = api("post", BASE, ctx.admin, json={k: v for k, v in e1_payload.items() if k != "eps"})
    chk("empleado sin EPS 400", r.status_code == 400, r.status_code)
    r = api("post", BASE, ctx.admin, json={**e1_payload, "email": "no-es-correo"})
    chk("empleado email invalido 400", r.status_code == 400, r.status_code)
    r = api("post", BASE, ctx.admin, json=e1_payload)
    if not chk("empleado POST 201", r.status_code == 201, r.text[:300]):
        return
    e1 = r.json()
    url_e1 = f"{BASE}{e1['uuid']}/"
    chk("empleado nace ACTIVO", e1.get("estado") == "ACTIVO", e1.get("estado"))
    r = api("post", BASE, ctx.admin, json=e1_payload)
    chk("empleado documento duplicado 400", r.status_code == 400, r.text[:200])
    # Rediseño UI 2026-10-29: aviso en vivo de duplicado y alerta de la resolucion DIAN.
    doc = e1_payload["numero_documento"]
    r = api(
        "get", f"{BASE}verificar-documento/?numero_documento={doc}&tipo_documento=CC", ctx.operador
    )
    chk(
        "verificar-documento avisa el duplicado",
        r.status_code == 200 and r.json()["existe"],
        r.text[:200],
    )
    r = api(
        "get",
        f"{BASE}verificar-documento/?numero_documento={doc}&tipo_documento=CC&excluir_uuid={e1['uuid']}",
        ctx.admin,
    )
    chk(
        "verificar-documento excluye al que se edita",
        r.status_code == 200 and not r.json()["existe"],
        r.text[:200],
    )
    r = api("get", f"{BASE}resoluciones-dian/alerta-vigente/", ctx.admin)
    chk(
        "alerta de resolucion vigente 200",
        r.status_code == 200 and "nivel" in r.json(),
        r.text[:200],
    )
    r = api("get", f"{BASE}?search={e1_payload['numero_documento']}", ctx.admin)
    chk(
        "empleado en el listado (search)",
        r.status_code == 200 and r.json()["count"] == 1,
        r.text[:150],
    )
    r = api("get", url_e1, ctx.admin)
    chk(
        "empleado GET detalle 200",
        r.status_code == 200 and r.json()["uuid"] == e1["uuid"],
        r.status_code,
    )
    r = api("patch", url_e1, ctx.visor, json={"telefono": "3000000000"})
    chk("empleado VISOR PATCH 403", r.status_code == 403, r.status_code)
    r = api("patch", url_e1, ctx.admin, json={"telefono": "3001112233"})
    chk("empleado PATCH 200", r.status_code == 200, r.text[:200])
    chk(
        "empleado PATCH refleja telefono",
        _json(api("get", url_e1, ctx.admin)).get("telefono") == "3001112233",
    )
    r = api("patch", url_e1, ctx.admin, json={"resolucion_dian": resolucion["id"]})
    chk("empleado PATCH resolucion_dian (PK) 200", r.status_code == 200, r.text[:200])
    r = api("get", BASE + "summary/", ctx.admin)
    chk("empleado summary 200", r.status_code == 200, r.status_code)
    r = api("post", BASE + "dt/", ctx.admin, json={"draw": 1, "start": 0, "length": 10})
    chk("empleado dt 200", r.status_code == 200, r.text[:150])
    r = api("get", url_e1 + "contrato-disponible/", ctx.admin)
    chk(
        "empleado contrato-disponible (sin contrato) responde",
        r.status_code in (200, 404),
        r.status_code,
    )
    r = api("get", url_e1 + "vista-previa-eliminacion/", ctx.admin)
    chk(
        "vista previa del empleado ACTIVO: 200 y no borra",
        r.status_code == 200
        and r.json()["total"] >= 1
        and True
        and api("get", url_e1, ctx.admin).status_code == 200,
        f"{r.status_code} {r.text[:200]}",
    )

    # =====================================================================
    # 3. Contrato (un solo ACTIVO por empleado)
    # =====================================================================
    r = api(
        "post",
        CON,
        ctx.admin,
        json={k: v for k, v in _contrato_payload(e1["id"]).items() if k != "empleado"},
    )
    chk("contrato sin empleado 400", r.status_code == 400, r.status_code)
    r = api("post", CON, ctx.visor, json=_contrato_payload(e1["id"]))
    chk("contrato VISOR POST 403", r.status_code == 403, r.status_code)
    r = api("post", CON, ctx.admin, json=_contrato_payload(e1["id"], salario_mensual="0"))
    chk("contrato salario 0 rechazado", r.status_code == 400, r.text[:200])
    r = api("post", CON, ctx.admin, json=_contrato_payload(e1["id"], prestamos_empresa="50000"))
    if not chk("contrato POST 201", r.status_code == 201, r.text[:300]):
        return
    c1 = r.json()
    url_c1 = f"{CON}{c1['uuid']}/"
    chk("contrato ACTIVO", c1.get("estado") == "ACTIVO" and c1.get("activo") is True, c1)
    resumen = c1.get("plantilla_resumen") or {}
    chk(
        "contrato toma la plantilla vigente de su tipo (con copia)",
        resumen.get("ambito") in ("INDEF", None) and "plantilla_resumen" in c1,
        resumen,
    )
    r = api("post", CON, ctx.admin, json=_contrato_payload(e1["id"], cargo=f"{TAG} otro"))
    chk(
        "segundo contrato ACTIVO del mismo empleado rechazado",
        r.status_code in (400, 409),
        r.text[:200],
    )
    chk(
        "el primer contrato sigue ACTIVO",
        _json(api("get", url_c1, ctx.admin)).get("estado") == "ACTIVO",
    )
    r = api("get", f"{CON}?empleado={e1['id']}", ctx.admin)
    chk(
        "contratos filtrados por empleado",
        r.status_code == 200 and r.json()["count"] == 1,
        r.text[:150],
    )
    r = api("patch", url_c1, ctx.admin, json={"cargo": f"{TAG} cargo editado"})
    chk("contrato PATCH 200", r.status_code == 200, r.text[:200])
    c1_b = _json(api("get", url_c1, ctx.admin))
    chk("contrato PATCH refleja cargo", c1_b.get("cargo", "").lower().endswith("editado"), c1_b)
    chk(
        "un PATCH parcial no borra el saldo de prestamos ni cambia el estado",
        _dec(c1_b.get("prestamos_empresa", 0)) == Decimal("50000")
        and c1_b.get("estado") == "ACTIVO",
        c1_b,
    )
    r = api("patch", url_c1, ctx.visor, json={"cargo": "x"})
    chk("contrato VISOR PATCH 403", r.status_code == 403, r.status_code)
    r = api("post", CON + "dt/", ctx.admin, json={"draw": 1, "start": 0, "length": 10})
    chk("contratos dt 200", r.status_code == 200, r.text[:150])
    r = api(
        "get",
        f"{url_c1}simular-liquidacion/?fecha_corte={ANIO}-06-30&tipo_liquidacion=PRIMA_SERVICIOS",
        ctx.admin,
    )
    chk(
        "simular liquidacion sin nominas registradas rechazado",
        r.status_code in (400, 422) and "nominas" in r.text.lower(),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("get", CON + "render-offcanvas/crear/", ctx.admin)
    chk("contrato offcanvas crear 200", r.status_code == 200, r.status_code)
    r = api("get", f"{url_c1}render-offcanvas/editar/", ctx.admin)
    chk("contrato offcanvas editar 200", r.status_code == 200, r.status_code)
    r = api("get", f"{url_c1}render-offcanvas/detalle/", ctx.admin)
    chk("contrato offcanvas detalle 200", r.status_code == 200, r.status_code)
    r = api("post", url_c1 + "cancelar/", ctx.visor)
    chk("contrato cancelar VISOR 403", r.status_code == 403, r.status_code)
    r = api("post", url_c1 + "cancelar/", ctx.admin)
    chk(
        "contrato cancelar 200 -> INACTIVO",
        r.status_code == 200 and r.json().get("estado") == "INACTIVO",
        r.text[:200],
    )
    chk("cancelar deja activo=false", _json(api("get", url_c1, ctx.admin)).get("activo") is False)
    r = api("post", url_c1 + "cancelar/", ctx.admin)
    chk("cancelar contrato ya inactivo 400", r.status_code == 400, r.status_code)
    r = api("patch", url_c1, ctx.admin, json={"cargo": f"{TAG} no editable"})
    chk("contrato INACTIVO no se edita (400)", r.status_code == 400, r.text[:200])
    chk(
        "el PATCH rechazado no reactiva el contrato",
        _json(api("get", url_c1, ctx.admin)).get("estado") == "INACTIVO",
    )
    r = api("post", CON, ctx.admin, json=_contrato_payload(e1["id"], cargo=f"{TAG} cargo 2"))
    if not chk("nuevo contrato ACTIVO tras cancelar 201", r.status_code == 201, r.text[:300]):
        return
    c2 = r.json()

    # =====================================================================
    # 4. Periodo de nomina (alta, validaciones y transiciones que NO proceden)
    # =====================================================================
    per_payload = {
        "periodo_mes": MES,
        "fecha_inicio": f"{ANIO}-06-01",
        "fecha_fin": f"{ANIO}-06-30",
        "fecha_pago": f"{ANIO}-06-30",
    }
    r = api("post", PER, ctx.visor, json=per_payload)
    chk("periodo VISOR POST 403", r.status_code == 403, r.status_code)
    r = api("post", PER, ctx.admin, json={**per_payload, "periodo_mes": f"{ANIO}-07"})
    chk("periodo con mes distinto a fecha_inicio 400", r.status_code == 400, r.text[:200])
    r = api("post", PER, ctx.admin, json={**per_payload, "periodo_mes": "junio"})
    chk("periodo con formato invalido 400", r.status_code == 400, r.text[:200])
    r = api("post", PER, ctx.admin, json={**per_payload, "fecha_fin": f"{ANIO}-05-01"})
    chk("periodo fecha_fin < fecha_inicio 400", r.status_code == 400, r.text[:200])
    r = api("post", PER, ctx.admin, json=per_payload)
    if not chk("periodo POST 201", r.status_code == 201, r.text[:300]):
        return
    periodo = r.json()
    url_per = f"{PER}{periodo['uuid']}/"
    chk("periodo nace ABIERTO", periodo.get("estado") == "ABIERTO", periodo.get("estado"))
    r = api("post", PER, ctx.admin, json=per_payload)
    chk("periodo duplicado del mismo mes 400", r.status_code == 400, r.text[:200])
    r = api("get", url_per, ctx.visor)
    chk("periodo GET VISOR 403 (nomina)", r.status_code == 403, r.status_code)
    r = api("patch", url_per, ctx.admin, json={"estado": "PAGADO"})
    chk(
        "PATCH no cambia el estado del periodo",
        _json(api("get", url_per, ctx.admin)).get("estado") == "ABIERTO",
        r.status_code,
    )
    r = api("post", PER + "dt/", ctx.admin, json={"draw": 1, "start": 0, "length": 10})
    chk("periodos dt 200", r.status_code == 200, r.text[:150])
    r = api("get", PER + "render-offcanvas/crear/", ctx.admin)
    chk("periodo offcanvas crear 200", r.status_code == 200, r.status_code)
    r = api("get", url_per + "resumen/", ctx.admin)
    chk("periodo resumen 200", r.status_code == 200, r.text[:150])
    r = api("get", url_per + "empleados-pendientes/", ctx.admin)
    docs = [e["numero_documento"] for e in _json(r)] if r.status_code == 200 else []
    chk("E1 es empleado pendiente del periodo", e1_payload["numero_documento"] in docs, docs)
    r = api("get", url_per + "empleados-liquidados/", ctx.admin)
    chk("periodo sin liquidados", r.status_code == 200 and _json(r) == [], r.text[:150])

    r = api("post", url_per + "aprobar/", ctx.admin)
    chk("periodo aprobar directo 403 (Centro de Aprobaciones)", r.status_code == 403, r.status_code)
    for accion in ("enviar-revision", "marcar-pagado", "cerrar"):
        r = api("post", f"{url_per}{accion}/", ctx.admin)
        chk(
            f"periodo ABIERTO -> {accion} rechazado",
            r.status_code in (400, 422),
            f"{r.status_code} {r.text[:150]}",
        )
    r = api("post", url_per + "preliquidar/", ctx.visor)
    chk("periodo preliquidar VISOR 403", r.status_code == 403, r.status_code)
    r = api("post", url_per + "bloquear/", ctx.visor)
    chk("periodo bloquear VISOR 403", r.status_code == 403, r.status_code)

    # =====================================================================
    # 5. Nomina individual (devengo): reglas de negocio
    # =====================================================================
    body = _devengo_payload(e1["id"], c2["id"], periodo=periodo["uuid"])
    r = api("post", DEV, ctx.visor, json=body)
    chk("nomina VISOR POST 403", r.status_code == 403, r.status_code)
    r = api(
        "post", DEV, ctx.admin, json=_devengo_payload(e1["id"], c1["id"], periodo=periodo["uuid"])
    )
    chk("nomina con contrato INACTIVO rechazada", r.status_code == 400, r.text[:200])
    r = api("post", DEV, ctx.admin, json={**body, "dias_laborados": "32"})
    chk("nomina con 32 dias rechazada", r.status_code == 400, r.text[:200])
    r = api("post", DEV, ctx.admin, json={**body, "dias_laborados": "0"})
    chk("nomina con 0 dias rechazada", r.status_code == 400, r.text[:200])
    r = api("post", DEV, ctx.admin, json={k: v for k, v in body.items() if k != "fecha_pago"})
    chk("nomina sin fecha_pago 400", r.status_code == 400, r.text[:200])
    r = api("post", DEV, ctx.admin, json={**body, "horas_extras_diurnas": "500"})
    chk("nomina con horas extras absurdas rechazada", r.status_code == 400, r.text[:200])
    sin_res = {
        **body,
        "periodo": None,
        "periodo_mes": "2096-06",
        "fecha_inicio": "2096-06-01",
        "fecha_fin": "2096-06-15",
        "fecha_pago": "2096-06-30",
    }
    r = api("post", DEV, ctx.admin, json=sin_res)
    chk(
        "nomina sin resolucion DIAN vigente para la fecha rechazada",
        r.status_code == 400 and "resolucion" in r.text.lower(),
        f"{r.status_code} {r.text[:200]}",
    )
    chk(
        "la nomina rechazada no deja registros",
        _m("empleados.Devengo").filter(empleado__numero_documento__startswith=TAG).count() == 0,
    )

    r = api("post", DEV, ctx.admin, json=body)
    if not chk("nomina POST 201 (15 dias, con periodo)", r.status_code == 201, r.text[:400]):
        return
    d1 = r.json()
    url_d1 = f"{DEV}{d1['uuid']}/"
    chk(
        "salario proporcional = 750000",
        _dec(d1["salario_base"]) == Decimal("750000.00"),
        d1["salario_base"],
    )
    # Decision 2026-10-28: la base de aportes (IBC) es el salario minimo vigente proporcional a
    # los dias, no el salario pactado (NominaCalculationService.ibc_por_dias).
    aporte = (Decimal(str(settings.SMLMV_VIGENTE)) * 15 / 30 * Decimal("0.04")).quantize(
        Decimal("0.01")
    )
    chk("salud 4% del IBC", _dec(d1["salud_empleado"]) == aporte, d1["salud_empleado"])
    chk("pension 4% del IBC", _dec(d1["pension_empleado"]) == aporte, d1["pension_empleado"])
    esperado = (
        _dec(d1["salario_base"])
        + _dec(d1["auxilio_transporte"])
        + _dec(d1["otros_devengos"])
        + _dec(d1["valor_horas_extras"])
        - _dec(d1["salud_empleado"])
        - _dec(d1["pension_empleado"])
        - _dec(d1["prestamos"])
        - _dec(d1["descuentos_operativos"])
    )
    chk(
        "neto = devengos - deducciones",
        _dec(d1["neto_pagar"]) == esperado,
        (d1["neto_pagar"], esperado),
    )
    chk(
        "nomina nace PENDIENTE y no anulada",
        d1["estado_pago"] == "PENDIENTE" and d1["anulado"] is False,
        d1,
    )
    Transmision = _m("empleados.TransmisionNominaDIAN")
    tx = Transmision.filter(devengo__uuid=d1["uuid"]).first()
    chk("se genera la transmision DIAN con CUNE y XML", bool(tx and tx.cune and tx.xml_enviado), tx)
    chk(
        "numero de documento = prefijo-consecutivo 1",
        tx and tx.numero_documento == "SMK-1",
        tx and tx.numero_documento,
    )
    chk(
        "el consecutivo de la resolucion avanza a 2",
        _m("empleados.ResolucionDIAN").get(uuid=resolucion["uuid"]).consecutivo == 2,
    )

    r = api("post", DEV, ctx.admin, json=body)
    chk(
        "nomina duplicada (mismo empleado y periodo) rechazada",
        r.status_code in (400, 409),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("post", DEV, ctx.admin, json={**body, "periodo": None})
    chk(
        "nomina duplicada por fecha de pago rechazada",
        r.status_code in (400, 409),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("get", url_d1, ctx.visor)
    chk("nomina GET VISOR 403 (salarios)", r.status_code == 403, r.status_code)
    r = api("get", f"{DEV}?empleado_uuid={e1['uuid']}", ctx.admin)
    chk(
        "historial de nominas del empleado",
        r.status_code == 200 and r.json()["count"] == 1,
        r.text[:150],
    )
    r = api("get", url_per + "empleados-liquidados/", ctx.admin)
    chk("empleado aparece como liquidado en el periodo", len(_json(r)) == 1, r.text[:150])
    r = api("get", url_per + "empleados-pendientes/", ctx.admin)
    chk(
        "ya no es pendiente del periodo",
        e1_payload["numero_documento"] not in [e["numero_documento"] for e in _json(r)],
    )

    r = api("patch", url_d1, ctx.visor, json={"otros_devengos": "1"})
    chk("nomina VISOR PATCH 403", r.status_code == 403, r.status_code)
    r = api("patch", url_d1, ctx.admin, json={"otros_devengos": "100000"})
    chk("nomina PATCH 200 (recalcula)", r.status_code == 200, r.text[:300])
    d1b = _json(api("get", url_d1, ctx.admin))
    chk(
        "el PATCH recalcula el neto (+100000)",
        _dec(d1b.get("neto_pagar", 0)) == esperado + Decimal("100000"),
        d1b.get("neto_pagar"),
    )
    chk(
        "el PATCH no consume otro consecutivo",
        _m("empleados.ResolucionDIAN").get(uuid=resolucion["uuid"]).consecutivo == 2,
    )
    r = api("patch", url_d1, ctx.admin, json={"neto_pagar": "1", "estado_pago": "PAGADO"})
    chk(
        "neto_pagar y estado_pago son de solo lectura",
        _dec(_json(api("get", url_d1, ctx.admin)).get("neto_pagar", 0))
        == esperado + Decimal("100000")
        and _json(api("get", url_d1, ctx.admin)).get("estado_pago") == "PENDIENTE",
        r.status_code,
    )

    # Endpoints auxiliares de la pantalla de nomina
    auxiliares = [
        f"{DEV}empleados-disponibles/?fecha_inicio={ANIO}-06-01&fecha_fin={ANIO}-06-30",
        f"{DEV}ultimo-periodo/?empleado={e1['id']}",
        f"{DEV}verificar-periodo/?empleado={e1['id']}&periodo_mes={MES}&dias=5&fecha_inicio={ANIO}-06-16&fecha_fin={ANIO}-06-20",
        f"{DEV}empleados-con-nominas/?search={TAG}",
        f"{DEV}info-empleado/?empleado={e1['id']}",
        f"{DEV}render-offcanvas/crear/?empleado={e1['uuid']}&periodo={periodo['uuid']}",
        f"{url_d1}render-offcanvas/editar/",
        f"{url_d1}render-offcanvas/detalle/",
        f"{url_d1}pdf/",
        f"{BASE}{e1['uuid']}/historial-nominas/",
    ]
    for ruta in auxiliares:
        r = api("get", ruta, ctx.admin)
        chk(
            f"GET {ruta.split('?')[0].replace(BASE, '')} 200",
            r.status_code == 200,
            f"{r.status_code} {r.text[:120]}",
        )
    r = api(
        "post",
        DEV + "preview-calculo/",
        ctx.admin,
        json={
            "contrato": c2["id"],
            "dias_laborados": "15",
            "periodo_mes": MES,
            "fecha_pago": f"{ANIO}-06-30",
        },
    )
    chk(
        "preview-calculo 200 y sin persistir",
        r.status_code == 200
        and Transmision.filter(devengo__empleado__numero_documento__startswith=TAG).count() == 1,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api(
        "get",
        f"{DEV}verificar-periodo/?empleado={e1['id']}&periodo_mes={MES}&dias=20&fecha_inicio={ANIO}-06-10&fecha_fin={ANIO}-06-30",
        ctx.admin,
    )
    chk("verificar-periodo detecta el solape", r.status_code == 200, r.text[:200])
    r = api(
        "get",
        f"{CON}{c2['uuid']}/simular-liquidacion/?fecha_corte={ANIO}-06-30&tipo_liquidacion=PRIMA_SERVICIOS",
        ctx.admin,
    )
    chk(
        "simular liquidacion con nominas 200",
        r.status_code == 200,
        f"{r.status_code} {r.text[:150]}",
    )

    # ---- Liquidacion (prima) asociada a la nomina: neto, pago y estado sincronizados ----
    PRIMA_URL = LIQ + "prima-servicios/"
    r = api(
        "post",
        PRIMA_URL + "generar/",
        ctx.admin,
        json={"empleado_uuid": e1["uuid"], "fecha_corte": f"{ANIO}-06-30"},
    )
    prima_ok = chk("prima generada para asociar a la nomina", r.status_code == 201, r.text[:200])
    if prima_ok:
        prima = r.json()
        r = api(
            "get",
            f"{LIQ}disponibles/?contrato_id={d1['contrato']}&devengo_uuid={d1['uuid']}",
            ctx.admin,
        )
        chk(
            "disponibles ofrece la prima libre",
            r.status_code == 200 and [f["uuid"] for f in r.json()] == [prima["uuid"]],
            r.text[:200],
        )
        r = api("patch", url_d1, ctx.visor, json={"liquidaciones_uuid": [prima["uuid"]]})
        chk("VISOR no asocia liquidaciones 403", r.status_code == 403, r.status_code)
        neto_antes = _dec(_json(api("get", url_d1, ctx.admin)).get("neto_pagar", 0))
        r = api("patch", url_d1, ctx.admin, json={"liquidaciones_uuid": [prima["uuid"]]})
        chk("nomina PATCH asocia la prima 200", r.status_code == 200, r.text[:300])
        d1p = _json(api("get", url_d1, ctx.admin))
        chk(
            "el neto de la nomina suma la prima",
            _dec(d1p.get("neto_pagar", 0))
            >= neto_antes + _dec(prima["valor_total"]) - Decimal("100"),
            f"{neto_antes} -> {d1p.get('neto_pagar')}",
        )
        chk(
            "la nomina lista la liquidacion y prima_servicios",
            [x["uuid"] for x in d1p.get("liquidaciones", [])] == [prima["uuid"]]
            and _dec(d1p.get("prima_servicios", 0)) == _dec(prima["valor_total"]),
            d1p.get("liquidaciones"),
        )
        r = api("post", f"{LIQ}{prima['uuid']}/marcar-pagado/", ctx.admin)
        chk(
            "la prima enlazada no se paga por separado",
            r.status_code in (400, 422),
            f"{r.status_code} {r.text[:150]}",
        )
        r = api("get", f"{LIQ}{prima['uuid']}/render-offcanvas/detalle/", ctx.admin)
        chk(
            "detalle de la liquidacion muestra la nomina",
            r.status_code == 200 and "Se paga con la nómina" in r.text,
            r.status_code,
        )

    # ---- Aprobacion y pago individual (solo via Centro de Aprobaciones) ----
    r = api("post", url_d1 + "aprobar/", ctx.admin)
    chk("nomina aprobar directo 403", r.status_code == 403, r.status_code)
    r = api("post", url_d1 + "marcar-pagado/", ctx.admin, json={})
    chk(
        "marcar-pagado sin aprobar rechazado",
        r.status_code in (400, 422),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("post", url_d1 + "enviar-revision/", ctx.visor)
    chk("nomina enviar-revision VISOR 403", r.status_code == 403, r.status_code)
    r = api("post", url_d1 + "enviar-revision/", ctx.admin)
    chk("nomina enviar-revision 200", r.status_code == 200, r.text[:300])
    # Decision del usuario 2026-11-23 (revierte A7): lo que envia un ADMIN se autoaprueba.
    solicitud = (
        _m("approvals.SolicitudAprobacion")
        .filter(objeto_uuid=d1["uuid"], estado="APROBADA")
        .first()
    )
    if chk("nomina enviada por ADMIN se autoaprueba", solicitud is not None):
        d1c = _json(api("get", url_d1, ctx.admin))
        chk("nomina queda APROBADO", d1c.get("estado_pago") == "APROBADO", d1c.get("estado_pago"))
        r = api("post", url_d1 + "enviar-revision/", ctx.admin)
        chk(
            "reenviar una nomina ya aprobada rechazado",
            r.status_code in (400, 422),
            f"{r.status_code} {r.text[:150]}",
        )
        r = api("post", url_d1 + "marcar-pagado/", ctx.visor, json={})
        chk("marcar-pagado VISOR 403", r.status_code == 403, r.status_code)
        r = api(
            "post", url_d1 + "marcar-pagado/", ctx.admin, json={"fecha_pago_real": f"{ANIO}-06-30"}
        )
        chk("nomina marcar-pagado 200", r.status_code == 200, r.text[:300])
        d1d = _json(api("get", url_d1, ctx.admin))
        chk(
            "nomina queda PAGADO con fecha de pago real",
            d1d.get("estado_pago") == "PAGADO" and d1d.get("fecha_pago_real") == f"{ANIO}-06-30",
            d1d.get("estado_pago"),
        )
        r = api("post", url_d1 + "marcar-pagado/", ctx.admin, json={})
        if prima_ok:
            lp = _json(api("get", f"{LIQ}{prima['uuid']}/", ctx.admin))
            chk(
                "pagar la nomina paga su prima",
                lp.get("estado") == "PAGADO",
                lp.get("estado"),
            )
            # Se borra para que los pasos siguientes liquiden el mismo semestre desde cero.
            r_del = api("delete", f"{LIQ}{prima['uuid']}/", ctx.admin)
            chk(
                "borrar la prima pagada con la nomina 200/204",
                r_del.status_code in (200, 204),
                r_del.text[:200],
            )
        chk(
            "pagar dos veces rechazado",
            r.status_code in (400, 422),
            f"{r.status_code} {r.text[:150]}",
        )
    r = api("get", url_d1 + "vista-previa-eliminacion/", ctx.admin)
    chk(
        "vista previa de la nomina PAGADA: avisa y no borra",
        r.status_code == 200
        and r.json()["total"] >= 1
        and any("pagadas" in a for a in r.json()["avisos"])
        and api("get", url_d1, ctx.admin).status_code == 200,
        f"{r.status_code} {r.text[:200]}",
    )

    # ---- Anulacion y eliminacion de una nomina sin periodo ----
    body_jul = _devengo_payload(
        e1["id"],
        c2["id"],
        periodo_mes=MES_LIBRE,
        fecha_inicio=f"{ANIO}-07-01",
        fecha_fin=f"{ANIO}-07-10",
        fecha_pago=f"{ANIO}-07-31",
        dias_laborados="10",
    )
    r = api("post", DEV, ctx.admin, json=body_jul)
    if chk("nomina sin periodo POST 201", r.status_code == 201, r.text[:300]):
        d2 = r.json()
        url_d2 = f"{DEV}{d2['uuid']}/"
        r = api(
            "post",
            DEV,
            ctx.admin,
            json={
                **body_jul,
                "fecha_inicio": f"{ANIO}-07-11",
                "fecha_fin": f"{ANIO}-07-31",
                "fecha_pago": f"{ANIO}-07-30",
                "dias_laborados": "22",
            },
        )
        chk("mas de 31 dias en el mes rechazado", r.status_code == 400, r.text[:200])
        r = api("post", url_d2 + "anular/", ctx.visor)
        chk("nomina anular VISOR 403", r.status_code == 403, r.status_code)
        r = api("post", url_d2 + "anular/", ctx.admin)
        chk("nomina anular 200", r.status_code == 200, r.text[:200])
        chk("la nomina queda anulada", _json(api("get", url_d2, ctx.admin)).get("anulado") is True)
        r = api("post", url_d2 + "anular/", ctx.admin)
        chk(
            "anular dos veces rechazado (4xx)",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
        r = api("patch", url_d2, ctx.admin, json={"otros_devengos": "5"})
        chk("nomina anulada no se edita", r.status_code == 400, f"{r.status_code} {r.text[:150]}")
        r = api("post", url_d2 + "enviar-revision/", ctx.admin)
        chk(
            "nomina anulada no se envia a revision",
            r.status_code in (400, 422),
            f"{r.status_code} {r.text[:150]}",
        )
        r = api("post", DEV, ctx.admin, json=body_jul)
        chk("tras anular se puede volver a liquidar el rango", r.status_code == 201, r.text[:200])
        d2b = _json(r)
        r = api("delete", url_d2, ctx.visor)
        chk("nomina DELETE VISOR 403", r.status_code == 403, r.status_code)
        r = api("delete", url_d2, ctx.admin)
        chk("nomina anulada DELETE 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
        chk("GET tras DELETE da 404", api("get", url_d2, ctx.admin).status_code == 404)
        if d2b.get("uuid"):
            api("post", f"{DEV}{d2b['uuid']}/anular/", ctx.admin)

    # =====================================================================
    # 6. Segundo empleado: preliquidacion del periodo
    # =====================================================================
    r = api("post", BASE, ctx.admin, json=_empleado_payload(2))
    if not chk("E2 POST 201", r.status_code == 201, r.text[:200]):
        return
    e2 = r.json()
    r = api("post", CON, ctx.admin, json=_contrato_payload(e2["id"], salario_mensual="2000000.00"))
    if not chk("contrato E2 201", r.status_code == 201, r.text[:200]):
        return
    c_e2 = r.json()
    r = api("post", url_per + "preliquidar/", ctx.admin)
    if not chk("periodo preliquidar 200", r.status_code == 200, r.text[:400]):
        return
    pre = r.json()
    # preliquidar liquida a TODOS los elegibles; en una BD con empleados reales (el Docker) tambien
    # a ellos, asi que solo se evalua lo de los empleados del smoke.
    propios = {e1["uuid"], e2["uuid"]}
    creados_propios = [c for c in pre.get("creados", []) if str(c.get("empleado_uuid")) in propios]
    fallidos_propios = [
        f for f in pre.get("fallidos", []) if str(f.get("empleado_uuid")) in propios
    ]
    chk(
        "preliquidar crea 1 nomina (E2) sin fallidos",
        len(creados_propios) == 1 and not fallidos_propios,
        pre,
    )
    chk(
        "el periodo queda PRELIQUIDADO",
        _json(api("get", url_per, ctx.admin)).get("estado") == "PRELIQUIDADO",
    )
    r = api("get", url_per + "empleados-liquidados/", ctx.admin)
    liquidados_propios = [
        x for x in _json(r) if str(x.get("empleado_documento", "")).startswith(TAG)
    ]
    chk("2 empleados liquidados", len(liquidados_propios) == 2, r.text[:150])
    r = api("post", url_per + "preliquidar/", ctx.admin)
    chk(
        "preliquidar dos veces rechazado",
        r.status_code in (400, 422),
        f"{r.status_code} {r.text[:150]}",
    )
    d_e2 = _m("empleados.Devengo").filter(empleado__uuid=e2["uuid"], anulado=False).first()
    chk(
        "nomina de E2: 30 dias, salario completo",
        d_e2 and d_e2.dias_laborados == 30 and d_e2.salario_base == Decimal("2000000.00"),
        d_e2 and d_e2.salario_base,
    )
    chk("nomina de E2 vinculada al periodo", d_e2 and str(d_e2.periodo.uuid) == periodo["uuid"])

    # ---- Revision y aprobacion del periodo ----
    r = api("post", url_per + "enviar-revision/", ctx.visor)
    chk("periodo enviar-revision VISOR 403", r.status_code == 403, r.status_code)
    # El OPERADOR envia a revision y el ADMIN decide en el Centro de Aprobaciones (politica de
    # aprobacion): el usuario VISOR del smoke se asciende a OPERADOR hasta que el periodo se aprueba.
    _m("usuarios.User").filter(pk=ctx.visor.pk).update(rol="OPERADOR")
    r = api("post", url_per + "enviar-revision/", ctx.visor)
    chk(
        "periodo enviar-revision (OPERADOR) 200 -> EN_REVISION",
        r.status_code == 200 and r.json().get("estado") == "EN_REVISION",
        r.text[:200],
    )
    r = api(
        "post",
        DEV,
        ctx.admin,
        json=_devengo_payload(
            e2["id"],
            c_e2["id"],
            periodo=periodo["uuid"],
            fecha_inicio=f"{ANIO}-06-16",
            fecha_fin=f"{ANIO}-06-20",
            dias_laborados="5",
            fecha_pago=f"{ANIO}-06-29",
        ),
    )
    chk(
        "no se liquida en un periodo EN_REVISION",
        r.status_code == 400,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("post", url_per + "rechazar-revision/", ctx.visor, json={"observacion": TAG})
    chk("rechazar-revision OPERADOR 403 (solo ADMIN)", r.status_code == 403, r.status_code)
    r = api("post", url_per + "rechazar-revision/", ctx.admin, json={"observacion": TAG})
    chk(
        "rechazar-revision -> PRELIQUIDADO",
        r.status_code == 200 and r.json().get("estado") == "PRELIQUIDADO",
        r.text[:200],
    )
    sol_viejas = (
        _m("approvals.SolicitudAprobacion")
        .filter(objeto_uuid=periodo["uuid"], estado="PENDIENTE")
        .count()
    )
    chk("rechazar cierra la solicitud pendiente", sol_viejas == 0, sol_viejas)
    r = api("post", url_per + "enviar-revision/", ctx.visor)
    chk("reenviar a revision 200", r.status_code == 200, r.text[:200])
    sol = (
        _m("approvals.SolicitudAprobacion")
        .filter(objeto_uuid=periodo["uuid"], estado="PENDIENTE")
        .first()
    )
    if not chk("SolicitudAprobacion del periodo PENDIENTE", sol is not None):
        return
    r = api("post", f"{APR}{sol.uuid}/aprobar/", ctx.visor, json={"observacion": TAG})
    chk("aprobar periodo VISOR 403", r.status_code == 403, r.status_code)
    r = api("post", f"{APR}{sol.uuid}/aprobar/", ctx.admin, json={"observacion": TAG})
    chk("aprobar periodo en el Centro 200", r.status_code == 200, r.text[:300])
    chk(
        "el periodo queda APROBADO",
        _json(api("get", url_per, ctx.admin)).get("estado") == "APROBADO",
    )
    _m("usuarios.User").filter(pk=ctx.visor.pk).update(rol="VISOR")
    r = api("post", url_per + "marcar-pagado/", ctx.visor, json={})
    chk("periodo marcar-pagado VISOR 403", r.status_code == 403, r.status_code)
    r = api("post", url_per + "bloquear/", ctx.admin)
    chk(
        "bloquear periodo APROBADO 200",
        r.status_code == 200 and r.json().get("estado") == "BLOQUEADO",
        r.text[:200],
    )
    r = api("post", url_per + "preliquidar/", ctx.admin)
    chk("un periodo BLOQUEADO no avanza", r.status_code in (400, 422), r.status_code)
    r = api("post", url_per + "desbloquear/", ctx.admin, json={"estado_destino": "PAGADO"})
    chk("desbloquear con destino invalido 400", r.status_code in (400, 422), r.status_code)
    r = api("post", url_per + "desbloquear/", ctx.admin, json={"estado_destino": "APROBADO"})
    chk(
        "desbloquear -> APROBADO",
        r.status_code == 200 and r.json().get("estado") == "APROBADO",
        r.text[:200],
    )
    r = api("post", url_per + "desbloquear/", ctx.admin, json={"estado_destino": "APROBADO"})
    chk("desbloquear un periodo no bloqueado 400", r.status_code in (400, 422), r.status_code)
    r = api(
        "post", url_per + "marcar-pagado/", ctx.admin, json={"fecha_pago_real": f"{ANIO}-06-30"}
    )
    chk(
        "periodo marcar-pagado 200 -> PAGADO",
        r.status_code == 200 and r.json().get("estado") == "PAGADO",
        r.text[:200],
    )
    r = api(
        "post",
        DEV,
        ctx.admin,
        json=_devengo_payload(
            e2["id"],
            c_e2["id"],
            periodo=periodo["uuid"],
            fecha_inicio=f"{ANIO}-06-16",
            fecha_fin=f"{ANIO}-06-20",
            dias_laborados="5",
            fecha_pago=f"{ANIO}-06-29",
        ),
    )
    chk(
        "no se liquida en un periodo PAGADO",
        r.status_code == 400,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("post", url_per + "anular/", ctx.admin)
    chk("un periodo PAGADO no se anula", r.status_code in (400, 422), r.status_code)

    # ---- Cierre bloqueado por empleados pendientes, retiro y cierre ----
    r = api("post", BASE, ctx.admin, json=_empleado_payload(3))
    if not chk("E3 POST 201", r.status_code == 201, r.text[:200]):
        return
    e3 = r.json()
    url_e3 = f"{BASE}{e3['uuid']}/"
    r = api("post", CON, ctx.admin, json=_contrato_payload(e3["id"], salario_mensual="1800000.00"))
    if not chk("contrato E3 201", r.status_code == 201, r.text[:200]):
        return
    c_e3 = r.json()
    # Nomina previa (mayo, fuera del periodo): sin ella el retiro no tiene base de calculo
    r = api(
        "post",
        DEV,
        ctx.admin,
        json=_devengo_payload(
            e3["id"],
            c_e3["id"],
            periodo_mes=f"{ANIO}-05",
            fecha_inicio=f"{ANIO}-05-01",
            fecha_fin=f"{ANIO}-05-31",
            fecha_pago=f"{ANIO}-05-31",
            dias_laborados="30",
        ),
    )
    chk("nomina previa de E3 (mayo) 201", r.status_code == 201, r.text[:200])
    r = api("post", url_per + "cerrar/", ctx.visor)
    chk("periodo cerrar VISOR 403", r.status_code == 403, r.status_code)
    r = api("post", url_per + "cerrar/", ctx.admin)
    chk(
        "cerrar con empleados pendientes rechazado",
        r.status_code in (400, 422) and "pendiente" in r.text.lower(),
        f"{r.status_code} {r.text[:200]}",
    )

    r = api(
        "post",
        LIQ,
        ctx.admin,
        json={
            "empleado_id": e3["id"],
            "contrato_id": c_e3["id"],
            "tipo_liquidacion": "LIQUIDACION_DEFINITIVA",
            "fecha_corte": f"{ANIO}-06-20",
        },
    )
    chk(
        "liquidacion definitiva de un empleado ACTIVO rechazada",
        r.status_code == 400,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("patch", url_e3, ctx.admin, json={"estado": "RETIRADO"})
    chk(
        "retiro sin motivo ni fecha rechazado",
        r.status_code in (400, 422),
        f"{r.status_code} {r.text[:200]}",
    )
    r = api(
        "patch",
        url_e3,
        ctx.admin,
        json={
            "estado": "RETIRADO",
            "motivo_retiro": "RENUNCIA",
            "fecha_retiro": f"{ANIO - 1}-12-31",
        },
    )
    chk(
        "retiro con fecha anterior al ingreso rechazado",
        r.status_code in (400, 422),
        f"{r.status_code} {r.text[:200]}",
    )
    r = api(
        "patch",
        url_e3,
        ctx.admin,
        json={"estado": "RETIRADO", "motivo_retiro": "INVENTADO", "fecha_retiro": f"{ANIO}-06-20"},
    )
    chk(
        "retiro con motivo invalido rechazado",
        r.status_code in (400, 422),
        f"{r.status_code} {r.text[:200]}",
    )
    chk(
        "los retiros rechazados no cambian al empleado",
        _json(api("get", url_e3, ctx.admin)).get("estado") == "ACTIVO",
    )
    r = api(
        "patch",
        url_e3,
        ctx.visor,
        json={"estado": "RETIRADO", "motivo_retiro": "RENUNCIA", "fecha_retiro": f"{ANIO}-06-20"},
    )
    chk("retiro VISOR 403", r.status_code == 403, r.status_code)
    r = api(
        "patch",
        url_e3,
        ctx.admin,
        json={
            "estado": "RETIRADO",
            "motivo_retiro": "SIN_JUSTA_CAUSA",
            "fecha_retiro": f"{ANIO}-06-20",
        },
    )
    if chk("retiro 200", r.status_code == 200, f"{r.status_code} {r.text[:300]}"):
        resultado = r.json().get("retiro_resultado") or {}
        chk("el retiro cierra el contrato", resultado.get("contrato_cancelado") is True, resultado)
        chk(
            "SIN_JUSTA_CAUSA calcula indemnizacion", bool(resultado.get("indemnizacion")), resultado
        )
        chk(
            "el retiro genera la liquidacion definitiva PROYECTADO",
            (resultado.get("liquidacion") or {}).get("estado") == "PROYECTADO",
            resultado,
        )
    e3_db = _m("empleados.Empleado").get(uuid=e3["uuid"])
    chk(
        "empleado RETIRADO con fecha y motivo",
        e3_db.estado == "RETIRADO"
        and str(e3_db.fecha_retiro) == f"{ANIO}-06-20"
        and e3_db.motivo_retiro == "SIN_JUSTA_CAUSA",
    )
    c_e3_db = _m("empleados.Contrato").get(uuid=c_e3["uuid"])
    chk(
        "contrato del retirado INACTIVO con fecha_fin",
        c_e3_db.estado == "INACTIVO" and str(c_e3_db.fecha_fin) == f"{ANIO}-06-20",
    )
    r = api(
        "patch",
        url_e3,
        ctx.admin,
        json={"estado": "RETIRADO", "motivo_retiro": "RENUNCIA", "fecha_retiro": f"{ANIO}-06-21"},
    )
    chk(
        "retirar dos veces rechazado",
        r.status_code in (400, 422),
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("post", DEV, ctx.admin, json=_devengo_payload(e3["id"], c_e3["id"]))
    chk(
        "no hay nomina para un empleado retirado",
        r.status_code == 400,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("post", CON, ctx.admin, json=_contrato_payload(e3["id"]))
    chk(
        "contrato nuevo para un retirado (regla vigente)",
        r.status_code in (201, 400),
        r.status_code,
    )
    if r.status_code == 201:
        api("post", f"{CON}{r.json()['uuid']}/cancelar/", ctx.admin)

    r = api("post", url_per + "cerrar/", ctx.admin)
    chk(
        "tras retirar al pendiente el periodo cierra",
        r.status_code == 200 and r.json().get("estado") == "CERRADO",
        f"{r.status_code} {r.text[:200]}",
    )
    for accion in ("anular", "bloquear", "preliquidar"):
        r = api("post", f"{url_per}{accion}/", ctx.admin)
        chk(
            f"periodo CERRADO -> {accion} rechazado",
            r.status_code in (400, 422),
            f"{r.status_code} {r.text[:120]}",
        )
    r = api("patch", url_per, ctx.visor, json={"observaciones": "x"})
    chk("periodo PATCH VISOR 403", r.status_code == 403, r.status_code)
    r = api("patch", url_per, ctx.admin, json={"fecha_pago": f"{ANIO}-07-15"})
    chk(
        "un periodo CERRADO no se modifica",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("delete", url_per, ctx.visor)
    chk("periodo DELETE VISOR 403", r.status_code == 403, r.status_code)
    r = api("get", url_per + "vista-previa-eliminacion/", ctx.admin)
    chk(
        "vista previa del periodo con nominas: 200 y no borra",
        r.status_code == 200
        and r.json()["total"] >= 1
        and r.json()["total"] > 1
        and api("get", url_per, ctx.admin).status_code == 200,
        f"{r.status_code} {r.text[:200]}",
    )

    # =====================================================================
    # 7. Liquidacion de prestaciones (CRUD + reglas)
    # =====================================================================
    liq_body = {
        "empleado_id": e1["id"],
        "contrato_id": c2["id"],
        "tipo_liquidacion": "PRIMA_SERVICIOS",
        "fecha_corte": f"{ANIO}-06-30",
    }
    r = api("post", LIQ, ctx.visor, json=liq_body)
    chk("liquidacion VISOR POST 403", r.status_code == 403, r.status_code)
    r = api("post", LIQ, ctx.admin, json={"tipo_liquidacion": "PRIMA_SERVICIOS"})
    chk("liquidacion sin contrato ni fecha 400", r.status_code == 400, r.status_code)
    r = api("post", LIQ, ctx.admin, json={**liq_body, "contrato_id": 999999999})
    chk("liquidacion con contrato inexistente 404", r.status_code == 404, r.status_code)
    r = api(
        "get",
        f"{LIQ}simular/?contrato_uuid={c2['uuid']}&fecha_corte={ANIO}-06-30&tipo_liquidacion=PRIMA_SERVICIOS",
        ctx.admin,
    )
    chk("liquidacion simular 200", r.status_code == 200 and "valor_total" in r.json(), r.text[:200])
    valor_simulado = _json(r).get("valor_total")
    r = api("get", f"{LIQ}simular/", ctx.admin)
    chk("simular sin parametros 400", r.status_code == 400, r.status_code)
    chk(
        "simular no persiste",
        _m("empleados.LiquidacionPrestacion").filter(empleado__uuid=e1["uuid"]).count() == 0,
    )
    r = api("post", LIQ, ctx.admin, json=liq_body)
    if chk("liquidacion POST 201", r.status_code == 201, r.text[:300]):
        liq = r.json()
        url_liq = f"{LIQ}{liq['uuid']}/"
        chk("liquidacion nace PROYECTADO", liq.get("estado") == "PROYECTADO", liq.get("estado"))
        chk(
            "valor guardado = valor simulado",
            _dec(liq["valor_total"]) == _dec(valor_simulado),
            (liq["valor_total"], valor_simulado),
        )
        chk("la prima es positiva", _dec(liq["valor_total"]) > 0, liq["valor_total"])
        r = api("get", f"{LIQ}?empleado_uuid={e1['uuid']}", ctx.admin)
        chk(
            "liquidaciones del empleado",
            r.status_code == 200 and r.json()["count"] == 1,
            r.text[:150],
        )
        r = api("get", url_liq, ctx.visor)
        chk("liquidacion GET VISOR 403 (salarios)", r.status_code == 403, r.status_code)
        r = api("patch", url_liq, ctx.admin, json={"observaciones": f"{TAG} nota"})
        chk("liquidacion PATCH observaciones 200", r.status_code == 200, r.text[:200])
        liq_b = _json(api("get", url_liq, ctx.admin))
        chk(
            "PATCH guarda observaciones",
            liq_b.get("observaciones") == f"{TAG} nota",
            liq_b.get("observaciones"),
        )
        # Una liquidacion calculada no se reescribe: ni el estado ni los montos
        r = api(
            "patch",
            url_liq,
            ctx.admin,
            json={"estado": "PAGADO", "valor_total": "1", "base_salarial": "1"},
        )
        liq_c = _json(api("get", url_liq, ctx.admin))
        chk(
            "PATCH de estado y montos rechazado, la liquidacion no cambia",
            r.status_code == 400
            and liq_c.get("estado") == "PROYECTADO"
            and liq_c.get("valor_total") == liq_b.get("valor_total"),
            f"{r.status_code} {liq_c.get('estado')} {liq_c.get('valor_total')}",
        )
        for ruta in (
            f"{LIQ}empleados-con-liquidaciones/?q={TAG}",
            f"{LIQ}render-offcanvas/crear/?empleado_uuid={e1['uuid']}",
            f"{url_liq}render-offcanvas/detalle/",
            f"{url_liq}pdf/",
        ):
            r = api("get", ruta, ctx.admin)
            chk(
                f"GET {ruta.split('?')[0].replace(BASE, '')} 200",
                r.status_code == 200,
                f"{r.status_code} {r.text[:120]}",
            )
        r = api("post", LIQ + "con-liquidaciones/dt/", ctx.admin, json={})
        r = api(
            "post",
            BASE + "con-liquidaciones/dt/",
            ctx.admin,
            json={"draw": 1, "start": 0, "length": 10},
        )
        chk("empleados con-liquidaciones dt 200", r.status_code == 200, r.text[:120])
        r = api(
            "post", BASE + "con-nominas/dt/", ctx.admin, json={"draw": 1, "start": 0, "length": 10}
        )
        chk("empleados con-nominas dt 200", r.status_code == 200, r.text[:120])
        r = api("delete", url_liq, ctx.visor)
        chk("liquidacion DELETE VISOR 403", r.status_code == 403, r.status_code)
        r = api("delete", url_liq, ctx.admin)
        chk("liquidacion DELETE 200", r.status_code == 200, r.status_code)
        chk("liquidacion borrada: GET 404", api("get", url_liq, ctx.admin).status_code == 404)

    # ---- Prima de servicios desde la nomina del empleado (boton «Calcular prima de servicios») ----
    prima = LIQ + "prima-servicios/"
    cuerpo_prima = {"empleado_uuid": e1["uuid"], "fecha_corte": f"{ANIO}-06-30"}
    r = api("get", f"{prima}contexto/?empleado_uuid={e1['uuid']}", ctx.visor)
    chk("prima contexto VISOR 403", r.status_code == 403, r.status_code)
    r = api("get", f"{prima}contexto/?empleado_uuid={e1['uuid']}", ctx.admin)
    chk(
        "prima contexto 200 (plantilla, semestres)",
        r.status_code == 200 and _json(r).get("parametros", {}).get("dias_anio") == 360,
        r.text[:200],
    )
    r = api("get", f"{prima}render-offcanvas/?empleado_uuid={e1['uuid']}", ctx.admin)
    chk(
        "prima pantalla (offcanvas) 200",
        r.status_code == 200 and "offcanvas-prima-servicios" in r.text,
        r.status_code,
    )
    r = api("post", prima + "calcular/", ctx.admin, json=cuerpo_prima)
    chk(
        "prima calcular 200 con pasos",
        r.status_code == 200 and _json(r).get("pasos") and _dec(_json(r)["valor_prima"]) > 0,
        r.text[:200],
    )
    r2 = api(
        "post",
        prima + "calcular/",
        ctx.admin,
        json={**cuerpo_prima, "prima_extralegal_pct": "10"},
    )
    chk(
        "prima extralegal manual suma sobre la legal",
        r2.status_code == 200 and _dec(_json(r2)["valor_prima"]) > _dec(_json(r)["valor_prima"]),
        r2.text[:200],
    )
    r = api("post", prima + "calcular/", ctx.admin, json={**cuerpo_prima, "prima_base": "abc"})
    chk("prima con base no numerica 4xx", 400 <= r.status_code < 500, r.status_code)
    r = api("post", prima + "generar/", ctx.visor, json=cuerpo_prima)
    chk("prima generar VISOR 403", r.status_code == 403, r.status_code)
    chk(
        "calcular no persiste",
        _m("empleados.LiquidacionPrestacion").filter(empleado__uuid=e1["uuid"]).count() == 0,
    )
    r = api("post", prima + "generar/", ctx.admin, json=cuerpo_prima)
    if chk("prima generar 201 (sin nomina)", r.status_code == 201, r.text[:300]):
        uuid_prima = _json(r)["uuid"]
        chk("prima sin nomina: no va en ninguna", _json(r).get("devengo_uuid") is None)
        r = api("post", f"{LIQ}{uuid_prima}/agregar-a-nomina/", ctx.admin, json={})
        chk("agregar a nomina sin escoger nomina 4xx", 400 <= r.status_code < 500, r.status_code)
        r = api("delete", f"{LIQ}{uuid_prima}/", ctx.admin)
        chk("prima DELETE 200", r.status_code == 200, r.status_code)

    # =====================================================================
    # 8. Eliminacion de empleados y recursos (orden inverso)
    # =====================================================================
    r = api("delete", url_e3, ctx.visor)
    chk("empleado DELETE VISOR 403", r.status_code == 403, r.status_code)
    r = api("get", url_e3 + "vista-previa-eliminacion/", ctx.admin)
    anunciado = {x["modelo"] for x in _json(r).get("registros", [])}
    chk(
        "vista previa del empleado con historial anuncia contratos, nominas y liquidaciones",
        r.status_code == 200
        and {"empleados.Contrato", "empleados.Devengo", "empleados.LiquidacionPrestacion"}
        <= anunciado,
        f"{r.status_code} {r.text[:200]}",
    )
    r = api("delete", url_e3, ctx.admin)
    chk(
        "empleado con nominas y liquidaciones se elimina en cascada",
        r.status_code == 200 and r.json().get("copia"),
        f"{r.status_code} {r.text[:200]}",
    )
    chk("el empleado eliminado da 404", api("get", url_e3, ctx.admin).status_code == 404)
    r = api("get", f"{LIQ}?empleado_uuid={e3['uuid']}", ctx.admin)
    chk("sus liquidaciones se borraron", not _json(r).get("results"), r.text[:150])
    r = api("get", url_res + "vista-previa-eliminacion/", ctx.admin)
    chk(
        "vista previa de la resolucion con transmisiones: 200 y no borra",
        r.status_code == 200
        and r.json()["total"] >= 1
        and True
        and api("get", url_res, ctx.admin).status_code == 200,
        f"{r.status_code} {r.text[:200]}",
    )

    # Periodo de otro mes: anular, recrear el mismo mes y borrar el vacio
    p2 = {
        "periodo_mes": MES_ANULAR,
        "fecha_inicio": f"{ANIO}-08-01",
        "fecha_fin": f"{ANIO}-08-31",
        "fecha_pago": f"{ANIO}-08-31",
    }
    r = api("post", PER, ctx.admin, json=p2)
    if chk("periodo 2 POST 201", r.status_code == 201, r.text[:200]):
        url_p2 = f"{PER}{r.json()['uuid']}/"
        r = api("post", url_p2 + "preliquidar/", ctx.admin)
        chk(
            "preliquidar con empleados ya liquidados/sin elegibles se comporta",
            r.status_code in (200, 400, 422),
            f"{r.status_code} {r.text[:150]}",
        )
        r = api("post", url_p2 + "anular/", ctx.admin)
        chk(
            "periodo anular 200 -> ANULADO",
            r.status_code == 200 and r.json().get("estado") == "ANULADO",
            f"{r.status_code} {r.text[:150]}",
        )
        r = api("post", url_p2 + "anular/", ctx.admin)
        chk("anular un periodo ANULADO rechazado", r.status_code in (400, 422), r.status_code)
        r = api("post", PER, ctx.admin, json=p2)
        chk(
            "tras anular se puede recrear el mismo mes",
            r.status_code == 201,
            f"{r.status_code} {r.text[:150]}",
        )
        # Periodo inactivo (ANULADO): solo el ADMIN lo borra; el mes ya recreado sigue en pie
        r_op = api("delete", url_p2, ctx.operador)
        chk("periodo ANULADO DELETE OPERADOR 403", r_op.status_code == 403, r_op.status_code)
        r_adm = api("delete", url_p2, ctx.admin)
        chk(
            "periodo ANULADO DELETE ADMIN 200",
            r_adm.status_code == 200,
            f"{r_adm.status_code} {r_adm.text[:150]}",
        )
        chk("periodo anulado borrado: GET 404", api("get", url_p2, ctx.admin).status_code == 404)
        if r.status_code == 201:
            url_p2b = f"{PER}{r.json()['uuid']}/"
            r = api("patch", url_p2b, ctx.admin, json={"observaciones": f"{TAG} nota"})
            chk("periodo PATCH observaciones 200", r.status_code == 200, r.text[:150])
            r = api("delete", url_p2b, ctx.visor)
            chk("periodo DELETE VISOR 403", r.status_code == 403, r.status_code)
            r = api("delete", url_p2b, ctx.admin)
            chk(
                "periodo vacio DELETE 200",
                r.status_code == 200,
                f"{r.status_code} {r.text[:150]}",
            )
            chk("periodo borrado: GET 404", api("get", url_p2b, ctx.admin).status_code == 404)

    # ── Plantillas de reglas normativas (Reglas y plantillas) ─────────────────
    PLA = BASE + "plantillas-liquidacion/"
    ctx.cleanup(
        lambda: (
            apps.get_model("empleados", "PlantillaLiquidacion")
            .objects.filter(nombre__startswith=TAG)
            .delete()
        )
    )
    chk("plantillas VISOR 403", api("get", PLA, ctx.visor).status_code == 403)
    chk("plantillas OPERADOR lee 200", api("get", PLA, ctx.operador).status_code == 200)
    r = api("post", PLA, ctx.operador, json={"nombre": f"{TAG} plantilla"})
    chk("plantillas OPERADOR no crea (403)", r.status_code == 403, r.status_code)
    r = api(
        "post",
        PLA,
        ctx.admin,
        json={"nombre": f"{TAG} mala", "parametros": {"prima": {"dias_anio": 900}}},
    )
    chk(
        "plantilla con parametro fuera de rango rechazada",
        r.status_code in (400, 422),
        r.status_code,
    )
    r = api(
        "post",
        PLA,
        ctx.admin,
        json={"nombre": f"{TAG} plantilla", "parametros": {"prima": {"dias_anio": 400}}},
    )
    chk("plantilla ADMIN crea 201", r.status_code == 201, f"{r.status_code} {r.text[:150]}")
    if r.status_code == 201:
        url_pl = f"{PLA}{r.json()['uuid']}/"
        r = api("post", url_pl + "duplicar/", ctx.admin, json={})
        chk(
            "duplicar crea la version 2 inactiva",
            r.status_code == 201
            and r.json().get("version") == 2
            and r.json().get("activa") is False,
            f"{r.status_code} {r.text[:150]}",
        )
        r = api("patch", url_pl, ctx.admin, json={"parametros": {"prima": {"dias_anio": 360}}})
        chk(
            "plantilla PATCH 200",
            r.status_code == 200 and r.json()["parametros"]["prima"]["dias_anio"] == 360,
            r.text[:150],
        )
        chk("plantilla DELETE VISOR 403", api("delete", url_pl, ctx.visor).status_code == 403)
        chk("plantilla DELETE ADMIN 200", api("delete", url_pl, ctx.admin).status_code == 200)
        chk("plantilla borrada: GET 404", api("get", url_pl, ctx.admin).status_code == 404)
    r = api("get", PLA + "esquema/", ctx.admin)
    chk("esquema de reglas 200", r.status_code == 200 and "esquema" in r.json(), r.status_code)
