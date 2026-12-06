"""
Smoke de solo lectura (2026-11-18) de lo alineado con los documentos de 2025:

    DIAN: liquidacion-periodo/ con el F-2593 del bimestre (`simple_bimestral`), datos opcionales del contador,
    rango de un mes (sin F-2593), validaciones y permisos; borrador-f2593/ sin tarifa (sugerida) y bimestre invalido.
    EEFF: situacion financiera, estado de resultados, flujo, notas y paquete (pantalla, Excel y PDF) al cierre 2025
    y a un corte intermedio de 2026; ninguno puede responder 5xx.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\dian_eeff.py

No crea ni modifica datos.
"""

from __future__ import annotations

LIQ = "/api/v1/empresas/liquidacion-periodo/"
F2593 = "/api/v1/empresas/borrador-f2593/"
CTB = "/api/v1/contabilidad/asientos-contables/"


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def run(ctx):
    chk, api = ctx.check, ctx.api

    # ---------------------------------------------------------------- DIAN
    bim = "?fecha_inicio=2026-05-01&fecha_fin=2026-06-30"
    r = api("GET", LIQ + bim, ctx.admin)
    d = _json(r)
    chk("liquidacion bimestre -> 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
    sb = d.get("simple_bimestral") or {}
    chk("trae el F-2593 del bimestre", sb.get("formulario") == "F-2593" and sb.get("periodo") == 3)
    chk("el F-2593 trae palancas y arrastres", "palancas" in sb and "arrastres" in sb)
    r = api(
        "GET",
        LIQ
        + bim
        + "&tarifa_ica_por_mil=12&ingresos_excluidos_ica=1000&aportes_pension=5000&ingresos_no_constitutivos=0",
        ctx.operador,
    )
    chk("liquidacion con datos del contador (OPERADOR) -> 200", r.status_code == 200, r.text[:200])
    r = api("GET", LIQ + "?fecha_inicio=2026-05-01&fecha_fin=2026-05-31", ctx.admin)
    chk(
        "un mes no trae F-2593",
        r.status_code == 200 and _json(r).get("simple_bimestral") is None,
        r.text[:200],
    )
    r = api("GET", LIQ + bim + "&aportes_pension=-1", ctx.admin)
    chk("pension negativa -> 4xx", 400 <= r.status_code < 500, str(r.status_code))
    r = api("GET", LIQ + bim, ctx.visor)
    chk("VISOR liquidacion -> 403", r.status_code == 403, str(r.status_code))
    r = api("GET", LIQ + "?fecha_inicio=2025-11-01&fecha_fin=2025-12-31", ctx.admin)
    chk("liquidacion 2025 B6 -> 200", r.status_code == 200, r.text[:200])

    r = api("GET", F2593 + "?anio=2026&bimestre=3", ctx.admin)
    chk("borrador F-2593 sin tarifa (sugerida) -> 200", r.status_code == 200, r.text[:200])
    r = api("GET", F2593 + "?anio=2026&bimestre=7", ctx.admin)
    chk("borrador bimestre 7 -> 4xx", 400 <= r.status_code < 500, str(r.status_code))

    # ---------------------------------------------------------------- EEFF
    for corte in ("2025-12-31", "2026-10-31"):
        r = api("GET", f"{CTB}reporte-situacion-financiera/?corte={corte}", ctx.admin)
        d = _json(r)
        chk(
            f"ESF {corte} -> 200 y cuadra",
            r.status_code == 200 and (d.get("verificacion") or {}).get("cuadra") is True,
            r.text[:200],
        )
        chk(f"ESF {corte} informa sus fuentes", "fuentes" in d)
        inicio = corte[:4] + "-01-01"
        r = api(
            "GET",
            f"{CTB}reporte-estado-resultados-niif/?fecha_inicio={inicio}&fecha_fin={corte}",
            ctx.admin,
        )
        chk(f"ER {inicio}..{corte} -> 200", r.status_code == 200, r.text[:200])
        r = api(
            "GET",
            f"{CTB}reporte-flujo-efectivo/?fecha_inicio={inicio}&fecha_fin={corte}",
            ctx.admin,
        )
        d = _json(r)
        chk(
            f"flujo {corte} -> 200 y cuadra",
            r.status_code == 200 and (d.get("verificacion") or {}).get("cuadra") is True,
            r.text[:200],
        )
        r = api("GET", f"{CTB}reporte-notas-estados-financieros/?corte={corte}", ctx.admin)
        chk(f"notas {corte} -> 200", r.status_code == 200, r.text[:200])
        r = api("GET", f"{CTB}reporte-estados-financieros/?corte={corte}", ctx.admin)
        chk(f"paquete {corte} -> 200", r.status_code == 200, r.text[:200])
        for formato in ("xlsx", "pdf"):
            r = api(
                "GET",
                f"{CTB}reporte-estados-financieros-export/?corte={corte}&formato={formato}",
                ctx.admin,
            )
            chk(
                f"export {formato} {corte} -> 200",
                r.status_code == 200 and len(r.content) > 1000,
                f"{r.status_code}",
            )

    # ------------------------------------------- datos del contador F-2593 (2026-11-20)
    DATOS = "/api/v1/empresas/datos-f2593/"

    def _limpiar_datos():
        from django.apps import apps as django_apps

        django_apps.get_model("empresa", "DatoContadorF2593").objects.filter(anio=2099).delete()

    ctx.cleanup(_limpiar_datos)
    _limpiar_datos()
    cuerpo = {
        "anio": 2099,
        "periodo": 2,
        "aportes_pension": "1260654",
        "tarifas_ica": {"25175": "7"},
        "fuente": "smoke",
    }
    r = api("POST", DATOS, ctx.admin, json=cuerpo)
    chk("datos-f2593 ADMIN crea -> 201", r.status_code == 201, r.text[:200])
    uid = _json(r).get("uuid")
    chk(
        "datos-f2593 OPERADOR lista -> 200",
        api("GET", DATOS + "?anio=2099", ctx.operador).status_code == 200,
    )
    chk(
        "datos-f2593 OPERADOR crea -> 403",
        api("POST", DATOS, ctx.operador, json=cuerpo).status_code == 403,
    )
    chk("datos-f2593 VISOR -> 403", api("GET", DATOS, ctx.visor).status_code == 403)
    if uid:
        r = api("PATCH", f"{DATOS}{uid}/", ctx.admin, json={"tarifas_ica": {"25175": "Chia"}})
        chk("datos-f2593 tarifa invalida -> 4xx", 400 <= r.status_code < 500, str(r.status_code))
        # Eliminacion en cascada (2026-11-30): el DELETE responde 200 con el resumen de lo borrado.
        borrado = api("DELETE", f"{DATOS}{uid}/", ctx.admin)
        chk("datos-f2593 ADMIN borra -> 200", borrado.status_code == 200, str(borrado.status_code))
