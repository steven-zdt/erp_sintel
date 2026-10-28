"""
Exportacion a disco de los archivos hallados en el buzon (host local, fuera de la BD).

Los originales se guardan bajo `PRIVATE_MEDIA_ROOT/maildigester/<uuid del buzon>/<sha[:2]>/<sha256>.<ext>`:
- Por buzon: dos cuentas nunca comparten carpeta, aunque traigan el mismo archivo.
- Por huella: el mismo contenido dentro de un buzon se escribe UNA sola vez (no se duplica entre correos ni en
  re-escaneos). El nombre original y el correo de origen viven en `MailAttachmentRecord`, no en el nombre del archivo
  (asi tampoco hay rutas controladas por el remitente: `..`, separadores, nombres reservados).
- Escritura atomica (archivo temporal + replace): una caida a mitad de camino no deja un archivo truncado.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from django.conf import settings

SUBCARPETA = "maildigester"
_EXT_SEGURA = re.compile(r"^[a-z0-9]{1,6}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def raiz() -> Path:
    return Path(settings.PRIVATE_MEDIA_ROOT) / SUBCARPETA


def _extension(filename: str) -> str:
    nombre = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    ext = nombre.rsplit(".", 1)[-1].lower() if "." in nombre else ""
    return ext if _EXT_SEGURA.match(ext) else "bin"


def ruta_relativa(mailbox_uuid, sha256: str, filename: str) -> str:
    """Ruta (relativa a PRIVATE_MEDIA_ROOT, con `/`) donde vive el original. Valida la huella."""
    if not _SHA256.match(sha256 or ""):
        raise ValueError("huella sha256 invalida")
    return f"{SUBCARPETA}/{mailbox_uuid}/{sha256[:2]}/{sha256}.{_extension(filename)}"


def guardar_original(
    mailbox_uuid, sha256: str, filename: str, contenido: bytes
) -> tuple[str, bool]:
    """
    Exporta `contenido` a disco si todavia no esta. Devuelve (ruta relativa, escrito):
    `escrito` es False cuando el archivo ya existia (no se vuelve a escribir).
    """
    relativa = ruta_relativa(mailbox_uuid, sha256, filename)
    destino = Path(settings.PRIVATE_MEDIA_ROOT) / relativa
    if destino.is_file():
        return relativa, False
    destino.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=destino.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(contenido)
        os.replace(tmp, destino)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return relativa, True


def leer_original(relativa: str) -> bytes:
    """Lee un original exportado. La ruta debe quedar DENTRO de la carpeta de exportacion."""
    base = raiz().resolve()
    destino = (Path(settings.PRIVATE_MEDIA_ROOT) / relativa).resolve()
    if base not in destino.parents:
        raise ValueError("ruta fuera de la carpeta de exportacion")
    return destino.read_bytes()
