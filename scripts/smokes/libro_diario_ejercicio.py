r"""
Libro Diario (dt) por ejercicio: sin periodo ni fechas muestra el ejercicio elegido, no el mes en curso.

    .venvScripts\python.exe scripts\smoke_http.py scripts\smokes\libro_diario_ejercicio.py

Crea dos asientos LDESMK (marzo de 2025 y diciembre de 2024) y, si no existe, el ejercicio 2025; todo se borra al final.
"""

from __future__ import annotations

from datetime import date

from django.apps import apps

TAG = "LDESMK"
URL = "/api/v1/contabilidad/libro-diario/dt/"
DT = {"draw": 1, "start": 0, "length": 100, "search": {"value": ""}, "order": [], "columns": []}
_creado = {"ejercicio": False}


def _m(label):
    return apps.get_model(label)._default_manager


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def _limpiar():
    _m("contabilidad.AsientoContable").filter(numero__startswith=TAG).delete()
    if _creado["ejercicio"]:
        _m("core.Ejercicio").filter(anio=2025).delete()
        _creado["ejercicio"] = False


def _numeros(resp):
    return [f["numero"] for f in _json(resp).get("data", [])]


def run(ctx):
    ctx.cleanup(_limpiar)
    _limpiar()
    chk, api = ctx.check, ctx.api
    _, creado = _m("core.Ejercicio").get_or_create(
        anio=2025,
        defaults={
            "fecha_inicio": date(2025, 1, 1),
            "fecha_fin": date(2025, 12, 31),
            "estado": "HISTORICO",
        },
    )
    _creado["ejercicio"] = creado
    asiento = _m("contabilidad.AsientoContable")
    for numero, fecha in ((f"{TAG}-2025", "2025-03-10"), (f"{TAG}-2024", "2024-12-31")):
        asiento.create(
            numero=numero,
            fecha=fecha,
            descripcion="Libro Diario por ejercicio",
            estado="APROBADO",
            total_debe=100,
            total_haber=100,
        )

    r = api("POST", URL + "?ejercicio=2025", ctx.admin, json=DT)
    nums = _numeros(r)
    chk("ejercicio=2025 -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    chk("ejercicio=2025 incluye el asiento de marzo 2025", f"{TAG}-2025" in nums)
    chk("ejercicio=2025 excluye el de diciembre 2024", f"{TAG}-2024" not in nums)

    r = api(
        "POST",
        URL + "?ejercicio=todos&fecha_inicio=2024-12-01&fecha_fin=2024-12-31",
        ctx.admin,
        json=DT,
    )
    nums = _numeros(r)
    chk(
        "fechas explicitas (ejercicio=todos) traen solo ese rango",
        f"{TAG}-2024" in nums and f"{TAG}-2025" not in nums,
    )

    r = api("POST", URL + "?ejercicio=todos", ctx.admin, json=DT)
    chk("ejercicio=todos -> mes en curso (sin asientos de 2025)", f"{TAG}-2025" not in _numeros(r))
