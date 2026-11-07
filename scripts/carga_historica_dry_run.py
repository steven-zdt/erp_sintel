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
import zipfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


def _archivos(ruta: Path):
    """Itera (nombre, bytes) de cada .xml bajo `ruta` (carpeta, .xml o .zip), sin extraer a disco."""
    if ruta.is_file():
        candidatos = [ruta]
    else:
        candidatos = sorted(p for p in ruta.rglob("*") if p.is_file())
    for p in candidatos:
        sufijo = p.suffix.lower()
        if sufijo == ".xml":
            yield str(p), p.read_bytes()
        elif sufijo == ".zip":
            try:
                with zipfile.ZipFile(p) as zf:
                    for n in zf.namelist():
                        if n.lower().endswith(".xml"):
                            yield f"{p}!{n}", zf.read(n)
            except zipfile.BadZipFile:
                yield f"{p}", b""


def _cufe(dto: dict) -> str:
    ident = dto.get("identificadores") or {}
    return (
        ident.get("cufe") or ident.get("cude") or dto.get("cufe") or dto.get("cude") or ""
    ).strip()


def clasificar(contenido: bytes, nombre: str, anio: int, empresa_nit: str, vistos: dict):
    from django.utils import timezone

    from apps.facturas.models import Factura, NotaCredito
    from apps.facturas.services.business_service import FacturaBusinessService, same_nit
    from services.document_ingest.ingest_service import ingest_document

    fila = {
        "archivo": nombre, "resultado": "", "tipo": "", "numero": "", "cufe": "",
        "fecha_emision": "", "naturaleza": "", "total": "", "detalle": "",
    }  # fmt: skip
    if not contenido:
        fila.update(resultado="INVALIDO", detalle="archivo vacio o zip corrupto")
        return fila
    try:
        payload, codigo = ingest_document(contenido, filename=Path(nombre).name, preview=True)
    except Exception as exc:  # parser: cualquier fallo es INVALIDO, nunca aborta el lote
        fila.update(resultado="INVALIDO", detalle=f"{type(exc).__name__}: {exc}"[:200])
        return fila
    dto = payload.get("dto") or {}
    if codigo >= 400 or not dto:
        fila.update(
            resultado="INVALIDO", detalle=str(payload.get("message") or payload.get("error"))[:200]
        )
        return fila

    tipo_doc = str(dto.get("document_type") or dto.get("type") or "").lower()
    es_nc = "creditnote" in tipo_doc
    es_nd = "debitnote" in tipo_doc
    emisor, receptor = dto.get("emisor") or {}, dto.get("receptor") or {}
    totales = dto.get("totales") or {}
    numero = FacturaBusinessService.normalize_document_number(dto.get("numero"))
    cufe = _cufe(dto)
    fila.update(
        tipo="NC" if es_nc else "ND" if es_nd else "FE",
        numero=numero, cufe=cufe, fecha_emision=str(dto.get("fecha_emision") or ""),
        total=str(totales.get("total") or ""),
    )  # fmt: skip
    if not numero or not cufe or not dto.get("fecha_emision"):
        fila.update(resultado="INVALIDO", detalle="falta numero, CUFE/CUDE o fecha de emision")
        return fila

    try:
        fecha = datetime.fromisoformat(str(dto["fecha_emision"]))
        if timezone.is_naive(fecha):
            fecha = timezone.make_aware(fecha)
        fecha_local = timezone.localtime(fecha).date()
    except ValueError:
        fila.update(resultado="INVALIDO", detalle=f"fecha ilegible: {dto['fecha_emision']}")
        return fila

    e_raw, r_raw = emisor.get("nit") or "", receptor.get("nit") or ""
    if same_nit(e_raw, empresa_nit):
        fila["naturaleza"] = "VENTA"
    elif same_nit(r_raw, empresa_nit):
        fila["naturaleza"] = "COMPRA"
    else:
        fila.update(resultado="SIN_NATURALEZA", detalle=f"emisor {e_raw} / receptor {r_raw}")
        return fila

    if cufe in vistos:
        fila.update(resultado="DUPLICADO_EN_LOTE", detalle=f"mismo CUFE que {vistos[cufe]}")
        return fila
    vistos[cufe] = nombre

    if es_nc:
        existe = (
            NotaCredito.objects.filter(cude=cufe).exists()
            if hasattr(NotaCredito, "cude")
            else False
        )
    else:
        existe = Factura.objects.filter(cufe=cufe).exists()
    if existe:
        fila.update(resultado="YA_EXISTE", detalle="idempotente: no se vuelve a crear")
        return fila

    if fecha_local.year != anio:
        fila.update(
            resultado="FUERA_DE_EJERCICIO", detalle=f"fecha local {fecha_local} (ejercicio {anio})"
        )
        return fila

    if not (es_nc or es_nd):
        otro = (
            Factura.objects.filter(numero=numero)
            .exclude(cufe=cufe)
            .values_list("cufe", "naturaleza")
            .first()
        )
        if otro:
            fila.update(
                resultado="COLISION_NUMERO", detalle=f"el numero ya lo usa otro CUFE ({otro[1]})"
            )
            return fila
    else:
        ref = dto.get("referencia") or {}
        ref_cufe = ref.get("cufe") or dto.get("ref_factura_cufe")
        ref_num = ref.get("numero") or dto.get("ref_factura_numero")
        en_bd = (
            (ref_cufe and Factura.objects.filter(cufe=ref_cufe).exists())
            or (ref_num and Factura.objects.filter(numero=ref_num).exists())
        )  # fmt: skip
        en_lote = ref_cufe in vistos or any(
            d.get("numero") == ref_num for d in vistos.get("__numeros__", [])
        )
        if not (en_bd or en_lote):
            fila.update(resultado="NC_SIN_FACTURA", detalle=f"referencia {ref_num or ref_cufe}")
            return fila
    vistos.setdefault("__numeros__", []).append({"numero": numero})
    fila.update(resultado="NUEVO", detalle="se crearia")
    return fila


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
