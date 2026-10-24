"""
Adaptador de Tesseract para el servicio RUT Digest.

El binario `tesseract` (con el idioma `spa`) NO esta instalado por defecto: sin el, `disponible()` es
False y `reconocer()` lanza OcrNoDisponibleError (la API responde 503). Requiere autorizacion
del usuario para instalarlo (ver PLAN_RUT_DIGEST.md, fase 0).
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from .contracts import OcrNoDisponibleError


class TesseractOcr:
    nombre = "tesseract"

    def __init__(self, ejecutable: str | None = None, idioma: str = "spa") -> None:
        self.ejecutable = ejecutable or shutil.which("tesseract")
        self.idioma = idioma

    def disponible(self) -> bool:
        return bool(self.ejecutable) and Path(self.ejecutable).exists()

    def reconocer(self, imagen_png: bytes, *, solo_digitos: bool = False) -> tuple[str, float]:
        if not self.disponible():
            raise OcrNoDisponibleError("tesseract no esta instalado en este entorno")
        with tempfile.TemporaryDirectory() as tmp:
            entrada = Path(tmp) / "zona.png"
            entrada.write_bytes(imagen_png)
            cmd = [self.ejecutable, str(entrada), "stdout", "-l", self.idioma, "--psm", "7", "tsv"]
            if solo_digitos:
                cmd += ["-c", "tessedit_char_whitelist=0123456789"]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
        if proc.returncode != 0:
            raise OcrNoDisponibleError(f"tesseract fallo: {proc.stderr.strip()[:200]}")
        palabras, confs = [], []
        for linea in proc.stdout.splitlines()[1:]:
            c = linea.split("\t")
            if len(c) >= 12 and c[11].strip() and float(c[10]) >= 0:
                palabras.append(c[11].strip())
                confs.append(float(c[10]) / 100)
        return " ".join(palabras), (sum(confs) / len(confs) if confs else 0.0)
