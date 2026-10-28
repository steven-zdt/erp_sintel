"""
Inventario de archivos y memoria de escaneo de la ingesta por correo (F1).

- `registrar_archivo`: UNA fila por archivo (adjunto o miembro de un comprimido) y la exportacion de su original a disco.
- `registrar_correo` / `uids_ya_escaneados`: memoria de escaneo por buzon. Un correo escaneado completo, con la
  version actual del motor, no se vuelve a descargar.
- `resumen_memoria`: historial de lo que un buzon ha recorrido.

Todo esta acotado al buzon (`MailInboxConfig`): dos cuentas nunca comparten filas ni carpetas.
"""

from __future__ import annotations

import logging
from email.utils import parsedate_to_datetime

from django.db.models import Count, Max, Min
from django.utils import timezone

from apps.facturas.models import MailAttachmentRecord, MailIngestionRun, MailMessageScan
from services.maildigester import almacen
from services.maildigester.registro import VERSION_ESCANEO, Resultado

logger = logging.getLogger("maildigester")


def _fecha(valor):
    if not valor:
        return None
    try:
        return parsedate_to_datetime(valor)
    except TypeError, ValueError:
        return None


def registrar_archivo(registro: dict, *, config, run) -> MailAttachmentRecord | None:
    """
    Guarda (o actualiza) el registro de un archivo y exporta su original a disco si todavia no esta.
    Devuelve la fila, o None si el evento no es un archivo (`SIN_ADJUNTOS`). Si la exportacion falla, el registro se
    guarda igual con `stored_path` vacio y el motivo: perder el disco no debe perder el inventario.
    """
    if registro["outcome"] == Resultado.SIN_ADJUNTOS:
        return None

    contenido = registro.get("contenido")
    stored_path = ""
    reason = registro.get("reason", "")
    if contenido and registro.get("sha256"):
        try:
            stored_path, _ = almacen.guardar_original(
                config.uuid,
                registro["sha256"],
                registro.get("filename") or registro.get("member_path", ""),
                contenido,
            )
        except OSError as exc:
            logger.error("maildigester.exportacion_fallo", exc_info=True)
            reason = f"{reason} | no se pudo exportar a disco: {exc}"[:300]

    clave = {
        "mailbox_config": config,
        "message_uid": registro.get("message_uid"),
        "attachment_index": registro["attachment_index"],
        "member_path": registro.get("member_path", "")[:500],
    }
    campos = {
        "run": run,
        "message_id_header": (registro.get("message_id_header") or "")[:255],
        "received_at": _fecha(registro.get("fecha_recepcion")),
        "asunto": (registro.get("asunto") or "")[:500],
        "remitente": (registro.get("remitente") or "")[:255],
        "filename": (registro.get("filename") or "")[:255],
        "content_type": (registro.get("content_type") or "")[:150],
        "size_bytes": registro.get("size_bytes") or 0,
        "sha256": registro.get("sha256") or "",
        "outcome": registro["outcome"],
        "reason": reason[:300],
        "documents_found": registro.get("documents_found") or 0,
        "scan_version": VERSION_ESCANEO,
    }
    if stored_path:
        campos["stored_path"] = stored_path

    existente = MailAttachmentRecord.objects.filter(**clave).first()
    if existente is None:
        return MailAttachmentRecord.objects.create(**clave, **campos)
    for k, v in campos.items():
        setattr(existente, k, v)
    existente.times_seen += 1
    existente.save()
    return existente


def vincular_candidato(config, registro: dict, candidato) -> None:
    """Enlaza el registro del archivo con el candidato (factura de la bandeja) que produjo."""
    MailAttachmentRecord.objects.filter(
        mailbox_config=config,
        message_uid=registro.get("message_uid"),
        attachment_index=registro["attachment_index"],
        member_path=registro.get("member_path", ""),
    ).update(candidate=candidato)


def uids_ya_escaneados(config, uids: list[int]) -> set[int]:
    """UIDs de `uids` que este buzon ya escaneo COMPLETOS con la version actual del motor."""
    if not uids:
        return set()
    return set(
        MailMessageScan.objects.filter(
            mailbox_config=config,
            message_uid__in=uids,
            complete=True,
            scan_version=VERSION_ESCANEO,
        ).values_list("message_uid", flat=True)
    )


def registrar_correo(
    config, run, uid: int, primer_registro: dict, *, complete: bool, files: int, errors: int
):
    """Memoria de escaneo de un correo. Solo `complete` si no hubo errores ni se corto por el tope del lote."""
    campos = {
        "message_id_header": (primer_registro.get("message_id_header") or "")[:255],
        "received_at": _fecha(primer_registro.get("fecha_recepcion")),
        "asunto": (primer_registro.get("asunto") or "")[:500],
        "remitente": (primer_registro.get("remitente") or "")[:255],
        "run": run,
        "complete": complete and errors == 0,
        "files_count": files,
        "errors_count": errors,
        "scan_version": VERSION_ESCANEO,
        "scanned_at": timezone.now(),
    }
    existente = MailMessageScan.objects.filter(mailbox_config=config, message_uid=uid).first()
    if existente is None:
        return MailMessageScan.objects.create(mailbox_config=config, message_uid=uid, **campos)
    for k, v in campos.items():
        setattr(existente, k, v)
    existente.times_scanned += 1
    existente.save()
    return existente


def resumen_memoria(config) -> dict:
    """Historial de un buzon: que correos y archivos ha recorrido el escaneo y que paso con cada uno."""
    escaneos = MailMessageScan.objects.filter(mailbox_config=config)
    resumen = escaneos.aggregate(
        total=Count("id"),
        primer_escaneo=Min("scanned_at"),
        ultimo_escaneo=Max("scanned_at"),
        uid_maximo=Max("message_uid"),
        correo_mas_antiguo=Min("received_at"),
        correo_mas_reciente=Max("received_at"),
    )
    resumen["completos"] = escaneos.filter(complete=True).count()
    resumen["parciales"] = resumen["total"] - resumen["completos"]

    archivos = MailAttachmentRecord.objects.filter(mailbox_config=config)
    por_resultado = dict(
        archivos.values_list("outcome").annotate(n=Count("id")).order_by("outcome")
    )
    return {
        "buzon": {"uuid": str(config.uuid), "nombre": config.nombre, "email": config.email_address},
        "correos": resumen,
        "archivos": {
            "total": sum(por_resultado.values()),
            "por_resultado": por_resultado,
            "exportados": archivos.exclude(stored_path="").count(),
            "huellas_distintas": archivos.exclude(sha256="").values("sha256").distinct().count(),
        },
        "ultimas_ejecuciones": [
            {
                "uuid": str(r.uuid),
                "estado": r.status,
                "inicio": r.started_at,
                "fin": r.finished_at,
                "conteos": r.counts,
            }
            for r in MailIngestionRun.objects.filter(mailbox_config=config).order_by("-started_at")[
                :10
            ]
        ],
    }
