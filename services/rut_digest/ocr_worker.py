"""
Motor de OCR del RUT (RapidOCR). SE EJECUTA CON EL PYTHON DE `.venv-ocr` / DEL CONTENEDOR `ocr` (Python 3.12), NO con
el del ERP (onnxruntime no publica ruedas para Python 3.15).

Como programa (subproceso del ERP en Windows, ver motor_rapidocr.py):
  .\\.venv-ocr\\Scripts\\python.exe services\\rut_digest\\ocr_worker.py paginas <rut.pdf> [--paginas 1,2,4] [--dpi 300]
  .\\.venv-ocr\\Scripts\\python.exe services\\rut_digest\\ocr_worker.py zonas <rut.pdf> [--dpi 300] < zonas.json

Como libreria (servidor HTTP del contenedor `ocr`, ver ocr_server.py): `paginas()` y `zonas()`.

Salida (JSON):
  paginas -> {"motor", "paginas": [{"numero", "ancho", "alto", "fragmentos": [{texto, conf, caja, chars}]}]}
  zonas   -> {"motor", "zonas": {"<id>": [{"c": "7", "conf": 0.99, "x0": 10, "x1": 22}, ...]}}  (ordenado por x)
Las librerias pesadas se importan al primer uso: el modulo se puede importar (y probar) sin rapidocr instalado.
"""

import argparse
import json
import sys
import threading

_motor = None
_carga = threading.Lock()  # creacion del motor
_uso = threading.Lock()  # RapidOCR no es reentrante: un reconocimiento a la vez


def _ocr():
    """Una sola instancia de RapidOCR por proceso (cargar los modelos tarda ~2 s)."""
    global _motor
    with _carga:
        if _motor is None:
            from rapidocr_onnxruntime import RapidOCR

            _motor = RapidOCR()
        return _motor


def _caja(puntos):
    xs = [p[0] for p in puntos]
    ys = [p[1] for p in puntos]
    return [int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))]


def _render(pdf, indice: int, dpi: int):
    return pdf[indice].render(scale=dpi / 72).to_pil().convert("RGB")


def paginas(ruta_pdf: str, nums: list[int] | None, dpi: int) -> dict:
    import numpy as np
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(ruta_pdf)
    salida = []
    for i in range(len(pdf)):
        numero = i + 1
        if nums and numero not in nums:
            continue
        img = _render(pdf, i, dpi)
        with _uso:
            res, _ = _ocr()(np.array(img), return_word_box=True)
        fragmentos = []
        for r in res or []:
            cajas = r[3] if len(r) > 3 else []
            letras = r[4] if len(r) > 4 else []
            fragmentos.append(
                {
                    "texto": r[1],
                    "conf": round(float(r[2]), 4),
                    "caja": _caja(r[0]),
                    "chars": [
                        {"c": c, "x0": int(min(p[0] for p in b)), "x1": int(max(p[0] for p in b))}
                        for c, b in zip(letras, cajas, strict=False)
                    ],
                }
            )
        salida.append(
            {"numero": numero, "ancho": img.size[0], "alto": img.size[1], "fragmentos": fragmentos}
        )
    return {"motor": "rapidocr", "paginas": salida}


def zonas(ruta_pdf: str, pedidas: list[dict], dpi: int) -> dict:
    """Recorta cada zona {id, pagina, caja:[x0,y0,x1,y1]} y la reconoce caracter por caracter."""
    import numpy as np
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(ruta_pdf)
    cache: dict[int, np.ndarray] = {}
    salida: dict[str, list[dict]] = {}
    for z in pedidas:
        n = int(z["pagina"])
        if n not in cache:
            cache[n] = np.array(_render(pdf, n - 1, dpi))
        x0, y0, x1, y1 = (int(v) for v in z["caja"])
        with _uso:
            res, _ = _ocr()(cache[n][y0:y1, x0:x1], return_word_box=True)
        letras = []
        for r in res or []:
            cajas = r[3] if len(r) > 3 else []
            chars = r[4] if len(r) > 4 else []
            confs = r[5] if len(r) > 5 else []
            for c, b, cf in zip(chars, cajas, confs, strict=False):
                letras.append(
                    {
                        "c": c,
                        "conf": round(float(cf), 3),
                        "x0": int(min(p[0] for p in b)),
                        "x1": int(max(p[0] for p in b)),
                    }
                )
        salida[str(z["id"])] = sorted(letras, key=lambda t: t["x0"])
    return {"motor": "rapidocr", "zonas": salida}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("modo", choices=["paginas", "zonas"])
    ap.add_argument("pdf")
    ap.add_argument("--paginas", default="")
    ap.add_argument("--dpi", type=int, default=300)
    a = ap.parse_args()
    if a.modo == "paginas":
        nums = [int(x) for x in a.paginas.split(",") if x.strip()] or None
        json.dump(paginas(a.pdf, nums, a.dpi), sys.stdout, ensure_ascii=False)
    else:
        json.dump(zonas(a.pdf, json.load(sys.stdin), a.dpi), sys.stdout, ensure_ascii=False)
