"""
Revision humana de las propuestas de correlacion (Plan del Agente de Correlacion, Fase 4).

Una persona (OPERADOR/ADMIN) confirma, rechaza o revierte cada propuesta, siempre con actor y motivo, y cada
accion deja un `CorrelacionEvento` inmutable. Confirmar vincula el soporte del correo con el movimiento del
extracto por el servicio de Bancos existente (`SoportesPagoCorreoService.vincular`); NO crea pagos, no aplica a
facturas ni cambia saldos (eso es la Fase 5).

Reglas:
- Solo se confirma o rechaza una propuesta abierta (PROPUESTA); solo se revierte una CONFIRMADA (409 si no).
- Un soporte no respalda mas valor que el disponible del movimiento: |valor| menos lo ya aplicado y menos lo
  que cubren los otros soportes vinculados a ese mismo movimiento.
- Un soporte vinculado a OTRO movimiento no se mueve en silencio: hay que desvincularlo primero.
- Revertir no borra nada: desvincula el soporte (si lo vinculo esta propuesta) y devuelve la propuesta a la
  bandeja. No se revierte si el movimiento ya tiene aplicaciones (se reversan antes en Bancos).
"""

from __future__ import annotations

from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError

from apps.bancos.models import (
    CorrelacionEvento,
    CorrelacionPropuesta,
    MovimientoBancarioAplicacion,
    SoportePagoCorreo,
    TransaccionBancaria,
)

CERO = Decimal("0.00")
MOTIVO_MINIMO = 5


class EstadoNoPermitido(APIException):
    status_code = 409
    default_detail = "La propuesta no esta en un estado que permita esta accion."
    default_code = "estado_no_permitido"


def _cop(valor: Decimal) -> str:
    return "$" + f"{round(valor):,}".replace(",", ".")


def valor_del_soporte(soporte: SoportePagoCorreo, tx: TransaccionBancaria) -> Decimal:
    """Lo que el soporte dice que se pago: su monto, o la suma de su detalle; sin ninguno, todo el movimiento."""
    if soporte.monto is not None:
        return abs(soporte.monto)
    valores = [Decimal(d["valor"]) for d in soporte.detalle_facturas or [] if d.get("valor")]
    return sum(valores, CERO) if valores else abs(tx.valor)


def disponible_del_movimiento(tx: TransaccionBancaria, excluir_soporte=None) -> Decimal:
    """|valor| del movimiento menos lo aplicado y menos lo que cubren los demas soportes vinculados."""
    aplicado = sum(
        (
            a.monto_aplicado
            for a in MovimientoBancarioAplicacion.objects.filter(transaccion=tx).only(
                "monto_aplicado"
            )
        ),
        CERO,
    )
    otros = SoportePagoCorreo.objects.filter(transaccion=tx)
    if excluir_soporte is not None:
        otros = otros.exclude(pk=excluir_soporte.pk)
    cubierto = sum((valor_del_soporte(s, tx) for s in otros), CERO)
    return abs(tx.valor) - aplicado - cubierto


