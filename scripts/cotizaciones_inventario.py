"""
Inventario de SOLO LECTURA de los archivos de cotizaciones locales (Excel/PDF).

No importa nada al ERP ni toca la BD: recorre la carpeta, clasifica los archivos y vuelca a
texto la hoja de cotizacion de cada Excel para que un auditor revise si los datos alcanzan
para cargarlos. Las salidas van a reportes/opencode/cotizaciones_inventario/ (ignorada por git).

  .\\.venv\\Scripts\\python.exe -I scripts\\cotizaciones_inventario.py \\
      --carpeta "G:\\Shares\\Comercial\\SINTEL_2026\\Cotizaciones\\Cotizaciones_2026"

Salidas:
  inventario.csv   una fila por archivo (codigo COT, revision, fechas, hojas, si abre)
  resumen.json     conteos, codigos con varias revisiones, Excel sin PDF y PDF sin Excel
  volcados/*.txt   celdas no vacias de la hoja de cotizacion (--hoja) de cada Excel
"""

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import openpyxl

RAIZ = Path(__file__).resolve().parents[1]
SALIDA_DEFECTO = RAIZ / "reportes" / "opencode" / "cotizaciones_inventario"
PATRON_CODIGO = re.compile(r"COT-(\d{4,5})(?:-(\d{2}))?", re.IGNORECASE)
PATRON_REV = re.compile(r"rev[-_ ]?(\d+)", re.IGNORECASE)
MAX_CELDAS_VOLCADO = 2000


def clasificar(nombre: str) -> dict:
    cod = PATRON_CODIGO.search(nombre)
    rev = PATRON_REV.search(nombre)
    return {
        "codigo": f"COT-{cod.group(1)}" if cod else "",
        "anio_en_codigo": (cod.group(2) or "") if cod else "",
        "revision": rev.group(1) if rev else "",
        "es_copia": nombre.lower().startswith("copia de"),
        "es_plantilla": "no_modificar" in nombre.lower(),
        "es_anterior": "anterior" in nombre.lower(),
    }


def inspeccionar_excel(ruta: Path, hoja: str, volcados: Path) -> tuple[list[str], str, str]:
    """Devuelve (hojas, error, archivo_volcado). Abre en solo lectura."""
    try:
        wb = openpyxl.load_workbook(ruta, read_only=True, data_only=True)
    except Exception as exc:
        return [], f"{type(exc).__name__}: {exc}"[:200], ""
    try:
        hojas = list(wb.sheetnames)
        volcado = ""
        if hoja in wb.sheetnames:
            destino = volcados / f"{ruta.stem}.txt"
            n = 0
            with destino.open("w", encoding="utf-8") as fh:
                for fila in wb[hoja].iter_rows():
                    for celda in fila:
                        if celda.value not in (None, ""):
                            fh.write(f"{celda.coordinate}: {str(celda.value).strip()[:300]}\n")
                            n += 1
                            if n >= MAX_CELDAS_VOLCADO:
                                fh.write("... (truncado)\n")
                                break
                    if n >= MAX_CELDAS_VOLCADO:
                        break
            volcado = destino.name
        return hojas, "", volcado
    except Exception as exc:
        return [], f"{type(exc).__name__}: {exc}"[:200], ""
    finally:
        wb.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--carpeta", required=True, type=Path)
    ap.add_argument("--salida", type=Path, default=SALIDA_DEFECTO)
    ap.add_argument("--hoja", default="2.0 Cotizacion", help="hoja a volcar a texto")
    args = ap.parse_args()

    if not args.carpeta.is_dir():
        print(f"No existe la carpeta: {args.carpeta}", file=sys.stderr)
        return 2
    salida = args.salida.resolve()
    origen = args.carpeta.resolve()
    if salida == origen or origen in salida.parents:
        print("La salida no puede quedar dentro de la carpeta de origen.", file=sys.stderr)
        return 2
    volcados = salida / "volcados"
    volcados.mkdir(parents=True, exist_ok=True)

    filas = []
    for ruta in sorted(args.carpeta.iterdir()):
        if not ruta.is_file() or ruta.name.startswith("~$"):
            continue
        st = ruta.stat()
        fila = {
            "archivo": ruta.name,
            "ext": ruta.suffix.lower(),
            "bytes": st.st_size,
            "modificado": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
            **clasificar(ruta.name),
            "hojas": "",
            "error": "",
            "volcado": "",
        }
        if fila["ext"] in (".xlsx", ".xlsm"):
            hojas, error, volcado = inspeccionar_excel(ruta, args.hoja, volcados)
            fila.update(hojas=" | ".join(hojas), error=error, volcado=volcado)
        filas.append(fila)

    with (salida / "inventario.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(filas[0]) if filas else ["archivo"])
        w.writeheader()
        w.writerows(filas)

    por_codigo = defaultdict(list)
    for f in filas:
        if f["codigo"]:
            por_codigo[f["codigo"]].append(f)
    excel = {Path(f["archivo"]).stem.lower() for f in filas if f["ext"] in (".xlsx", ".xlsm")}
    pdf = {Path(f["archivo"]).stem.lower() for f in filas if f["ext"] == ".pdf"}
    resumen = {
        "carpeta": str(args.carpeta),
        "generado": datetime.now().isoformat(timespec="seconds"),
        "archivos": len(filas),
        "por_extension": {e: sum(f["ext"] == e for f in filas) for e in {f["ext"] for f in filas}},
        "sin_codigo_cot": [f["archivo"] for f in filas if not f["codigo"]],
        "plantillas": [f["archivo"] for f in filas if f["es_plantilla"]],
        "copias": [f["archivo"] for f in filas if f["es_copia"]],
        "excel_con_error": {f["archivo"]: f["error"] for f in filas if f["error"]},
        "excel_sin_hoja_cotizacion": [
            f["archivo"]
            for f in filas
            if f["ext"] in (".xlsx", ".xlsm") and not f["error"] and not f["volcado"]
        ],
        "codigos_unicos": len(por_codigo),
        "codigos_con_varias_versiones": {
            c: [f["archivo"] for f in fs] for c, fs in por_codigo.items() if len(fs) > 2
        },
        "excel_sin_pdf_homonimo": sorted(excel - pdf),
        "pdf_sin_excel_homonimo": sorted(pdf - excel),
    }
    (salida / "resumen.json").write_text(
        json.dumps(resumen, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"{len(filas)} archivos, {len(por_codigo)} codigos COT. Salida: {salida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
