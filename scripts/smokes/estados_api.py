"""
PATCH y DELETE por la API sobre registros llevados (por ORM) a cada estado final de su modelo.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\estados_api.py

Complementa a crud_api.py: ese crea, edita y borra registros recien nacidos; este prueba lo que
pasa cuando el registro ya esta anulado, aprobado, facturado, retirado... Reutiliza su generador
de payloads. Imprime una tabla (recurso, estado, resultado de PATCH y DELETE) y verifica solo las
reglas ya decididas (`REGLAS`); el resto queda como informe para revisar (decisiones pendientes en
plan_accion_logicanegocio.md). Todo lo creado lleva CRUDAPI y se borra al final.
"""

from __future__ import annotations

import re
import runpy
from pathlib import Path

from django.db import models

CRUD = runpy.run_path(str(Path(__file__).with_name("crud_api.py")))
TAG = CRUD["TAG"]
CAMPOS_ESTADO = (
    "estado",
    "estado_pago",
    "anulado",
    "procesado",
    "conciliado",
    "cerrado",
    "aprobado",
)

# (recurso, campo, valor) -> {"patch": rechazado?, "delete": rechazado?}. True = debe responder 4xx.
REGLAS: dict[tuple[str, str, str], dict[str, bool]] = {
    ("/api/v1/gastos/", "anulado", "True"): {"patch": True},
    ("/api/v1/cotizaciones/", "estado", "APROBADA"): {"delete": True},
    ("/api/v1/cotizaciones/", "estado", "RECHAZADA"): {"delete": True},
    ("/api/v1/cotizaciones/", "estado", "ARCHIVADA"): {"delete": True},
    ("/api/v1/ventas/", "estado", "FACTURADA_DIAN"): {"patch": True, "delete": True},
    ("/api/v1/ventas/", "estado", "ANULADA"): {"patch": True},
    ("/api/v1/inventario/activos/", "estado", "MANTENIMIENTO"): {"delete": True},
}

FILAS: list[str] = []


def _valores(campo):
    if isinstance(campo, models.BooleanField):
        return [True] if not campo.default else [False]
    if campo.choices:
        return [v for v, _ in campo.choices if v != campo.default]
    return []


def run(ctx):
    r = ctx.api("get", "/api/schema/?format=json", ctx.admin)
    paths = r.json()["paths"]
    colecciones = [
        p
        for p, ops in paths.items()
        if p.startswith("/api/v1/")
        and "{" not in p
        and "post" in ops
        and CRUD["_ruta_detalle"](paths, p)
        and p not in CRUD["OMITIR"]
    ]
    creados: dict = {}
    vivos: list = []
    gen = CRUD["Generador"](creados)

    def _limpiar():
        for modelo, pk in reversed(vivos):
            try:
                modelo._default_manager.filter(pk=pk).delete()
            except Exception:  # noqa: BLE001 - PROTECT: lo barre la red de seguridad
                pass
        CRUD["_barrer_tag"]()

    ctx.cleanup(_limpiar)

    def crear(col):
        cls, _m = CRUD["_vista"](col)
        ser_cls = CRUD["_serializer_escritura"](cls, "create") if cls else None
        if ser_cls is None:
            return None
        try:
            payload = gen.payload(ser_cls, CRUD["PAYLOADS"].get(col, {}))
        except CRUD["SinDatos"]:
            return None
        resp = ctx.api("post", col, ctx.admin, json=payload)
        if resp.status_code != 201:
            return None
        ident = CRUD["_ident"](resp.json())
        modelo = CRUD["_modelo"](cls, ser_cls)
        obj = modelo._default_manager.filter(uuid=ident).first() if (modelo and ident) else None
        if obj is None:
            return None
        creados[modelo] = obj
        vivos.append((modelo, obj.pk))
        url = re.sub(r"\{[a-z_]+\}", ident, CRUD["_ruta_detalle"](paths, col))
        return obj, url, CRUD["_campo_editable"](ser_cls, payload)

    pendientes = list(colecciones)
    base: dict = {}
    for _ in range(CRUD["PASADAS"]):
        siguiente = []
        for col in pendientes:
            hecho = crear(col)
            if hecho:
                base[col] = hecho
            else:
                siguiente.append(col)
        if not siguiente or len(siguiente) == len(pendientes):
            break
        pendientes = siguiente

    for col in sorted(base):
        modelo = type(base[col][0])
        det = CRUD["_ruta_detalle"](paths, col)
        for campo in modelo._meta.get_fields():
            if getattr(campo, "name", "") not in CAMPOS_ESTADO or not hasattr(campo, "choices"):
                continue
            for valor in _valores(campo):
                hecho = crear(col)
                if not hecho:
                    FILAS.append(f"{col} {campo.name}={valor}: no se pudo crear")
                    continue
                nuevo, url, editable = hecho
                modelo._default_manager.filter(pk=nuevo.pk).update(**{campo.name: valor})
                patch_res = delete_res = None
                if "patch" in paths[det] and editable:
                    rp = ctx.api("patch", url, ctx.admin, json={editable: f"{TAG} en estado"})
                    patch_res = rp.status_code
                if "delete" in paths[det]:
                    rd = ctx.api("delete", url, ctx.admin)
                    delete_res = rd.status_code
                    if delete_res in (200, 204):
                        vivos[:] = [(m, pk) for m, pk in vivos if pk != nuevo.pk or m is not modelo]
                FILAS.append(
                    f"{col:<46} {campo.name}={valor!s:<16} PATCH {patch_res or '-':<5} "
                    f"DELETE {delete_res or '-'}"
                )
                regla = REGLAS.get((col, campo.name, str(valor)))
                if not regla:
                    continue
                if regla.get("patch") and patch_res is not None:
                    ctx.check(
                        f"{col} {campo.name}={valor}: PATCH rechazado",
                        400 <= patch_res < 500,
                        patch_res,
                    )
                if regla.get("delete") and delete_res is not None:
                    ctx.check(
                        f"{col} {campo.name}={valor}: DELETE rechazado",
                        400 <= delete_res < 500,
                        delete_res,
                    )

    print("\n   Recurso / estado final -> resultado de PATCH y DELETE (informe)")
    for fila in FILAS:
        print("   " + fila)
    ctx.check("sonda de estados ejecutada", bool(FILAS))