class CorrelacionRevisionService:
    @staticmethod
    def _bloquear(
        propuesta: CorrelacionPropuesta,
    ) -> tuple[CorrelacionPropuesta, TransaccionBancaria]:
        p = CorrelacionPropuesta.objects.select_for_update().get(pk=propuesta.pk)
        tx = TransaccionBancaria.objects.select_for_update().get(pk=p.transaccion_id)
        return p, tx

    @staticmethod
    def _cerrar(p, perfil, accion, estado, motivo, detalle) -> CorrelacionPropuesta:
        anterior = p.estado
        p.estado = estado
        p.motivo_estado = motivo
        p.revisado_por = perfil
        p.revisado_en = timezone.now()
        p.save(
            update_fields=["estado", "motivo_estado", "revisado_por", "revisado_en", "updated_at"]
        )
        CorrelacionEvento.objects.create(
            propuesta=p,
            actor=perfil,
            accion=accion,
            estado_anterior=anterior,
            estado_posterior=estado,
            motivo=motivo,
            detalle=detalle,
        )
        return p

    @staticmethod
    def _motivo(motivo: str, obligatorio: bool) -> str:
        motivo = (motivo or "").strip()
        if obligatorio and len(motivo) < MOTIVO_MINIMO:
            raise ValidationError({"motivo": "Escriba el motivo (al menos 5 caracteres)."})
        return motivo

    @classmethod
    def confirmar(cls, propuesta, perfil, motivo: str = "") -> CorrelacionPropuesta:
        motivo = cls._motivo(motivo, obligatorio=False)
        try:
            with transaction.atomic():
                p, tx = cls._bloquear(propuesta)
                if p.estado != CorrelacionPropuesta.Estado.PROPUESTA:
                    raise EstadoNoPermitido(
                        f"La propuesta esta {p.get_estado_display().lower()}: solo se confirma una abierta."
                    )
                detalle = {"valor_movimiento": f"{tx.valor:.2f}"}
                soporte = (
                    SoportePagoCorreo.objects.select_for_update().get(pk=p.soporte_id)
                    if p.soporte_id
                    else None
                )
                if soporte is None and p.resultado != "CLARO_POR_EXTRACTO":
                    raise ValidationError(
                        {
                            "soporte": (
                                "Esta propuesta no tiene un soporte del correo que vincular. "
                                "Rechacela o resuelva el movimiento en «Emparejar con clientes»."
                            )
                        }
                    )
                disponible = disponible_del_movimiento(tx, excluir_soporte=soporte)
                if soporte is not None:
                    if soporte.transaccion_id and soporte.transaccion_id != tx.id:
                        otro = soporte.transaccion
                        raise ValidationError(
                            {
                                "soporte": (
                                    f"El soporte ya esta vinculado a otro movimiento ({otro.fecha:%d/%m/%Y} "
                                    f"por {_cop(otro.valor)}). Desvinculelo primero."
                                )
                            }
                        )
                    valor = valor_del_soporte(soporte, tx)
                    if valor > disponible:
                        raise ValidationError(
                            {
                                "soporte": (
                                    f"El soporte cubre {_cop(valor)} y al movimiento solo le quedan "
                                    f"{_cop(disponible)} disponibles (ya hay aplicaciones u otros soportes)."
                                )
                            }
                        )
                    ya_vinculado = soporte.transaccion_id == tx.id
                    if not ya_vinculado:
                        from apps.bancos.services.soportes_correo_service import (
                            SoportesPagoCorreoService,
                        )

                        SoportesPagoCorreoService.vincular(soporte, tx.uuid)
                    detalle.update(
                        soporte=str(soporte.uuid),
                        valor_soporte=f"{valor:.2f}",
                        soporte_vinculado_por_esta_confirmacion=not ya_vinculado,
                    )
                asignado = sum((Decimal(a["monto"]) for a in p.asignaciones or []), CERO)
                if asignado > disponible:
                    raise ValidationError(
                        {
                            "asignaciones": (
                                f"Las facturas propuestas suman {_cop(asignado)} y el movimiento solo tiene "
                                f"{_cop(disponible)} disponibles."
                            )
                        }
                    )
                detalle["disponible_antes"] = f"{disponible:.2f}"
                return cls._cerrar(
                    p,
                    perfil,
                    CorrelacionEvento.Accion.CONFIRMAR,
                    CorrelacionPropuesta.Estado.CONFIRMADA,
                    motivo,
                    detalle,
                )
        except (
            IntegrityError
        ) as exc:  # uq_correlacion_soporte_confirmado: otra persona ganó la carrera
            raise EstadoNoPermitido("Ese soporte ya respalda otra propuesta confirmada.") from exc

    @classmethod
    def rechazar(cls, propuesta, perfil, motivo: str) -> CorrelacionPropuesta:
        motivo = cls._motivo(motivo, obligatorio=True)
        with transaction.atomic():
            p, _tx = cls._bloquear(propuesta)
            if p.estado != CorrelacionPropuesta.Estado.PROPUESTA:
                raise EstadoNoPermitido(
                    f"La propuesta esta {p.get_estado_display().lower()}: solo se rechaza una abierta."
                )
            return cls._cerrar(
                p,
                perfil,
                CorrelacionEvento.Accion.RECHAZAR,
                CorrelacionPropuesta.Estado.RECHAZADA,
                motivo,
                {},
            )

    @classmethod
    def revertir(cls, propuesta, perfil, motivo: str) -> CorrelacionPropuesta:
        """Deshace una confirmacion sin borrar nada: desvincula el soporte y la devuelve a la bandeja."""
        motivo = cls._motivo(motivo, obligatorio=True)
        with transaction.atomic():
            p, tx = cls._bloquear(propuesta)
            if p.estado != CorrelacionPropuesta.Estado.CONFIRMADA:
                raise EstadoNoPermitido("Solo se revierte una propuesta confirmada.")
            if MovimientoBancarioAplicacion.objects.filter(transaccion=tx).exists():
                raise ValidationError(
                    {
                        "transaccion": (
                            "El movimiento ya tiene aplicaciones en Bancos: reverse esas aplicaciones "
                            "antes de revertir la confirmacion."
                        )
                    }
                )
            detalle = {}
            confirmacion = p.eventos.filter(accion=CorrelacionEvento.Accion.CONFIRMAR).last()
            vinculo_propio = bool(
                confirmacion
                and (confirmacion.detalle or {}).get("soporte_vinculado_por_esta_confirmacion")
            )
            if p.soporte_id and vinculo_propio:
                soporte = SoportePagoCorreo.objects.select_for_update().get(pk=p.soporte_id)
                if soporte.transaccion_id == tx.id:
                    soporte.transaccion = None
                    soporte.estado = SoportePagoCorreo.Estado.PENDIENTE
                    soporte.save(update_fields=["transaccion", "estado", "updated_at"])
                    detalle["soporte_desvinculado"] = str(soporte.uuid)
            # Fase 5: si ya se habia aplicado a Cartera, sus aplicaciones se reversaron en Bancos (arriba se
            # exige que no quede ninguna): la propuesta vuelve a quedar sin aplicar.
            if p.estado_aplicacion != CorrelacionPropuesta.EstadoAplicacion.SIN_APLICAR:
                detalle["estado_aplicacion_anterior"] = p.estado_aplicacion
                p.estado_aplicacion = CorrelacionPropuesta.EstadoAplicacion.SIN_APLICAR
                p.save(update_fields=["estado_aplicacion", "updated_at"])
            return cls._cerrar(
                p,
                perfil,
                CorrelacionEvento.Accion.REVERTIR,
                CorrelacionPropuesta.Estado.PROPUESTA,
                motivo,
                detalle,
            )
