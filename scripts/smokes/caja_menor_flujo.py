"""
Caja Menor por la API (D-P7): abrir el fondo -> egresos con soporte -> tope y saldo -> reposicion -> arqueo de cierre.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\caja_menor_flujo.py

El fondo de prueba es del mes 2000-01 (sin fondo anterior, no choca con los reales) y todo lo creado lleva CMJSMK
en el beneficiario; se borra por ORM al final. El flujo OPERADOR registra / ADMIN aprueba (custodio distinto del
ADMIN) lo cubre `apps/proveedores/tests/test_caja_menor.py`: aqui el custodio es el ADMIN.
"""

from __future__ import annotations

from django.apps import apps

TAG = "CMJSMK"
BASE = "/api/v1/proveedores/caja-menor/"
PERIODO = "2000-01-15"
CERO = "00000000-0000-0000-0000-000000000000"


def _m(label):
    return apps.get_model(label)._default_manager


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def _limpiar():
    fondos = _m("proveedores.FondoCajaMenor").filter(periodo="2000-01-01")
    _m("proveedores.EgresoCajaMenor").filter(fondo__in=fondos).delete()
    _m("proveedores.ReposicionCajaMenor").filter(fondo__in=fondos).delete()
    fondos.delete()


def run(ctx):
    ctx.cleanup(_limpiar)
    _limpiar()
    chk, api = ctx.check, ctx.api
    admin, visor, operador = ctx.admin, ctx.visor, ctx.operador

    chk("anonimo fondos -> 401", api("GET", BASE + "fondos/", None).status_code == 401)
    chk("VISOR fondos -> 403", api("GET", BASE + "fondos/", visor).status_code == 403)
    chk(
        "OPERADOR custodios -> 403",
        api("GET", BASE + "fondos/custodios/", operador).status_code == 403,
    )
    r = api("GET", BASE + "fondos/custodios/", admin)
    chk("ADMIN custodios -> 200 lista", r.status_code == 200 and isinstance(_json(r), list))
    cuerpo = {"periodo": PERIODO, "monto_asignado": "500000", "tope_egreso": "200000"}
    chk(
        "OPERADOR abrir fondo -> 403",
        api("POST", BASE + "fondos/", operador, json=cuerpo).status_code == 403,
    )
    chk(
        "monto 0 -> 4xx",
        api("POST", BASE + "fondos/", admin, json={**cuerpo, "monto_asignado": "0"}).status_code
        in (400, 422),
    )
    chk(
        "mes futuro -> 4xx",
        api("POST", BASE + "fondos/", admin, json={**cuerpo, "periodo": "2999-01-01"}).status_code
        in (400, 422),
    )
    r = api("POST", BASE + "fondos/", admin, json=cuerpo)
    fondo = _json(r)
    chk(
        "ADMIN abre el fondo -> 201 con disponible = monto",
        r.status_code == 201 and fondo.get("resumen", {}).get("disponible") == "500000.00",
        f"{r.status_code} {r.text[:200]}",
    )
    uuid = fondo.get("uuid", CERO)
    chk(
        "mismo mes otra vez -> 4xx",
        api("POST", BASE + "fondos/", admin, json=cuerpo).status_code in (400, 422),
    )

    egreso = {
        "fecha": PERIODO,
        "valor": "150000",
        "beneficiario": f"{TAG} Papeleria",
        "concepto": "Resmas",
        "soporte_tipo": "FACTURA",
        "soporte_referencia": f"{TAG}-1",
    }
    E = f"{BASE}fondos/{uuid}/egresos/"
    chk(
        "OPERADOR ajeno al fondo registra -> 403",
        api("POST", E, operador, json=egreso).status_code == 403,
    )
    for etiqueta, malo in (
        ("sobre el tope", {"valor": "250000"}),
        ("sin soporte", {"soporte_referencia": " "}),
        ("fecha de otro mes", {"fecha": "2000-02-10"}),
        ("tipo de soporte invalido", {"soporte_tipo": "NADA"}),
    ):
        r = api("POST", E, admin, json={**egreso, **malo})
        chk(
            f"egreso {etiqueta} -> 4xx",
            r.status_code in (400, 422),
            f"{r.status_code} {r.text[:150]}",
        )
    r = api("POST", E, admin, json=egreso)
    e1 = _json(r)
    chk(
        "ADMIN registra egreso -> 201 APROBADO",
        r.status_code == 201 and e1.get("estado") == "APROBADO",
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "OPERADOR aprobar -> 403",
        api("POST", f"{BASE}egresos/{e1.get('uuid', CERO)}/aprobar/", operador).status_code == 403,
    )
    r = api("GET", f"{BASE}fondos/{uuid}/", admin)
    resumen = _json(r).get("resumen", {})
    chk(
        "resumen: disponible 350000 y por reponer 150000",
        resumen.get("disponible") == "350000.00" and resumen.get("por_reponer") == "150000.00",
        f"{r.status_code} {resumen}",
    )

    REP = f"{BASE}fondos/{uuid}/reposiciones/"
    chk(
        "reponer mas de lo aprobado -> 4xx",
        api("POST", REP, admin, json={"valor": "999999"}).status_code in (400, 422),
    )
    chk(
        "OPERADOR reponer -> 403",
        api("POST", REP, operador, json={"valor": "1000"}).status_code == 403,
    )
    r = api("POST", REP, admin, json={"valor": "100000", "nota": TAG})
    chk("reponer 100000 -> 201", r.status_code == 201, f"{r.status_code} {r.text[:150]}")
    repo = _json(r)

    CER = f"{BASE}fondos/{uuid}/cerrar/"
    chk(
        "OPERADOR cerrar -> 403",
        api("POST", CER, operador, json={"efectivo_contado": "450000"}).status_code == 403,
    )
    chk(
        "arqueo con diferencia y sin explicacion -> 4xx",
        api("POST", CER, admin, json={"efectivo_contado": "440000"}).status_code in (400, 422),
    )
    r = api("POST", CER, admin, json={"efectivo_contado": "450000"})
    cerrado = _json(r)
    chk(
        "cierre sin diferencia -> 200 CERRADO",
        r.status_code == 200
        and cerrado.get("estado") == "CERRADO"
        and cerrado.get("diferencia") == "0.00",
        f"{r.status_code} {r.text[:200]}",
    )
    chk(
        "egreso en fondo cerrado -> 4xx",
        api("POST", E, admin, json=egreso).status_code in (400, 422),
    )
    r = api("GET", BASE + "egresos/?estado=APROBADO&fondo_uuid=" + uuid, visor)
    chk("VISOR egresos -> 403", r.status_code == 403)
    r = api("GET", BASE + "egresos/?fondo_uuid=" + uuid, admin)
    chk(
        "ADMIN lista los egresos del fondo",
        r.status_code == 200 and _json(r).get("count", 0) == 1,
        r.text[:150],
    )

    # ---- eliminar en cascada (decision del usuario 2026-11-30): solo ADMIN, con vista previa
    fondos = _m("proveedores.FondoCajaMenor").filter(uuid=uuid)
    chk(
        "VISOR DELETE reposicion -> 403",
        api("DELETE", f"{BASE}reposiciones/{repo.get('uuid', CERO)}/", visor).status_code == 403,
    )
    r = api("DELETE", f"{BASE}reposiciones/{repo.get('uuid', CERO)}/", admin)
    chk(
        "DELETE reposicion de un fondo cerrado -> 200 y avisa del arqueo",
        r.status_code == 200 and "diferencia" in r.text,
        f"{r.status_code} {r.text[:200]}",
    )
    chk(
        "el fondo cerrado queda con la diferencia recalculada",
        _m("proveedores.FondoCajaMenor").get(uuid=uuid).diferencia == 100000,
        _m("proveedores.FondoCajaMenor").get(uuid=uuid).diferencia,
    )
    chk(
        "VISOR DELETE egreso -> 403",
        api("DELETE", f"{BASE}egresos/{e1.get('uuid', CERO)}/", visor).status_code == 403,
    )
    r = api("DELETE", f"{BASE}egresos/{e1.get('uuid', CERO)}/", admin)
    chk("DELETE egreso aprobado -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    r = api("GET", f"{BASE}fondos/{uuid}/vista-previa-eliminacion/", admin)
    chk(
        "fondo: la vista previa 200 y no borra",
        r.status_code == 200 and fondos.exists(),
        f"{r.status_code} {r.text[:150]}",
    )
    chk(
        "VISOR DELETE fondo -> 403",
        api("DELETE", f"{BASE}fondos/{uuid}/", visor).status_code == 403,
    )
    r = api("DELETE", f"{BASE}fondos/{uuid}/", admin)
    chk(
        "DELETE fondo -> 200 y desaparece",
        r.status_code == 200 and not fondos.exists(),
        f"{r.status_code} {r.text[:150]}",
    )
