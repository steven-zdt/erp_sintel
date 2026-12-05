"""Verifica que las fuentes oficiales de la DIAN usadas por la skill `dian-regimen-simple` sigan respondiendo.

Solo lectura (GET con tiempo limite). No envia datos del ERP ni credenciales. Uso:
    .venv\\Scripts\\python.exe scripts\\dian_verificar_fuentes.py [--json salida.json]

Cada fila: estado HTTP (o error), URL y para que se usa. Un host que no responde (ECONNRESET/timeout) se reporta
tal cual y no se reintenta: en este servidor `www.dian.gov.co` no responde (2026-12-04); `micrositios.dian.gov.co`,
`normograma.dian.gov.co` y `muisca.dian.gov.co` si. La lista vive aqui y en
`.claude/skills/dian-regimen-simple/referencias/fuentes_oficiales_dian.md`; mantener las dos iguales.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

FUENTES = [
    ("https://micrositios.dian.gov.co/regimen-simple-tributacion/", "Portal SIMPLE (inicio)"),
    (
        "https://micrositios.dian.gov.co/regimen-simple-tributacion/personas-naturales-y-juridicas/",
        "Como pagar el anticipo bimestral",
    ),
    (
        "https://micrositios.dian.gov.co/regimen-simple-tributacion/evite-errores-comunes-en-el-pago-del-anticipo/",
        "Errores comunes: 490 el mismo dia",
    ),
    (
        "https://micrositios.dian.gov.co/regimen-simple-tributacion/obligaciones-contribuyentes-del-rst/",
        "Obligaciones del RST",
    ),
    (
        "https://micrositios.dian.gov.co/regimen-simple-tributacion/calendario/",
        "Calendario RST (imagenes de 2024)",
    ),
    (
        "https://micrositios.dian.gov.co/regimen-simple-tributacion/como-diligenciar-el-formulario-2593-para-el-pago-de-anticipo-bimestral-del-rst-2024/",
        "Tutorial 2593 (2024)",
    ),
    (
        "https://micrositios.dian.gov.co/regimen-simple-tributacion/anulacion-formulario-2593/",
        "Anulacion 2593 (pagina sin texto)",
    ),
    (
        "https://normograma.dian.gov.co/dian/compilacion/docs/resolucion_dian_0081_2024.htm",
        "Res. 81/2024: formulario 2593 y formalizacion con el pago",
    ),
    (
        "https://normograma.dian.gov.co/dian/compilacion/docs/resolucion_dian_0227_2025.htm",
        "Res. 227/2025: compilacion (arts. 1.2.2.37-38)",
    ),
    (
        "https://normograma.dian.gov.co/dian/compilacion/docs/decreto_1545_2024.htm",
        "Decreto 1545/2024: anticipos, mora, exclusion",
    ),
    (
        "https://normograma.dian.gov.co/dian/compilacion/docs/oficio_dian_901166_2022.htm",
        "Oficio 901166/2022: presentar con pago",
    ),
    (
        "https://normograma.dian.gov.co/dian/compilacion/docs/oficio_dian_17190_2026.htm",
        "Oficio 17190/2026: ajustes e intereses",
    ),
    ("https://muisca.dian.gov.co/", "MUISCA (portal transaccional)"),
    (
        "https://www.dian.gov.co/Paginas/Vencimientos-tributarios-julio-2026.aspx",
        "Vencimientos por mes (www.dian.gov.co)",
    ),
]


def comprobar(url: str, espera: int = 20) -> str:
    peticion = urllib.request.Request(url, headers={"User-Agent": "verificador-fuentes/1.0"})
    try:
        with urllib.request.urlopen(peticion, timeout=espera) as r:  # noqa: S310 - URLs fijas https de la lista
            return f"HTTP {r.status}"
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}"
    except (TimeoutError, urllib.error.URLError, ConnectionError, OSError) as e:
        return f"ERROR {type(e).__name__}: {str(getattr(e, 'reason', e))[:60]}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", help="ruta del JSON de salida")
    args = ap.parse_args()
    filas = []
    for url, uso in FUENTES:
        estado = comprobar(url)
        filas.append({"url": url, "uso": uso, "estado": estado})
        print(f"{estado:<40} {uso}\n    {url}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(filas, f, ensure_ascii=False, indent=2)
    caidas = [f for f in filas if not f["estado"].startswith("HTTP 2")]
    print(f"\n{len(filas) - len(caidas)}/{len(filas)} responden.")
    return 1 if caidas else 0


if __name__ == "__main__":
    sys.exit(main())
