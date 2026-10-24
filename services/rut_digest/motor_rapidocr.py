"""
Motor de OCR basado en RapidOCR. Corre en un proceso APARTE con el Python de `.venv-ocr` (Python 3.12),
porque onnxruntime no publica ruedas para Python 3.15. Este modulo (en el venv del ERP) solo lanza el worker.

Configuracion: variable de entorno `RUT_OCR_PYTHON` (ruta al python del venv de OCR); por defecto
`<raiz del repo>/.venv-ocr/Scripts/python.exe` (o `bin/python` en Linux).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .contracts import OcrNoDisponibleError

RAIZ = Path(__file__).resolve().parents[2]
WORKER = Path(__file__).with_name("ocr_worker.py")
TIMEOUT_PAGINAS = 600
TIMEOUT_ZONAS = 180


def python_ocr() -> Path | None:
    configurado = os.environ.get("RUT_OCR_PYTHON")
    candidatos = [Path(configurado)] if configurado else []
    candidatos += [
        RAIZ / ".venv-ocr" / "Scripts" / "python.exe",
        RAIZ / ".venv-ocr" / "bin" / "python",
    ]
    return next((c for c in candidatos if c.exists()), None)


class MotorRapidOcr:
    nombre = "rapidocr"

    def __init__(self, python: Path | None = None, dpi: int = 300) -> None:
        self.python = python or python_ocr()
        self.dpi = dpi

    def disponible(self) -> bool:
        return self.python is not None

    def _ejecutar(self, args: list[str], stdin: str | None, timeout: int) -> dict[str, Any]:
        if not self.disponible():
            raise OcrNoDisponibleError(
                "no existe el entorno de OCR (.venv-ocr); ver requirements/ocr.txt"
            )
        try:
            p = subprocess.run(
                [str(self.python), str(WORKER), *args],
                input=stdin,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=timeout,
                check=False,
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            )
        except subprocess.TimeoutExpired as exc:
            raise OcrNoDisponibleError(f"el OCR excedio el tiempo limite ({timeout} s)") from exc
        if p.returncode != 0:
            raise OcrNoDisponibleError(f"el OCR fallo: {p.stderr.strip()[-300:]}")
        try:
            return json.loads(p.stdout)
        except json.JSONDecodeError as exc:
            raise OcrNoDisponibleError("el OCR devolvio una salida no valida") from exc

    def paginas(self, ruta_pdf: Path, paginas: list[int] | None = None) -> list[dict[str, Any]]:
        args = ["paginas", str(ruta_pdf), "--dpi", str(self.dpi)]
        if paginas:
            args += ["--paginas", ",".join(str(p) for p in paginas)]
        return self._ejecutar(args, None, TIMEOUT_PAGINAS)["paginas"]

    def zonas(self, ruta_pdf: Path, zonas: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        salida = self._ejecutar(
            ["zonas", str(ruta_pdf), "--dpi", str(self.dpi)], json.dumps(zonas), TIMEOUT_ZONAS
        )
        return salida["zonas"]


def guardar_temporal(contenido: bytes) -> Path:
    """Escribe el PDF recibido en un archivo temporal (el worker lo lee por ruta). El llamador lo borra."""
    fd, ruta = tempfile.mkstemp(suffix=".pdf", prefix="rut_")
    with os.fdopen(fd, "wb") as fh:
        fh.write(contenido)
    return Path(ruta)


__all__ = ["MotorRapidOcr", "guardar_temporal", "python_ocr", "sys"]
