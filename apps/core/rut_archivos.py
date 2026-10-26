"""Persistencia del PDF del RUT para control y soporte (ver `core.models.ArchivoRut`)."""

from __future__ import annotations

import hashlib

from django.core.files.base import ContentFile
from django.utils import timezone

from .models import ArchivoRut


def guardar_pdf(contenido: bytes, nombre: str, usuario) -> ArchivoRut:
    """Guarda el PDF leido (ya validado), una fila por lectura: es el rastro para soporte. La huella permite
    ver que dos lecturas fueron del mismo documento."""
    huella = hashlib.sha256(contenido).hexdigest()
    registro = ArchivoRut(
        nombre_original=(nombre or "")[:255],
        sha256=huella,
        tamano=len(contenido),
        subido_por=usuario if getattr(usuario, "pk", None) else None,
    )
    registro.archivo.save("rut.pdf", ContentFile(contenido), save=False)
    registro.save()
    return registro


def vincular(archivo_uuid, tipo: str, entidad_ref: str) -> ArchivoRut | None:
    """Asocia el PDF guardado con la empresa/cliente/proveedor creado a partir de el. Un uuid desconocido se ignora
    (el alta ya se hizo; el soporte documental no debe tumbarla)."""
    if not archivo_uuid:
        return None
    registro = ArchivoRut.objects.filter(uuid=archivo_uuid).first()
    if registro is None:
        return None
    registro.entidad_tipo = tipo
    registro.entidad_ref = str(entidad_ref)
    registro.vinculado_en = timezone.now()
    registro.save(update_fields=["entidad_tipo", "entidad_ref", "vinculado_en", "updated_at"])
    return registro


def ultimo_pdf(tipo: str, entidad_ref) -> ArchivoRut | None:
    """El PDF de RUT mas reciente vinculado a la entidad (para el enlace "Ver RUT" de las fichas)."""
    if not entidad_ref:
        return None
    return (
        ArchivoRut.objects.filter(entidad_tipo=tipo, entidad_ref=str(entidad_ref))
        .order_by("-vinculado_en", "-created_at")
        .first()
    )
