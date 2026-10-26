"""
Servidor HTTP del contenedor `ocr` (RapidOCR). Lo consume `motor_remoto.MotorRemoto` desde web y worker.

API (JSON salvo la subida del PDF), solo en la red interna del compose:
  GET    /health                              -> {"estado": "ok"}
  POST   /v1/documentos        (body = PDF)   -> 201 {"id": "<uuid>"}
  POST   /v1/documentos/<id>/paginas          {"paginas": [1,2,3,4], "dpi": 300}  -> salida de ocr_worker.paginas
  POST   /v1/documentos/<id>/zonas            {"zonas": [{id, pagina, caja}], "dpi": 300} -> salida de ocr_worker.zonas
  DELETE /v1/documentos/<id>                  -> 204
Los PDF se guardan en un directorio temporal y se borran con DELETE o al pasar `RUT_OCR_TTL` segundos.
Autenticacion opcional: si existe RUT_OCR_TOKEN, toda llamada (salvo /health) exige `Authorization: Bearer <token>`.

Solo usa la libreria estandar y ocr_worker (que importa RapidOCR al primer uso): sin dependencias de Django.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_PDF = 10 * 1024 * 1024
MAX_JSON = 256 * 1024
_ID = re.compile(r"^[0-9a-f]{32}$")
_RUTA = re.compile(r"^/v1/documentos/([0-9a-f]{32})(?:/(paginas|zonas))?$")


class Almacen:
    """PDF temporales con vencimiento."""

    def __init__(self, directorio: str | None = None, ttl: int = 600) -> None:
        self.dir = Path(directorio or tempfile.mkdtemp(prefix="rut_ocr_"))
        self.dir.mkdir(parents=True, exist_ok=True)
        self.ttl = ttl

    def guardar(self, contenido: bytes) -> str:
        self.limpiar()
        id_ = uuid.uuid4().hex
        (self.dir / f"{id_}.pdf").write_bytes(contenido)
        return id_

    def ruta(self, id_: str) -> Path | None:
        p = self.dir / f"{id_}.pdf"
        return p if _ID.match(id_) and p.exists() else None

    def borrar(self, id_: str) -> bool:
        p = self.ruta(id_)
        if p:
            p.unlink(missing_ok=True)
        return p is not None

    def limpiar(self) -> None:
        limite = time.time() - self.ttl
        for p in self.dir.glob("*.pdf"):
            if p.stat().st_mtime < limite:
                p.unlink(missing_ok=True)


def crear_servidor(
    host: str, puerto: int, motor, almacen: Almacen, token: str | None = None
) -> ThreadingHTTPServer:
    """`motor` aporta `paginas(ruta, nums, dpi)` y `zonas(ruta, zonas, dpi)` (normalmente el modulo ocr_worker)."""

    class Manejador(BaseHTTPRequestHandler):
        server_version = "rut-ocr"

        def log_message(self, formato, *args):  # access log breve y sin datos del documento
            print(f"{self.address_string()} {formato % args}", flush=True)

        def _responder(self, codigo: int, cuerpo: dict | None = None) -> None:
            datos = (
                b"" if cuerpo is None else json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
            )
            self.send_response(codigo)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(datos)))
            self.end_headers()
            self.wfile.write(datos)

        def _autorizado(self) -> bool:
            if not token:
                return True
            enviado = self.headers.get("Authorization", "")
            return hmac.compare_digest(enviado.encode(), f"Bearer {token}".encode())

        def _leer(self, maximo: int) -> bytes | None:
            try:
                largo = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                largo = -1
            if largo < 0 or largo > maximo:
                self._responder(
                    413, {"codigo": "demasiado_grande", "mensaje": f"maximo {maximo} bytes"}
                )
                return None
            return self.rfile.read(largo)

        def do_GET(self):
            if self.path == "/health":
                return self._responder(200, {"estado": "ok"})
            self._responder(404, {"codigo": "no_encontrado"})

        def do_POST(self):
            if not self._autorizado():
                return self._responder(401, {"codigo": "no_autorizado"})
            if self.path == "/v1/documentos":
                cuerpo = self._leer(MAX_PDF)
                if cuerpo is None:
                    return None
                if not cuerpo.lstrip()[:5] == b"%PDF-":
                    return self._responder(
                        400, {"codigo": "pdf_invalido", "mensaje": "el cuerpo no es un PDF"}
                    )
                return self._responder(201, {"id": almacen.guardar(cuerpo)})
            m = _RUTA.match(self.path)
            if not m or not m.group(2):
                return self._responder(404, {"codigo": "no_encontrado"})
            ruta = almacen.ruta(m.group(1))
            if ruta is None:
                return self._responder(404, {"codigo": "documento_no_encontrado"})
            crudo = self._leer(MAX_JSON)
            if crudo is None:
                return None
            try:
                datos = json.loads(crudo or b"{}")
                dpi = int(datos.get("dpi", 300))
                if not 72 <= dpi <= 600:
                    raise ValueError("dpi fuera de rango")
                if m.group(2) == "paginas":
                    nums = [int(n) for n in datos.get("paginas") or []] or None
                    return self._responder(200, motor.paginas(str(ruta), nums, dpi))
                zonas = datos.get("zonas") or []
                if not isinstance(zonas, list) or len(zonas) > 200:
                    raise ValueError("zonas invalidas")
                return self._responder(200, motor.zonas(str(ruta), zonas, dpi))
            except (ValueError, TypeError, KeyError) as exc:
                return self._responder(
                    400, {"codigo": "peticion_invalida", "mensaje": str(exc)[:200]}
                )
            except Exception as exc:  # noqa: BLE001 - un PDF que rompe el OCR no debe tumbar el servidor
                print(f"error de OCR: {type(exc).__name__}: {exc}", flush=True)
                return self._responder(500, {"codigo": "ocr_fallo", "mensaje": type(exc).__name__})

        def do_DELETE(self):
            if not self._autorizado():
                return self._responder(401, {"codigo": "no_autorizado"})
            m = _RUTA.match(self.path)
            if not m or m.group(2):
                return self._responder(404, {"codigo": "no_encontrado"})
            if not almacen.borrar(m.group(1)):
                return self._responder(404, {"codigo": "documento_no_encontrado"})
            return self._responder(204)

    return ThreadingHTTPServer((host, puerto), Manejador)


def main() -> None:
    try:  # import tardio: arrastra RapidOCR solo al ejecutar el servidor
        from . import ocr_worker  # noqa: PLC0415
    except (
        ImportError
    ):  # dentro del contenedor se ejecuta como script, sin el paquete completo (Python 3.12)
        import ocr_worker  # noqa: PLC0415

    almacen = Almacen(os.environ.get("RUT_OCR_DIR"), int(os.environ.get("RUT_OCR_TTL", "600")))
    servidor = crear_servidor(
        os.environ.get("RUT_OCR_HOST", "0.0.0.0"),  # noqa: S104 - solo la red interna del compose
        int(os.environ.get("RUT_OCR_PORT", "8100")),
        ocr_worker,
        almacen,
        os.environ.get("RUT_OCR_TOKEN") or None,
    )
    threading.Thread(target=ocr_worker._ocr, daemon=True).start()  # precarga los modelos
    print(f"rut-ocr escuchando en {servidor.server_address}", flush=True)
    try:
        servidor.serve_forever()
    finally:
        shutil.rmtree(almacen.dir, ignore_errors=True)


if __name__ == "__main__":
    main()
