"""
Auditor de arquitectura del ERP SINTEL (solo lectura, sin dependencias externas: usa el modulo ast).

  .venv\\Scripts\\python.exe scripts\architecture_audit.py                  # reporte y codigo de salida
  .venv\\Scripts\\python.exe scripts\architecture_audit.py --grafo grafo.json   # ademas exporta el grafo de apps
  .venv\\Scripts\\python.exe scripts\architecture_audit.py --actualizar-base    # acepta los hallazgos actuales

Reglas (ver CLAUDE.md):
  R1 dependencias circulares entre apps en imports de modulo (los imports dentro de funciones se informan aparte).
  R2 referencias prohibidas de multi-tenant: django_tenants, apps.public, schema_context, tenant_context,
     connection.tenant y campos o FK `empresa` / `empresa_id` fuera de la app empresa.
  R3 modelo Pull contable: ninguna app crea AsientoContable ni MovimientoContable fuera de `contabilidad`.
  R4 DRF: los ViewSet de apps heredan de BaseModelViewSet (no de ModelViewSet de rest_framework directo).
  R5 capa de servicios (aviso): persistencia directa (.objects.create / .save() / .delete()) dentro de viewsets.

Los hallazgos ya existentes se aceptan en scripts/architecture_audit.baseline.json: la corrida falla SOLO si aparece
uno nuevo en R1 a R4 (R5 solo informa). Asi cada cambio nuevo se valida sin reabrir la deuda historica.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from collections import defaultdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
BASE = Path(__file__).with_name("architecture_audit.baseline.json")
CARPETAS = ("apps", "services")
PROHIBIDOS_IMPORT = ("django_tenants", "tenant_schemas", "apps.public")
PROHIBIDOS_NOMBRE = ("schema_context", "tenant_context")
MODELOS_CONTABLES = ("AsientoContable", "MovimientoContable")


def archivos_py():
    for carpeta in CARPETAS:
        for ruta in (RAIZ / carpeta).rglob("*.py"):
            partes = set(ruta.parts)
            if "migrations" in partes or "tests" in partes or "__pycache__" in partes:
                continue
            if ruta.name.startswith("test_") or ruta.name == "conftest.py":
                continue
            yield ruta


def app_de(ruta: Path) -> str | None:
    rel = ruta.relative_to(RAIZ).parts
    if rel[0] == "apps" and len(rel) > 2:
        return rel[1]
    if rel[0] == "services" and len(rel) > 2:
        return "services." + rel[1]
    return None


def destino_de(modulo: str) -> str | None:
    p = modulo.split(".")
    if p[0] == "apps" and len(p) > 1:
        return p[1]
    if p[0] == "services" and len(p) > 1:
        return "services." + p[1]
    return None


def analizar():
    arbol_mod = defaultdict(set)  # imports de modulo
    arbol_lazy = defaultdict(set)  # imports dentro de funciones
    hallazgos = defaultdict(list)  # regla -> lista de textos
    modelos = defaultdict(list)

    for ruta in sorted(archivos_py()):
        rel = ruta.relative_to(RAIZ).as_posix()
        app = app_de(ruta)
        try:
            codigo = ruta.read_text(encoding="utf-8")
            arbol = ast.parse(codigo)
        except SyntaxError, UnicodeDecodeError:
            continue

        # --- imports (R1, R2) con su nivel de anidamiento
        def visitar(nodo, dentro_de_funcion=False, app=app, rel=rel):
            for hijo in ast.iter_child_nodes(nodo):
                en_func = dentro_de_funcion or isinstance(
                    hijo, (ast.FunctionDef, ast.AsyncFunctionDef)
                )
                nombres = []
                if isinstance(hijo, ast.Import):
                    nombres = [a.name for a in hijo.names]
                elif isinstance(hijo, ast.ImportFrom) and hijo.module and hijo.level == 0:
                    nombres = [hijo.module]
                for n in nombres:
                    for prohibido in PROHIBIDOS_IMPORT:
                        if n == prohibido or n.startswith(prohibido + "."):
                            hallazgos["R2"].append(f"{rel}: import prohibido {n}")
                    d = destino_de(n)
                    if app and d and d != app:
                        (arbol_lazy if en_func else arbol_mod)[app].add(d)
                visitar(hijo, en_func, app, rel)

        visitar(arbol)

        # --- nombres y atributos prohibidos (R2), creacion de asientos (R3), viewsets (R4, R5)
        es_viewset = rel.endswith(("viewsets.py", "views.py")) and "/api/" in rel
        for nodo in ast.walk(arbol):
            if isinstance(nodo, ast.Name) and nodo.id in PROHIBIDOS_NOMBRE:
                hallazgos["R2"].append(f"{rel}:{nodo.lineno}: uso de {nodo.id}")
            if (
                isinstance(nodo, ast.Attribute)
                and nodo.attr == "tenant"
                and isinstance(nodo.value, ast.Name)
                and nodo.value.id == "connection"
            ):
                hallazgos["R2"].append(f"{rel}:{nodo.lineno}: connection.tenant")
            if isinstance(nodo, ast.ClassDef):
                bases = {getattr(b, "id", getattr(b, "attr", "")) for b in nodo.bases}
                if "Model" in bases or any(b.endswith("Model") for b in bases if b):
                    modelos[app or rel].append(nodo.name)
                if app and app != "empresa" and rel.endswith("models.py"):
                    for item in nodo.body:
                        if isinstance(item, ast.Assign):
                            for t in item.targets:
                                if isinstance(t, ast.Name) and t.id in ("empresa", "empresa_id"):
                                    hallazgos["R2"].append(
                                        f"{rel}:{item.lineno}: campo {t.id} en {nodo.name}"
                                    )
                if rel.endswith(("viewsets.py", "views.py")) and nodo.name.endswith("ViewSet"):
                    nombres_base = {getattr(b, "id", getattr(b, "attr", "")) for b in nodo.bases}
                    if (
                        "ModelViewSet" in nombres_base
                        and "BaseModelViewSet" not in nombres_base
                        and not any(n.endswith("BaseModelViewSet") for n in nombres_base)
                    ):
                        hallazgos["R4"].append(f"{rel}:{nodo.lineno}: {nodo.name} usa ModelViewSet")
            if isinstance(nodo, ast.Call) and app != "contabilidad":
                f = nodo.func
                nombre = None
                if isinstance(f, ast.Name) and f.id in MODELOS_CONTABLES:
                    nombre = f.id  # AsientoContable(...)
                elif (
                    isinstance(f, ast.Attribute)
                    and f.attr in ("create", "bulk_create", "get_or_create")
                    and isinstance(f.value, ast.Attribute)
                    and f.value.attr == "objects"
                    and isinstance(f.value.value, ast.Name)
                    and f.value.value.id in MODELOS_CONTABLES
                ):
                    nombre = f.value.value.id
                if nombre:
                    hallazgos["R3"].append(
                        f"{rel}:{nodo.lineno}: crea {nombre} fuera de contabilidad"
                    )
            if es_viewset and isinstance(nodo, ast.Call):
                f = nodo.func
                if isinstance(f, ast.Attribute) and f.attr in ("create", "save", "delete"):
                    destino = f.value
                    if f.attr == "create" and not (
                        isinstance(destino, ast.Attribute) and destino.attr == "objects"
                    ):
                        continue
                    hallazgos["R5"].append(f"{rel}:{nodo.lineno}: .{f.attr}() en viewset")

        if rel.endswith("models.py") and app:
            pass

    return arbol_mod, arbol_lazy, hallazgos, modelos


def ciclos(grafo):
    """Componentes fuertemente conexos con mas de un nodo (Tarjan, iterativo no necesario: grafo pequeno)."""
    indice, pila, en_pila = {}, [], set()
    bajo, resultado, contador = {}, [], [0]

    def fuerte(v):
        indice[v] = bajo[v] = contador[0]
        contador[0] += 1
        pila.append(v)
        en_pila.add(v)
        for w in grafo.get(v, ()):
            if w not in indice:
                fuerte(w)
                bajo[v] = min(bajo[v], bajo[w])
            elif w in en_pila:
                bajo[v] = min(bajo[v], indice[w])
        if bajo[v] == indice[v]:
            comp = []
            while True:
                w = pila.pop()
                en_pila.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                resultado.append(sorted(comp))

    sys.setrecursionlimit(10000)
    for v in sorted(grafo):
        if v not in indice:
            fuerte(v)
    return sorted(resultado)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument(
        "--grafo", help="exporta el grafo de apps (nodos, aristas, modelos) a este JSON"
    )
    ap.add_argument("--actualizar-base", action="store_true", help="acepta los hallazgos actuales")
    ap.add_argument(
        "--todo", action="store_true", help="muestra tambien los hallazgos ya aceptados"
    )
    args = ap.parse_args()

    mod, lazy, hallazgos, modelos = analizar()
    hallazgos["R1"] = ["ciclo de imports de modulo: " + " <-> ".join(c) for c in ciclos(mod)]
    info_lazy = [
        "ciclo con imports dentro de funciones: " + " <-> ".join(c)
        for c in ciclos(
            {k: set(mod.get(k, set())) | set(lazy.get(k, set())) for k in set(mod) | set(lazy)}
        )
    ]

    if args.grafo:
        nodos = sorted(set(mod) | set(lazy) | {d for s in mod.values() for d in s})
        datos = {
            "nodos": nodos,
            "aristas_modulo": {k: sorted(v) for k, v in sorted(mod.items())},
            "aristas_en_funcion": {k: sorted(v) for k, v in sorted(lazy.items())},
            "modelos": {k: sorted(set(v)) for k, v in sorted(modelos.items())},
        }
        Path(args.grafo).write_text(
            json.dumps(datos, indent=1, ensure_ascii=True), encoding="utf-8"
        )
        print(f"grafo escrito en {args.grafo} ({len(nodos)} nodos)")

    estricto = ("R1", "R2", "R3", "R4")
    actual = {r: sorted(set(hallazgos[r])) for r in estricto + ("R5",)}
    if args.actualizar_base:
        BASE.write_text(json.dumps({r: actual[r] for r in estricto}, indent=1), encoding="utf-8")
        print(f"base actualizada: {BASE.name} ({sum(len(actual[r]) for r in estricto)} aceptados)")
        return 0
    aceptado = json.loads(BASE.read_text(encoding="utf-8")) if BASE.exists() else {}
    nuevos = {r: [h for h in actual[r] if h not in set(aceptado.get(r, []))] for r in estricto}

    nombres = {
        "R1": "dependencias circulares entre apps",
        "R2": "referencias multi-tenant prohibidas",
        "R3": "asientos contables creados fuera de contabilidad (modelo Pull)",
        "R4": "ViewSet sin BaseModelViewSet",
    }
    total_nuevos = 0
    for r in estricto:
        print(
            f"{r} {nombres[r]}: {len(nuevos[r])} nuevo(s), {len(actual[r]) - len(nuevos[r])} aceptado(s)"
        )
        for h in nuevos[r]:
            print("   NUEVO  " + h)
        if args.todo:
            for h in actual[r]:
                if h not in nuevos[r]:
                    print("   base   " + h)
        total_nuevos += len(nuevos[r])
    print(f"R5 persistencia directa en viewsets (aviso): {len(actual['R5'])}")
    if info_lazy:
        print("aviso: " + "; ".join(info_lazy))
    print("RESULTADO: " + ("FALLA" if total_nuevos else "OK"))
    return 1 if total_nuevos else 0


if __name__ == "__main__":
    sys.exit(main())
