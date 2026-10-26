"""
Motor de OCR remoto: habla con el contenedor `ocr` (ocr_server.py) por HTTP, dentro de la red interna del compose.

Configuracion (entorno): `RUT_OCR_URL` (p. ej. http://ocr:8100) y, si el servidor lo exige, `RUT_OCR_TOKEN`.
Misma interfaz que MotorRapidOcr (`paginas`, `zonas`, `disponible`) + `liberar(ruta)`: sube el PDF una sola vez por
documento y lo borra del servidor al terminar. Solo usa la libreria estandar.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .contracts import OcrNoDisponibleError

TIMEOUT_SUBIDA = 60
TIMEOUT_PAGINAS = 600
TIMEOUT_ZONAS = 180


class MotorRemoto:
    nombre = "rapidocr-remoto"

    def __init__(self, url: str | None = None, token: str | None = None, dpi: int = 300) -> None:
        self.url = (url or os.environ.get("RUT_OCR_URL") or "").rstrip("/")
        self.token = token if token is not None else os.environ.get("RUT_OCR_TOKEN", "")
        self.dpi = dpi
        self._ids: dict[str, str] = {}  # ruta del PDF local -> id del documento en el servidor

    def disponible(self) -> bool:
        if not self.url:
            return False
        try:
            with urllib.request.urlopen(f"{self.url}/health", timeout=5) as r:  # noqa: S310 - URL interna configurada
                return r.status == 200
        except urllib.error.URLError, OSError:
            return False

    def _peticion(
        self, metodo: str, ruta: str, cuerpo: bytes | None, tipo: str, timeout: int
    ) -> dict[str, Any] | None:
        if not self.url:
            raise OcrNoDisponibleError("RUT_OCR_URL no esta configurada")
        cabeceras = {"Content-Type": tipo}
        if self.token:
            cabeceras["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(
            f"{self.url}{ruta}", data=cuerpo, method=metodo, headers=cabeceras
        )  # noqa: S310
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - URL interna configurada
                datos = r.read()
                return json.loads(datos) if datos else None
        except urllib.error.HTTPError as exc:
            detalle = ""
            try:
                detalle = json.loads(exc.read() or b"{}").get("mensaje", "")
            except ValueError:
                pass
            raise OcrNoDisponibleError(
                f"el servicio OCR respondio HTTP {exc.code} {detalle}".strip()
            ) from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise OcrNoDisponibleError(f"no se pudo contactar al servicio OCR: {exc}") from exc
        except ValueError as exc:
            raise OcrNoDisponibleError("el servicio OCR devolvio una respuesta no valida") from exc

    def _documento(self, ruta_pdf: Path) -> str:
        clave = str(ruta_pdf)
        if clave not in self._ids:
            r = self._peticion(
                "POST",
                "/v1/documentos",
                Path(ruta_pdf).read_bytes(),
                "application/pdf",
                TIMEOUT_SUBIDA,
            )
            self._ids[clave] = r["id"]
        return self._ids[clave]

    def paginas(self, ruta_pdf: Path, paginas: list[int] | None = None) -> list[dict[str, Any]]:
        id_ = self._documento(ruta_pdf)
        cuerpo = json.dumps({"paginas": paginas or [], "dpi": self.dpi}).encode()
        return self._peticion(
            "POST", f"/v1/documentos/{id_}/paginas", cuerpo, "application/json", TIMEOUT_PAGINAS
        )["paginas"]

    def zonas(self, ruta_pdf: Path, zonas: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        id_ = self._documento(ruta_pdf)
        cuerpo = json.dumps({"zonas": zonas, "dpi": self.dpi}).encode()
        return self._peticion(
            "POST", f"/v1/documentos/{id_}/zonas", cuerpo, "application/json", TIMEOUT_ZONAS
        )["zonas"]

    def liberar(self, ruta_pdf: Path) -> None:
        """Borra el PDF del servidor (si se subio). Nunca lanza: es limpieza."""
        id_ = self._ids.pop(str(ruta_pdf), None)
        if id_:
            try:
                self._peticion("DELETE", f"/v1/documentos/{id_}", None, "application/json", 15)
            except OcrNoDisponibleError:
                pass  # el servidor lo borra solo al vencer el TTL
