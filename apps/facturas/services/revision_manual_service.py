"""
Revision manual de facturas con fecha de emision no confiable (PLAN_ACCION_PARSEO, Fases 3 y 4).

Reglas: la fecha de emision SOLO sale del documento. Si falta o no se puede leer, el XML queda en esta bandeja
(sin Factura ni derivados) y solo se libera con una correccion soportada: fuente + referencia verificable +
motivo, con el valor extraido conservado y el historial de cada intento. Nunca se usa la fecha del correo, la de
carga, el vencimiento ni la de hoy.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import date, datetime
from typing import Any

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from apps.facturas.models import FacturaRevisionManual

logger = logging.getLogger(__name__)

MOTIVOS_FECHA = {m.value for m in FacturaRevisionManual.Motivo}
FUENTES = (
    "REPRESENTACION_GRAFICA",  # PDF/representacion grafica de la factura
    "CORREO_PROVEEDOR",  # confirmacion escrita del emisor
    "CONSULTA_DIAN",  # consulta del documento en la DIAN por CUFE
    "OTRO",
)
MIN_TEXTO = 10


def es_error_de_fecha(payload: dict | None) -> str | None:
    """Devuelve el codigo de motivo si el rechazo de un documento es por su fecha de emision."""
    if not payload:
        return None
    err = payload.get("error")
    if err in MOTIVOS_FECHA:
        return err
    if "fecha_emision" in (payload.get("missing_fields") or []):
        dto = payload.get("dto") or {}
        return "fecha_emision_invalida" if dto.get("fecha_emision") else "fecha_emision_ausente"
    return None


def _evento(rev, accion: str, perfil, detalle: dict | None = None) -> None:
    rev.historial = [
        *(rev.historial or []),
        {
            "at": timezone.now().isoformat(),
            "accion": accion,
            "por": (perfil.user.email if perfil is not None else "sistema"),
            "detalle": detalle or {},
        },
    ]


class RevisionManualFacturaService:
    @staticmethod
    def registrar(
        *,
        xml_text: str,
        motivo: str,
        origen: str,
        dto: dict | None = None,
        nombre_archivo: str = "",
        procedencia: dict | None = None,
    ) -> FacturaRevisionManual:
        """Deja el XML en la bandeja (idempotente por sha256: un reintento suma un intento, no un duplicado)."""
        if motivo not in MOTIVOS_FECHA:
            raise ValueError(f"motivo no soportado: {motivo}")
        sha = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()
        dto = dto or {}
        valor = str(dto.get("fecha_emision") or "")[:120]
        ident = dto.get("identificadores") or {}
        rev, creada = FacturaRevisionManual.objects.get_or_create(
            sha256=sha,
            defaults={
                "origen": origen,
                "nombre_archivo": nombre_archivo[:255],
                "procedencia": procedencia or {},
                "motivo": motivo,
                "valor_extraido": valor,
                "numero": str(dto.get("numero") or "")[:60],
                "cufe": str(ident.get("cufe") or dto.get("cufe") or "")[:200],
                "emisor_nit": str((dto.get("emisor") or {}).get("nit") or "")[:30],
                "xml_text": xml_text,
                "dto": dto,
                "historial": [
                    {
                        "at": timezone.now().isoformat(),
                        "accion": "REGISTRADA",
                        "por": "sistema",
                        "detalle": {"motivo": motivo, "valor_extraido": valor, "origen": origen},
                    }
                ],
            },
        )
        if not creada and rev.estado == FacturaRevisionManual.Estado.PENDIENTE:
            rev.intentos += 1
            rev.motivo = motivo
            rev.valor_extraido = valor
            _evento(rev, "REINTENTO", None, {"motivo": motivo, "valor_extraido": valor})
            rev.save(
                update_fields=["intentos", "motivo", "valor_extraido", "historial", "updated_at"]
            )
        return rev

    @staticmethod
    def _fecha_confirmada(valor: Any) -> datetime:
        if isinstance(valor, datetime):
            dt = valor
        elif isinstance(valor, date):
            dt = datetime.combine(valor, datetime.min.time())
        else:
            texto = str(valor or "").strip()
            dt = None
            try:
                dt = parse_datetime(texto)
                if dt is None:
                    d = parse_date(texto)
                    dt = datetime.combine(d, datetime.min.time()) if d else None
            except ValueError:
                dt = None
            if dt is None:
                raise ValueError("La fecha confirmada no es valida (use AAAA-MM-DD).")
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt)
        if dt.date() > timezone.localdate():
            raise ValueError("La fecha de emision confirmada no puede ser futura.")
        if dt.year < 2000:
            raise ValueError("La fecha de emision confirmada no es plausible.")
        return dt

    @classmethod
    @transaction.atomic
    def corregir(
        cls,
        rev: FacturaRevisionManual,
        *,
        fecha,
        fuente: str,
        referencia: str,
        motivo: str,
        perfil,
    ) -> tuple[dict[str, Any], int]:
        from apps.facturas.services.business_service import FacturaBusinessService

        rev = FacturaRevisionManual.objects.select_for_update().get(pk=rev.pk)
        if rev.estado != FacturaRevisionManual.Estado.PENDIENTE:
            return {
                "error": "estado_no_permitido",
                "message": f"La revision esta {rev.estado}.",
            }, 409
        errores = {}
        if fuente not in FUENTES:
            errores["fuente_soporte"] = f"Use una de: {', '.join(FUENTES)}."
        if len((referencia or "").strip()) < MIN_TEXTO:
            errores["referencia_soporte"] = (
                "Indique la referencia verificable del soporte (min. 10 caracteres)."
            )
        if len((motivo or "").strip()) < MIN_TEXTO:
            errores["motivo"] = "Indique el motivo de la correccion (min. 10 caracteres)."
        try:
            dt = cls._fecha_confirmada(fecha)
        except ValueError as exc:
            errores["fecha_emision"] = str(exc)
            dt = None
        if errores:
            return {
                "error": "correccion_sin_soporte",
                "message": "Falta soporte.",
                "errores": errores,
            }, 422

        dto = {**(rev.dto or {}), "fecha_emision": dt.isoformat()}
        payload, code = FacturaBusinessService.guardar_desde_dto(
            dto, xml_text=rev.xml_text, file_bytes=rev.xml_text.encode("utf-8")
        )
        if code not in (200, 201):
            _evento(
                rev,
                "CORRECCION_RECHAZADA",
                perfil,
                {"codigo": code, "respuesta": str(payload)[:300]},
            )
            rev.intentos += 1
            rev.save(update_fields=["historial", "intentos", "updated_at"])
            return payload, code

        from apps.facturas.models import Factura

        factura = Factura.objects.filter(uuid=payload.get("uuid")).first()
        rev.estado = FacturaRevisionManual.Estado.CORREGIDA
        rev.fecha_confirmada = dt
        rev.fuente_soporte = fuente
        rev.referencia_soporte = referencia.strip()
        rev.motivo_correccion = motivo.strip()
        rev.resuelto_por = perfil
        rev.resuelto_at = timezone.now()
        rev.factura = factura
        _evento(
            rev,
            "CORREGIDA",
            perfil,
            {
                "valor_extraido": rev.valor_extraido,
                "fecha_confirmada": dt.isoformat(),
                "fuente": fuente,
            },
        )
        rev.save()
        cls._cerrar_candidato(rev, factura, perfil)
        return payload, code

    @staticmethod
    def _cerrar_candidato(rev, factura, perfil) -> None:
        """Si vino del buzon, su candidato pasa a IMPORTED (la huella se conserva)."""
        from apps.facturas.models import MailIngestionCandidate

        St = MailIngestionCandidate.Status
        cand = MailIngestionCandidate.objects.filter(sha256=rev.sha256).first()
        if cand is not None and cand.status not in (St.IMPORTED, St.ALREADY_IMPORTED):
            cand.status = St.IMPORTED
            cand.factura = factura
            cand.acted_by = perfil
            cand.acted_at = timezone.now()
            cand.save(update_fields=["status", "factura", "acted_by", "acted_at", "updated_at"])

    @staticmethod
    @transaction.atomic
    def descartar(rev: FacturaRevisionManual, *, motivo: str, perfil) -> FacturaRevisionManual:
        rev = FacturaRevisionManual.objects.select_for_update().get(pk=rev.pk)
        if rev.estado != FacturaRevisionManual.Estado.PENDIENTE:
            raise ValueError(f"La revision esta {rev.estado}.")
        if len((motivo or "").strip()) < MIN_TEXTO:
            raise ValueError("Indique el motivo (min. 10 caracteres).")
        rev.estado = FacturaRevisionManual.Estado.DESCARTADA
        rev.motivo_correccion = motivo.strip()
        rev.resuelto_por = perfil
        rev.resuelto_at = timezone.now()
        _evento(rev, "DESCARTADA", perfil, {"motivo": motivo.strip()})
        rev.save()
        return rev


def registrar_si_fecha_dudosa(campos: dict, *, xml_text: str, nombre: str = "", procedencia=None):
    """Hook del buzon: un candidato evaluado con fecha ausente/invalida tambien queda en la bandeja."""
    msg = str(campos.get("validation_message") or "")
    motivo = next((m for m in MOTIVOS_FECHA if msg.startswith(m + ":")), None)
    if not motivo or not xml_text:
        return None
    try:
        return RevisionManualFacturaService.registrar(
            xml_text=xml_text,
            motivo=motivo,
            origen="CORREO",
            dto=campos.get("dto") or {},
            nombre_archivo=nombre,
            procedencia=procedencia,
        )
    except Exception:
        logger.exception("no se pudo registrar la revision manual del candidato")
        return None
