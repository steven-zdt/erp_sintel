"""
Propuestas de correccion nacidas de la conciliacion DIAN y su aprobacion (conector DIAN, Fase 4).

Este servicio SOLO registra y resuelve decisiones: aprobar una propuesta NO modifica facturas, terceros ni asientos
(eso es la Fase 5). Reglas:

- Solo se propone sobre lineas POR_REVISAR o CONFLICTO, y a lo sumo una propuesta viva por linea.
- Los valores propuestos los deriva el servicio de lo que dice la fuente (nunca los inventa el cliente).
- Politica de aprobacion vigente: lo que crea un ADMIN queda aprobado solo; lo que crea un OPERADOR lo aprueba un ADMIN.
- Aprobar revalida con bloqueo de fila y compara el hash de la factura: si cambio desde la propuesta, no se aprueba.
- Cada paso deja un evento (actor, accion, estado anterior y posterior).
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.facturas.models import (
    ConciliacionDianLinea,
    Factura,
    PropuestaCorreccion,
    PropuestaCorreccionEvento,
)

logger = logging.getLogger("facturas.propuesta_dian")

T = PropuestaCorreccion.Tipo
S = PropuestaCorreccion.Estado
# Campos de la fuente que una propuesta puede llevar a la factura (los que la conciliacion compara).
CAMPOS_CORREGIBLES = ("fecha", "total", "emisor_nit", "receptor_nit")
LINEAS_PROPONIBLES = (
    ConciliacionDianLinea.Estado.POR_REVISAR,
    ConciliacionDianLinea.Estado.CONFLICTO,
)


def hash_factura(factura: Factura | None) -> str:
    """Huella de la factura tal como esta hoy; vacia si la propuesta no cae sobre una factura."""
    if factura is None:
        return ""
    fecha = (
        timezone.localtime(factura.fecha_emision).date().isoformat()
        if factura.fecha_emision
        else None
    )
    base = {
        "numero": factura.numero,
        "fecha": fecha,
        "total": str(factura.total),
        "subtotal": str(factura.subtotal),
        "impuestos": str(factura.impuestos),
        "emisor_nit": factura.emisor_nit,
        "receptor_nit": factura.receptor_nit,
        "cufe": factura.cufe,
        "estado": factura.estado,
        "actualizada": factura.updated_at.isoformat() if factura.updated_at else None,
    }
    return hashlib.sha256(json.dumps(base, sort_keys=True).encode()).hexdigest()


def _es_admin(user) -> bool:
    return getattr(user, "rol", None) == "ADMIN"


def _evento(propuesta, actor, accion, anterior, detalle="") -> None:
    PropuestaCorreccionEvento.objects.create(
        propuesta=propuesta,
        actor=actor,
        accion=accion,
        estado_anterior=anterior,
        estado_posterior=propuesta.estado,
        detalle=detalle,
    )


class PropuestaDianService:
    # ------------------------------------------------------------------ crear
    @staticmethod
    def crear(linea: ConciliacionDianLinea, *, tipo: str, motivo: str, perfil, user, campos=None):
        motivo = (motivo or "").strip()
        if not motivo:
            raise ValidationError({"motivo": "Explica por que se propone."})
        if tipo not in T.values:
            raise ValidationError({"tipo": "Tipo de propuesta desconocido."})
        if linea.estado not in LINEAS_PROPONIBLES:
            raise ValidationError(
                {"linea": "Solo se propone sobre lineas por revisar o en conflicto."}
            )
        factura = linea.factura
        actuales: dict[str, Any] = {}
        propuestos: dict[str, Any] = {}
        advertencias: list[str] = []

        if tipo == T.CARGAR_XML:
            if factura is not None or linea.fila_id is None:
                raise ValidationError(
                    {
                        "tipo": "Cargar el XML solo aplica a un documento de la fuente que el ERP no tiene."
                    }
                )
            fuente = linea.valores_fuente or {}
            propuestos = {
                k: fuente.get(k) for k in ("numero", "cufe", "emisor_nit", "fecha", "total")
            }
        elif tipo == T.CORREGIR_DATOS:
            if factura is None:
                raise ValidationError(
                    {"tipo": "No hay factura del ERP que corregir en esta linea."}
                )
            propuestos, actuales = PropuestaDianService._cambios(linea, campos)
            if factura.source_system != Factura.SourceSystem.DIAN_LISTADO:
                advertencias.append(
                    "La factura viene de un XML: corregirla puede contradecir el documento electrónico."
                )
            if "total" in propuestos:
                advertencias.append(
                    "Cambiar el total obliga a revisar el asiento contable del documento."
                )
            if linea.contabilidad == ConciliacionDianLinea.Contabilidad.ASIENTO_APROBADO:
                advertencias.append(
                    "El documento tiene el asiento APROBADO: aplicar la correccion exige reversarlo."
                )
        else:  # ACEPTAR_DIFERENCIA
            if factura is None:
                raise ValidationError(
                    {"tipo": "No hay factura del ERP con la que aceptar la diferencia."}
                )
            actuales = {"diferencias": linea.diferencias}

        evidencia = {
            "conciliacion": str(linea.conciliacion.uuid),
            "lote": str(linea.conciliacion.batch.uuid),
            "fila": linea.fila.row_number if linea.fila_id else None,
            "identidad": linea.identidad,
            "regla": linea.regla,
            "valores_fuente": linea.valores_fuente,
            "valores_erp": linea.valores_erp,
            "diferencias": linea.diferencias,
        }
        auto = _es_admin(user)
        try:
            with transaction.atomic():
                propuesta = PropuestaCorreccion.objects.create(
                    linea=linea,
                    tipo=tipo,
                    estado=S.APROBADA if auto else S.PENDIENTE,
                    motivo=motivo,
                    valores_actuales=actuales,
                    valores_propuestos=propuestos,
                    evidencia=evidencia,
                    advertencias=advertencias,
                    hash_documento=hash_factura(factura),
                    creada_por=perfil,
                    resuelta_por=perfil if auto else None,
                    resuelta_en=timezone.now() if auto else None,
                    motivo_resolucion=(
                        "Aprobada al crearla: la propuso un ADMIN (política de aprobación)."
                        if auto
                        else ""
                    ),
                )
                _evento(propuesta, perfil, "CREAR", "", motivo)
                if auto:
                    _evento(propuesta, perfil, "APROBAR", S.PENDIENTE, propuesta.motivo_resolucion)
        except IntegrityError as exc:
            raise ValidationError({"linea": "Esta linea ya tiene una propuesta vigente."}) from exc
        logger.info("propuesta_dian_creada", extra={"propuesta": str(propuesta.uuid), "tipo": tipo})
        return propuesta

    @staticmethod
    def _cambios(linea, campos) -> tuple[dict[str, Any], dict[str, Any]]:
        """Valores que la fuente dice para los campos que difieren; el cliente solo elige cuales."""
        fuente = linea.valores_fuente or {}
        erp = linea.valores_erp or {}
        distintos = [d["campo"] for d in (linea.diferencias or [])]
        mapa = {
            "fecha": "fecha",
            "total": "total",
            "emisor_nit": "emisor_nit",
            "receptor_nit": "receptor_nit",
        }
        elegibles = [c for c in distintos if c in CAMPOS_CORREGIBLES]
        if not elegibles:
            raise ValidationError({"tipo": "La linea no tiene diferencias corregibles."})
        elegidos = list(campos) if campos else elegibles
        ajenos = [c for c in elegidos if c not in elegibles]
        if ajenos:
            raise ValidationError({"campos": f"No se puede corregir: {', '.join(ajenos)}."})
        return (
            {c: fuente.get(mapa[c]) for c in elegidos},
            {c: erp.get(mapa[c]) for c in elegidos},
        )

    # ------------------------------------------------------------------ resolver
    @staticmethod
    def _bloqueada(propuesta: PropuestaCorreccion) -> PropuestaCorreccion:
        return (
            PropuestaCorreccion.objects.select_for_update(of=("self",))
            .select_related("linea__factura")
            .get(pk=propuesta.pk)
        )

    @staticmethod
    def aprobar(propuesta: PropuestaCorreccion, *, perfil, user, nota: str = ""):
        if not _es_admin(user):
            raise PermissionDenied("Solo un ADMIN aprueba propuestas.")
        with transaction.atomic():
            p = PropuestaDianService._bloqueada(propuesta)
            if p.estado != S.PENDIENTE:
                raise ValidationError(
                    {"estado": f"La propuesta ya esta {p.get_estado_display().lower()}."}
                )
            if p.hash_documento != hash_factura(p.linea.factura):
                raise ValidationError(
                    {
                        "documento": "La factura cambio desde que se propuso. Rechaza esta propuesta y "
                        "crea otra con los datos actuales."
                    }
                )
            anterior = p.estado
            p.estado = S.APROBADA
            p.resuelta_por = perfil
            p.resuelta_en = timezone.now()
            p.motivo_resolucion = (nota or "").strip()
            p.save(
                update_fields=[
                    "estado",
                    "resuelta_por",
                    "resuelta_en",
                    "motivo_resolucion",
                    "updated_at",
                ]
            )
            _evento(p, perfil, "APROBAR", anterior, p.motivo_resolucion)
        return p

    @staticmethod
    def rechazar(propuesta: PropuestaCorreccion, *, perfil, user, motivo: str):
        if not _es_admin(user):
            raise PermissionDenied("Solo un ADMIN rechaza propuestas.")
        motivo = (motivo or "").strip()
        if not motivo:
            raise ValidationError({"motivo": "Indica por que se rechaza."})
        with transaction.atomic():
            p = PropuestaDianService._bloqueada(propuesta)
            if p.estado != S.PENDIENTE:
                raise ValidationError(
                    {"estado": f"La propuesta ya esta {p.get_estado_display().lower()}."}
                )
            anterior = p.estado
            p.estado = S.RECHAZADA
            p.resuelta_por = perfil
            p.resuelta_en = timezone.now()
            p.motivo_resolucion = motivo
            p.save(
                update_fields=[
                    "estado",
                    "resuelta_por",
                    "resuelta_en",
                    "motivo_resolucion",
                    "updated_at",
                ]
            )
            _evento(p, perfil, "RECHAZAR", anterior, motivo)
        return p

    @staticmethod
    def cancelar(propuesta: PropuestaCorreccion, *, perfil, user):
        """La cancela quien la creo (o un ADMIN) mientras siga pendiente."""
        with transaction.atomic():
            p = PropuestaDianService._bloqueada(propuesta)
            if not (_es_admin(user) or (perfil is not None and p.creada_por_id == perfil.pk)):
                raise PermissionDenied("Solo quien la creo o un ADMIN puede cancelarla.")
            if p.estado != S.PENDIENTE:
                raise ValidationError(
                    {"estado": f"La propuesta ya esta {p.get_estado_display().lower()}."}
                )
            anterior = p.estado
            p.estado = S.CANCELADA
            p.resuelta_por = perfil
            p.resuelta_en = timezone.now()
            p.save(update_fields=["estado", "resuelta_por", "resuelta_en", "updated_at"])
            _evento(p, perfil, "CANCELAR", anterior)
        return p
