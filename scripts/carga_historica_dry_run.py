"""Dry-run de la carga historica de facturas de un ejercicio (PLAN_CARGA_HISTORICA_2025.md, paso 2).

SOLO LECTURA: parsea cada XML con el MISMO pipeline que la carga real
(`services.document_ingest.ingest_service.ingest_document(preview=True)`) y lo clasifica contra la
BD sin escribir nada. Corre dentro de una transaccion que se deshace igualmente (`djrun --revertir`
es opcional: este script no ejecuta ninguna escritura).

Uso (dentro del contenedor web para ver la BD real):
    python scripts/djrun.py scripts/carga_historica_dry_run.py RUTA [--anio 2025] [--salida DIR]

RUTA = carpeta con .xml, o .zip con .xml (se recorre recursivamente; los .zip se leen en memoria).

Resultados por archivo:
    NUEVO               CUFE/CUDE inexistente, numero libre, fecha dentro del ejercicio
    YA_EXISTE           CUFE/CUDE ya cargado (la carga real es idempotente)
    COLISION_NUMERO     el numero ya lo usa OTRO CUFE (Factura.numero es unico global)
    FUERA_DE_EJERCICIO  la fecha de emision (hora de Colombia) no es del ejercicio
    SIN_NATURALEZA      ni el emisor ni el receptor son la empresa
    NC_SIN_FACTURA      nota credito/debito cuya factura referenciada no esta en BD ni en el lote
    DUPLICADO_EN_LOTE   el mismo CUFE aparece en mas de un archivo del lote
    INVALIDO            XML ilegible o sin campos obligatorios
Criterio para continuar: 0 COLISION_NUMERO sin decision, 0 INVALIDO sin revisar y los
FUERA_DE_EJERCICIO explicados.
"""

from __future__ import annotations

import argparse
import csv
import io
import sys
from collections import Counter, defaultdict
from pathlib import Path

from apps.facturas.services.carga_historica import archivos as _archivos
from apps.facturas.services.carga_historica import clasificar


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ruta")
    ap.add_argument("--anio", type=int, default=2025)
    ap.add_argument(
        "--salida", default=None, help="Carpeta donde escribir resultado.csv y resumen.txt"
    )
    args = ap.parse_args(sys.argv[1:])

    from apps.empresa.models import Empresa

    empresa = Empresa.get_solo()
    if not empresa:
        sys.exit("No hay empresa configurada.")

    filas, vistos = [], {}
    for nombre, contenido in _archivos(Path(args.ruta)):
        filas.append(clasificar(contenido, nombre, args.anio, empresa.nit, vistos))

    por_res = Counter(f["resultado"] for f in filas)
    por_mes = defaultdict(Counter)
    for f in filas:
        por_mes[f["fecha_emision"][:7] or "?"][f["resultado"]] += 1
    por_nat = Counter(
        (f["naturaleza"] or "-", f["tipo"] or "-") for f in filas if f["resultado"] == "NUEVO"
    )

    lineas = [f"DRY-RUN carga historica {args.anio} -- {len(filas)} archivo(s) en {args.ruta}", ""]
    lineas += [f"  {k:20s} {v}" for k, v in sorted(por_res.items())]
    lineas += ["", "Por mes de emision:"]
    lineas += [
        f"  {m}: " + ", ".join(f"{k}={v}" for k, v in sorted(c.items()))
        for m, c in sorted(por_mes.items())
    ]
    lineas += ["", "NUEVO por naturaleza/tipo:"] + [
        f"  {n}/{t}: {c}" for (n, t), c in sorted(por_nat.items())
    ]
    bloqueos = (
        por_res["COLISION_NUMERO"]
        + por_res["INVALIDO"]
        + por_res["NC_SIN_FACTURA"]
        + por_res["SIN_NATURALEZA"]
    )
    lineas += [
        "",
        "CRITERIO PARA CONTINUAR: "
        + ("CUMPLIDO" if not bloqueos else f"NO CUMPLIDO ({bloqueos} por resolver)"),
    ]
    texto = "\n".join(lineas)
    print(texto)

    if args.salida:
        out = Path(args.salida)
        out.mkdir(parents=True, exist_ok=True)
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=list(filas[0].keys()) if filas else ["archivo"])
        w.writeheader()
        w.writerows(filas)
        (out / "resultado.csv").write_text(buf.getvalue(), encoding="utf-8")
        (out / "resumen.txt").write_text(texto, encoding="utf-8")
        print(f"\nEscrito en {out}")


main()
