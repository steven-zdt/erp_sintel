"""
Registro por archivo de la ingesta por correo (F1 del plan de mejora del mail digester).

Cada adjunto de un correo -y cada archivo dentro de un comprimido- termina en UN resultado de `Resultado`:
nada se descarta sin dejar rastro. El pipeline emite diccionarios con estas claves a un callback
(`on_attachment`); quien orquesta (la tarea Celery) los persiste. Este modulo no conoce el ORM.
"""

from __future__ import annotations

import hashlib
from typing import Any


class Resultado:
    """Que paso con un archivo. Valores estables: se guardan en BD y se filtran por API."""

    UBL = "UBL"  # XML del que se extrajo al menos una factura / nota credito
    XML_NO_FACTURA = "XML_NO_FACTURA"  # XML valido sin factura (p. ej. ApplicationResponse)
    XML_ILEGIBLE = "XML_ILEGIBLE"  # vacio o no decodificable
    PDF_SIN_PROCESAR = "PDF_SIN_PROCESAR"  # PDF registrado antes de F3 (se reclasifica desde disco)
    PDF_FACTURA = "PDF_FACTURA"  # PDF que parece factura / nota (tipo, numero y CUFE); no crea nada
    PDF_OTRO = "PDF_OTRO"  # PDF legible que no es factura ni nota (soporte de pago, etc.)
    PDF_ILEGIBLE = "PDF_ILEGIBLE"  # PDF sin texto (escaneado, cifrado, corrupto o muy grande)
    ARCHIVO_EXPANDIDO = "ARCHIVO_EXPANDIDO"  # ZIP abierto; sus miembros tienen su propio registro
    ARCHIVO_ANIDADO = "ARCHIVO_ANIDADO"  # comprimido dentro de un comprimido (se expande en F2)
    FORMATO_NO_SOPORTADO = "FORMATO_NO_SOPORTADO"  # RAR / 7z
    ARCHIVO_CORRUPTO = "ARCHIVO_CORRUPTO"  # no se pudo abrir
    DEMASIADO_GRANDE = "DEMASIADO_GRANDE"  # excede el limite de tamano por adjunto
    IRRELEVANTE = "IRRELEVANTE"  # imagen, hoja de calculo, etc.: no es un formato de factura
    PARTE_OMITIDA = "PARTE_OMITIDA"  # parte MIME adjunta sin nombre o ilegible
    MIEMBRO_OMITIDO = "MIEMBRO_OMITIDO"  # miembro de un comprimido que no se extrajo
    ERROR = "ERROR"  # fallo inesperado procesando el adjunto o el correo
    SIN_ADJUNTOS = "SIN_ADJUNTOS"  # evento de correo (no se persiste): el correo no traia adjuntos

    TODOS = (
        UBL,
        XML_NO_FACTURA,
        XML_ILEGIBLE,
        PDF_SIN_PROCESAR,
        PDF_FACTURA,
        PDF_OTRO,
        PDF_ILEGIBLE,
        ARCHIVO_EXPANDIDO,
        ARCHIVO_ANIDADO,
        FORMATO_NO_SOPORTADO,
        ARCHIVO_CORRUPTO,
        DEMASIADO_GRANDE,
        IRRELEVANTE,
        PARTE_OMITIDA,
        MIEMBRO_OMITIDO,
        ERROR,
    )


# Indices de adjunto reservados para lo que no es un adjunto enumerado (la clave del registro es unica).
INDICE_ERROR_CORREO = -1
INDICE_PARTE_OMITIDA_BASE = -2  # la n-esima parte omitida usa -(2 + n)


def sha256_de(contenido: bytes | None) -> str:
    return hashlib.sha256(contenido or b"").hexdigest()


def es_pdf(filename: str, content_type: str, content: bytes) -> bool:
    return (
        (filename or "").lower().endswith(".pdf")
        or (content_type or "").lower() == "application/pdf"
        or (content or b"")[:5] == b"%PDF-"
    )


def extension_de(filename: str) -> str:
    nombre = (filename or "").rsplit("/", 1)[-1]
    return nombre.rsplit(".", 1)[-1].lower()[:10] if "." in nombre else "(sin extension)"


def registro_base(ctx: dict[str, Any], **campos: Any) -> dict[str, Any]:
    """Registro con el contexto del correo (uid, Message-ID, asunto, remitente, fecha) y los campos del archivo."""
    return {
        "message_uid": ctx.get("message_uid"),
        "message_id_header": ctx.get("message_id_header", ""),
        "asunto": ctx.get("asunto", ""),
        "remitente": ctx.get("remitente", ""),
        "fecha_recepcion": ctx.get("fecha_recepcion", ""),
        "attachment_index": campos.pop("attachment_index", INDICE_ERROR_CORREO),
        "member_path": campos.pop("member_path", ""),
        "filename": "",
        "content_type": "",
        "size_bytes": 0,
        "sha256": "",
        "outcome": Resultado.ERROR,
        "reason": "",
        "documents_found": 0,
        "detected_type": "",
        "detected_number": "",
        "detected_cufe": "",
        **campos,
    }


# Version del motor de escaneo. Un correo escaneado con una version anterior vuelve a escanearse (p. ej. cuando una
# fase nueva empiece a procesar lo que antes solo se registraba, como los PDF): subir este numero invalida la memoria.
VERSION_ESCANEO = 2  # 2: F3 clasifica los PDF
