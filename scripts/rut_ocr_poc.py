"""PoC de OCR del RUT (solo lectura): renderiza el PDF a 300 dpi y reconoce cada pagina con RapidOCR.

  .\\.venv-ocr\\Scripts\\python.exe scripts\\rut_ocr_poc.py "<rut.pdf>" <salida.json>

Corre en el venv aparte `.venv-ocr` (Python 3.12; ver requirements/ocr.txt). Salida: por pagina, lista de
fragmentos con texto, confianza y caja. No escribe nada fuera del archivo de salida indicado.
"""

import json
import sys
import time

import numpy as np
import pypdfium2 as pdfium
from rapidocr_onnxruntime import RapidOCR

pdf = pdfium.PdfDocument(sys.argv[1])
ocr = RapidOCR()
t0 = time.time()
salida = {}
for i in range(len(pdf)):
    img = pdf[i].render(scale=300 / 72).to_pil().convert("RGB")
    res, _ = ocr(np.array(img))
    salida[i + 1] = [
        {"texto": r[1], "conf": round(float(r[2]), 3), "caja": [[int(x) for x in p] for p in r[0]]}
        for r in (res or [])
    ]
    print(
        f"pag {i + 1}: render {img.size}, {len(salida[i + 1])} fragmentos, acum {time.time() - t0:.1f}s"
    )
json.dump(salida, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False)
