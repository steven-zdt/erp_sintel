"""
Persistencia idempotente de las propuestas del motor de correlacion (Plan del Agente de Correlacion, Fase 3).

Corre el motor (extracto primero) y guarda una propuesta por abono de cobro sin aplicar. No crea pagos, no
aplica nada, no cambia saldos ni marca conciliado: es la bandeja que luego revisa una persona (Fase 4).

- Idempotente: una huella de la evidencia identifica la propuesta; reejecutar con la misma evidencia no crea
  nada nuevo (solo actualiza `vista_en`). Si la evidencia cambia, la propuesta abierta pasa a OBSOLETA y nace
  otra. Lo RECHAZADO o CONFIRMADO con la misma evidencia no se vuelve a proponer.
- Un solo lote a la vez: bloqueo consultivo de PostgreSQL dentro de la transaccion (si otro lote corre,
  responde 409 en vez de esperar o duplicar).
- Lo que deja de estar pendiente (el movimiento ya se aplico o ya no es un cobro) cierra su propuesta abierta
  como OBSOLETA con el motivo.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from decimal import Decimal

from django.db import connection, transaction
from django.utils import timezone
from rest_framework.exceptions import APIException

from apps.bancos.models import (
    CorrelacionLote,
    CorrelacionPropuesta,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.correlacion_pagos_service import (
    CorrelacionExtractoPrimeroService,
    ReglasCorrelacion,
)

# Clave del bloqueo consultivo de PostgreSQL para los lotes de correlacion (constante arbitraria y fija).
_CLAVE_BLOQUEO = 74_210_011


class LoteEnCurso(APIException):
    status_code = 409
    default_detail = "Ya hay un lote de correlacion en curso; intente de nuevo cuando termine."
    default_code = "lote_en_curso"


def huella_de(fila: dict, reglas_version: str) -> str:
    """Resumen estable de la evidencia de una fila del motor (lo que, si cambia, merece otra propuesta)."""
    soporte = fila.get("soporte") or {}
    lectura = fila.get("lectura_con_soporte") or fila.get("lectura_extracto") or {}
    validacion = fila.get("validacion_correo") or {}
    base = {
        "tx": fila["movimiento"]["uuid"],
        "valor": fila["movimiento"]["valor"],
        "soporte": soporte.get("uuid"),
        "resultado": fila["estado"],
        "cliente": (lectura.get("cliente") or {}).get("uuid"),
        "asignaciones": sorted(
            (a.get("factura_uuid"), a.get("monto")) for a in lectura.get("asignaciones") or []
        ),
        "validacion": validacion.get("resultado"),
        "diferencia": validacion.get("diferencia_con_movimiento"),
        "reglas": reglas_version,
    }
    return hashlib.sha256(json.dumps(base, sort_keys=True, default=str).encode()).hexdigest()


def _datos_de(fila: dict) -> dict:
    lectura = fila.get("lectura_con_soporte") or fila.get("lectura_extracto") or {}
    validacion = fila.get("validacion_correo") or {}
    diferencia = validacion.get("diferencia_con_movimiento")
    return {
        "resultado": fila["estado"],
        "motivo_buzon": fila.get("motivo_buzon") or "",
        "banda": (fila.get("soporte") or {}).get("banda", ""),
        "cliente_uuid": (lectura.get("cliente") or {}).get("uuid"),
        "valor_movimiento": Decimal(fila["movimiento"]["valor"]),
        "diferencia_valor": Decimal(diferencia) if diferencia is not None else None,
        "asignaciones": lectura.get("asignaciones") or [],
        "observacion": fila.get("observacion") or "",
        "evidencia": fila,
    }


class CorrelacionPropuestasService:
    @classmethod
    def proponer(cls, desde=None, hasta=None, cuenta_uuid=None, perfil=None, origen="MANUAL"):
        """Corre el motor y actualiza la bandeja de propuestas. Devuelve el lote con su resumen."""
        reglas = replace(ReglasCorrelacion(), max_filas_por_lista=10**9)
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute("SELECT pg_try_advisory_xact_lock(%s)", [_CLAVE_BLOQUEO])
                if not cur.fetchone()[0]:
                    raise LoteEnCurso()
            lote = CorrelacionLote.objects.create(
                origen=origen,
                iniciado_por=perfil,
                reglas_version=reglas.version,
                filtros={
                    "desde": desde.isoformat() if desde else None,
                    "hasta": hasta.isoformat() if hasta else None,
                    "cuenta": str(cuenta_uuid) if cuenta_uuid else None,
                },
            )
            reporte = CorrelacionExtractoPrimeroService.simular(desde, hasta, cuenta_uuid, reglas)
            resumen = cls._registrar(lote, reporte, reglas.version, desde, hasta, cuenta_uuid)
            lote.estado = CorrelacionLote.Estado.TERMINADO
            lote.resumen = resumen
            lote.terminado_en = timezone.now()
            lote.save(update_fields=["estado", "resumen", "terminado_en", "updated_at"])
        return lote

    @staticmethod
    def _rechazada_con_misma_evidencia(tx, fila: dict) -> bool:
        """La huella SIN version de reglas de la fila coincide con la de una propuesta RECHAZADA del movimiento."""
        actual = huella_de(fila, "")
        return any(
            p.evidencia and huella_de(p.evidencia, "") == actual
            for p in CorrelacionPropuesta.objects.filter(
                transaccion=tx, estado=CorrelacionPropuesta.Estado.RECHAZADA
            ).only("evidencia")
        )

    @classmethod
    def _registrar(cls, lote, reporte, version, desde, hasta, cuenta_uuid) -> dict:
        ahora = timezone.now()
        filas = reporte["movimientos"]
        tx_por_uuid = {
            str(t.uuid): t
            for t in TransaccionBancaria.objects.filter(
                uuid__in=[f["movimiento"]["uuid"] for f in filas]
            )
        }
        soportes = {
            str(s.uuid): s
            for s in SoportePagoCorreo.objects.filter(
                uuid__in=[f["soporte"]["uuid"] for f in filas if f.get("soporte")]
            )
        }
        resumen = {
            "abonos_evaluados": len(filas),
            "creadas": 0,
            "sin_cambio": 0,
            "ya_revisadas": 0,
            "obsoletas": 0,
            "por_resultado": {},
        }
        vistos = set()
        for fila in filas:
            tx = tx_por_uuid[fila["movimiento"]["uuid"]]
            vistos.add(tx.id)
            resumen["por_resultado"][fila["estado"]] = (
                resumen["por_resultado"].get(fila["estado"], 0) + 1
            )
            huella = huella_de(fila, version)
            existente = CorrelacionPropuesta.objects.filter(transaccion=tx, huella=huella).first()
            confirmada = CorrelacionPropuesta.objects.filter(
                transaccion=tx, estado=CorrelacionPropuesta.Estado.CONFIRMADA
            ).exclude(pk=getattr(existente, "pk", None))
            if confirmada.exists():
                # ya confirmada por una persona: el motor no la reemplaza ni reabre otra (la aplicacion va aparte)
                if existente is not None:
                    existente.vista_en = ahora
                    existente.save(update_fields=["vista_en", "updated_at"])
                resumen["ya_revisadas"] += 1
                continue
            if existente is not None and existente.estado == CorrelacionPropuesta.Estado.OBSOLETA:
                # la evidencia volvio a ser la de una propuesta ya cerrada: se reabre esa misma
                resumen["obsoletas"] += (
                    CorrelacionPropuesta.objects.filter(
                        transaccion=tx, estado=CorrelacionPropuesta.Estado.PROPUESTA
                    )
                    .exclude(pk=existente.pk)
                    .update(
                        estado=CorrelacionPropuesta.Estado.OBSOLETA,
                        motivo_estado="La evidencia volvio a la de una propuesta anterior.",
                        updated_at=ahora,
                    )
                )
                existente.estado = CorrelacionPropuesta.Estado.PROPUESTA
                existente.motivo_estado = "Reabierta: la evidencia volvio a ser la misma."
                existente.vista_en = ahora
                existente.lote = lote
                existente.save(
                    update_fields=["estado", "motivo_estado", "vista_en", "lote", "updated_at"]
                )
                resumen["creadas"] += 1
                continue
            if existente is not None:
                existente.vista_en = ahora
                existente.lote = lote
                existente.save(update_fields=["vista_en", "lote", "updated_at"])
                if existente.estado == CorrelacionPropuesta.Estado.PROPUESTA:
                    resumen["sin_cambio"] += 1
                else:
                    resumen["ya_revisadas"] += 1
                continue
            if cls._rechazada_con_misma_evidencia(tx, fila):
                # Una persona ya rechazo esta misma evidencia (con otra version de reglas): un cambio de
                # version no la reabre. Solo una evidencia distinta merece otra propuesta.
                resumen["ya_revisadas"] += 1
                continue
            abiertas = CorrelacionPropuesta.objects.filter(
                transaccion=tx, estado=CorrelacionPropuesta.Estado.PROPUESTA
            )
            resumen["obsoletas"] += abiertas.update(
                estado=CorrelacionPropuesta.Estado.OBSOLETA,
                motivo_estado="La evidencia cambio: el motor genero otra propuesta.",
                updated_at=ahora,
            )
            soporte = soportes.get((fila.get("soporte") or {}).get("uuid"))
            CorrelacionPropuesta.objects.create(
                lote=lote,
                transaccion=tx,
                soporte=soporte,
                reglas_version=version,
                huella=huella,
                vista_en=ahora,
                **_datos_de(fila),
            )
            resumen["creadas"] += 1

        # Lo que ya no esta pendiente dentro del alcance de este lote cierra su propuesta abierta.
        abiertas = CorrelacionPropuesta.objects.filter(
            estado=CorrelacionPropuesta.Estado.PROPUESTA
        ).exclude(transaccion_id__in=vistos)
        if desde:
            abiertas = abiertas.filter(transaccion__fecha__gte=desde)
        if hasta:
            abiertas = abiertas.filter(transaccion__fecha__lte=hasta)
        if cuenta_uuid:
            abiertas = abiertas.filter(transaccion__extracto__cuenta__uuid=cuenta_uuid)
        resumen["obsoletas"] += abiertas.update(
            estado=CorrelacionPropuesta.Estado.OBSOLETA,
            motivo_estado="El movimiento ya no esta pendiente (se aplico o dejo de ser un cobro).",
            updated_at=ahora,
        )
        return resumen
