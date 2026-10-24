"""
Prueba de concepto (solo lectura) del servicio Document Digest de RUT.

Valida sobre un PDF de RUT: (1) que capa de texto trae, para decidir entre parser nativo y OCR;
(2) la verificacion del digito de verificacion (DV) del NIT con el algoritmo de la DIAN;
(3) el mapeo de un resultado normalizado al payload de `clientes.Cliente`.

  .\\.venv\\Scripts\\python.exe -I scripts\\rut_poc.py "RUT SINTEL 2026.pdf" docs\\rut_digest\\poc_rut_sintel_2026.json

No escribe nada ni toca la BD.
"""

import json
import re
import sys
from pathlib import Path

from pdfminer.high_level import extract_text
from pypdf import PdfReader

PESOS_DV = (3, 7, 13, 17, 19, 23, 29, 37, 41, 43, 47, 53, 59, 67, 71)
# Responsabilidades del RUT (casilla 53) que determinan el tratamiento tributario del tercero.
RESP = {"07": "retencion_renta", "09": "retencion_iva", "47": "regimen_simple", "48": "iva"}


def dv_nit(nit: str) -> int:
    resto = sum(int(d) * p for d, p in zip(reversed(nit), PESOS_DV, strict=False)) % 11
    return resto if resto in (0, 1) else 11 - resto


def analizar_pdf(ruta: Path) -> dict:
    lector = PdfReader(str(ruta))
    texto = extract_text(str(ruta))
    paginas = []
    for i, p in enumerate(lector.pages, 1):
        grandes = [im for im in p.images if im.image.size[0] > 600]
        paginas.append(
            {
                "pagina": i,
                "texto_chars": len((p.extract_text() or "").strip()),
                "imagenes_grandes": len(grandes),
            }
        )
    raster = sum(p["imagenes_grandes"] for p in paginas) >= len(paginas) // 2
    return {
        "paginas": len(lector.pages),
        "productor": str((lector.metadata or {}).get("/Producer", "")),
        "texto_total_chars": len(texto.strip()),
        "paginas_detalle": paginas,
        "tiene_valores_en_texto": bool(re.search(r"\b\d{9}\b", texto)),
        "estrategia_recomendada": "OCR sobre imagenes de pagina"
        if raster
        else "parser de texto nativo",
        "formulario_en_texto": (re.search(r"\b(\d{11,12})\b", texto) or [None, None])[1],
    }


def a_cliente(rut: dict) -> dict:
    """Mapeo normalizado -> Cliente (campos de apps/clientes/models.py)."""
    codigos = {r["codigo"] for r in rut["responsabilidades"]}
    regimen = "SIMPLE" if "47" in codigos else ("ORDINARIO" if "48" in codigos else "NO_RESP")
    ident = rut["identificacion"]
    ubic = rut["ubicacion"]
    return {
        "tipo_persona": "JURIDICA"
        if ident["tipo_contribuyente"] == "PERSONA_JURIDICA"
        else "NATURAL",
        "tipo_documento": "NIT",
        "numero_documento": f"{ident['nit']}-{ident['dv']}",
        "razon_social": ident["razon_social"],
        "nombre_comercial": ident.get("nombre_comercial") or ident["razon_social"],
        "regimen_tributario": regimen,
        "es_retenedor": bool(codigos & {"07", "09"}),
        "email": ubic["correo_electronico"],
        "telefono": ubic["telefono_1"],
        "direccion": ubic["direccion_principal"],
        "ciudad": ubic["ciudad"],
    }


if __name__ == "__main__":
    pdf, poc = Path(sys.argv[1]), Path(sys.argv[2])
    print("== 1. Capa de texto del PDF")
    print(json.dumps(analizar_pdf(pdf), ensure_ascii=False, indent=1))
    rut = json.loads(poc.read_text(encoding="utf-8"))
    nit, dv = rut["identificacion"]["nit"], rut["identificacion"]["dv"]
    print(
        f"== 2. DV del NIT {nit}: calculado={dv_nit(nit)} leido={dv} -> {'OK' if dv_nit(nit) == dv else 'NO COINCIDE'}"
    )
    print("== 3. Payload de Cliente")
    print(json.dumps(a_cliente(rut), ensure_ascii=False, indent=1))
