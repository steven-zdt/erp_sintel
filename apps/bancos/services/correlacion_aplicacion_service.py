"""
Aplicacion a Cartera de una propuesta de correlacion confirmada (Plan del Agente de Correlacion, Fase 5).

Contrato Bancos -> Cartera (Bancos es la autoridad del pago, decision del usuario 2026-11-11):
- Solo se aplica una propuesta CONFIRMADA y SIN_APLICAR, y una sola vez (bloqueo de fila de la propuesta y del
  movimiento; reintentar o repetir la peticion responde 409 sin crear nada).
- El reparto es el de la propuesta (`asignaciones`: factura_uuid + monto); se revalida contra el estado ACTUAL:
  cada factura es una venta del mismo cliente de la propuesta, no se repite, y su monto cabe en el saldo de
  Cartera y en lo disponible del movimiento (las validaciones de `crear_aplicacion`, que no se duplican aqui).
- Cada factura se aplica por el camino ya existente de Bancos (`MovimientoBancarioAplicacionCRUDService.
  crear_aplicacion`, que incluye el guard anti doble pago y sincroniza Cartera por `PaymentApplicationService`),
  con la fecha del movimiento como fecha del cobro y el cliente como tercero. Todo en una transaccion: si una
  factura falla su validacion, no queda ninguna aplicacion.
- Si Cartera falla al registrar el abono (best-effort de `PaymentApplicationService`), la aplicacion bancaria
  queda y la diferencia queda como `SincronizacionBancaria` PENDIENTE: la propuesta pasa a
  PENDIENTE_APLICACION y `reintentar` reintenta solo esas sincronizaciones (nunca vuelve a crear aplicaciones,
  asi que no duplica el pago).
- Cada aplicacion guarda la propuesta que la origino (`propuesta_correlacion`): soporte -> movimiento ->
  aplicacion -> PagoCliente quedan rastreables, y el evento APLICAR/REINTENTAR lo deja escrito.
- No crea asientos (Modelo Pull) ni escribe Facturas.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.bancos.models import (
    CorrelacionEvento,
    CorrelacionPropuesta,
    SincronizacionBancaria,
    TransaccionBancaria,
)
from apps.bancos.services.correlacion_revision_service import EstadoNoPermitido

EA = CorrelacionPropuesta.EstadoAplicacion


def _monto(valor) -> Decimal:
    try:
        monto = Decimal(str(valor))
    except InvalidOperation, TypeError, ValueError:
        monto = Decimal("0")
    return monto


class CorrelacionAplicacionService:
    @staticmethod
    def _bloquear(propuesta) -> tuple[CorrelacionPropuesta, TransaccionBancaria]:
        p = CorrelacionPropuesta.objects.select_for_update().get(pk=propuesta.pk)
        tx = TransaccionBancaria.objects.select_for_update().get(pk=p.transaccion_id)
        return p, tx

    @staticmethod
    def _validar_reparto(p: CorrelacionPropuesta) -> list[dict]:
        """Las asignaciones de la propuesta, validadas contra las facturas de hoy."""
        from apps.facturas.models import Factura

        asignaciones = p.asignaciones or []
        if not asignaciones:
            raise ValidationError(
                {
                    "asignaciones": (
                        "La propuesta no reparte el cobro entre facturas de Cartera: no hay nada que aplicar. "
                        "Si las facturas no estan en el ERP (anteriores al corte), el cobro va contra el saldo "
                        "inicial del cliente."
                    )
                }
            )
        reparto, vistas = [], set()
        for a in asignaciones:
            numero = a.get("numero") or a.get("factura_uuid")
            monto = _monto(a.get("monto"))
            if monto <= 0:
                raise ValidationError(
                    {"asignaciones": f"La factura {numero} no tiene un monto valido."}
                )
            factura = (
                Factura.objects.filter(uuid=a.get("factura_uuid"))
                .only("uuid", "numero", "naturaleza", "tipo", "cliente_uuid")
                .first()
                if a.get("factura_uuid")
                else None
            )
            if factura is None:
                raise ValidationError(
                    {"asignaciones": f"La factura {numero} ya no existe en el ERP."}
                )
            if (
                factura.naturaleza != Factura.Naturaleza.VENTA
                or factura.tipo == Factura.TipoFactura.NC
            ):
                raise ValidationError(
                    {"asignaciones": f"{factura.numero} no es una factura de venta por cobrar."}
                )
            if not factura.cliente_uuid or (
                p.cliente_uuid and str(factura.cliente_uuid) != str(p.cliente_uuid)
            ):
                raise ValidationError(
                    {
                        "asignaciones": (
                            f"La factura {factura.numero} no es del cliente de la propuesta."
                        )
                    }
                )
            if factura.uuid in vistas:
                raise ValidationError(
                    {
                        "asignaciones": f"La factura {factura.numero} aparece dos veces en el reparto."
                    }
                )
            vistas.add(factura.uuid)
            reparto.append({"factura": factura, "monto": monto})
        return reparto

    @staticmethod
    def _pendientes(facturas, desde) -> list[SincronizacionBancaria]:
        return list(
            SincronizacionBancaria.objects.filter(
                factura_uuid__in=list(facturas),
                operacion=SincronizacionBancaria.Operacion.ABONO,
                estado=SincronizacionBancaria.Estado.PENDIENTE,
                updated_at__gte=desde,
            )
        )

    @staticmethod
    def _evento(p, perfil, accion, anterior_aplicacion, detalle, motivo=""):
        CorrelacionEvento.objects.create(
            propuesta=p,
            actor=perfil,
            accion=accion,
            estado_anterior=p.estado,
            estado_posterior=p.estado,
            motivo=motivo,
            detalle={
                "estado_aplicacion_anterior": anterior_aplicacion,
                "estado_aplicacion": p.estado_aplicacion,
                **detalle,
            },
        )

    @classmethod
    def aplicar(cls, propuesta, perfil, motivo: str = "") -> CorrelacionPropuesta:
        from apps.bancos.services.crud_service import MovimientoBancarioAplicacionCRUDService
        from apps.clientes.models import PagoCliente

        with transaction.atomic():
            p, tx = cls._bloquear(propuesta)
            if p.estado != CorrelacionPropuesta.Estado.CONFIRMADA:
                raise EstadoNoPermitido("Solo se aplica a Cartera una propuesta confirmada.")
            if p.estado_aplicacion != EA.SIN_APLICAR:
                raise EstadoNoPermitido(
                    f"La propuesta ya esta {p.get_estado_aplicacion_display().lower()}: no se aplica dos veces."
                )
            reparto = cls._validar_reparto(p)
            inicio = timezone.now()
            ultimo_pago = (
                PagoCliente.objects.order_by("-pk").values_list("pk", flat=True).first() or 0
            )
            aplicaciones = []
            for r in reparto:
                aplicaciones.append(
                    MovimientoBancarioAplicacionCRUDService.crear_aplicacion(
                        tx,
                        {
                            "tipo_referencia": "FACTURA_VENTA",
                            "referencia_uuid": r["factura"].uuid,
                            "monto_aplicado": r["monto"],
                            "fecha_aplicacion": tx.fecha,  # el cobro es del dia en que entro la plata
                            "tercero_tipo": "CLIENTE" if p.cliente_uuid else None,
                            "tercero_uuid": p.cliente_uuid,
                            "origen_matching": "CORRELACION",
                            "notas": f"Propuesta de correlacion {p.uuid}",
                            "propuesta_correlacion": p,
                        },
                    )
                )
            facturas = [r["factura"].uuid for r in reparto]
            pendientes = cls._pendientes(facturas, inicio)
            pagos = list(
                PagoCliente.objects.filter(
                    pk__gt=ultimo_pago, cartera__factura_uuid__in=facturas, origen="BANCOS"
                ).values_list("uuid", flat=True)
            )
            anterior = p.estado_aplicacion
            p.estado_aplicacion = EA.PENDIENTE_APLICACION if pendientes else EA.APLICADA
            p.aplicado_por = perfil
            p.aplicado_en = timezone.now()
            p.save(update_fields=["estado_aplicacion", "aplicado_por", "aplicado_en", "updated_at"])
            cls._evento(
                p,
                perfil,
                CorrelacionEvento.Accion.APLICAR,
                anterior,
                {
                    "aplicaciones": [
                        {
                            "uuid": str(a.uuid),
                            "factura_uuid": str(a.referencia_uuid),
                            "numero": r["factura"].numero,
                            "monto": f"{a.monto_aplicado:.2f}",
                        }
                        for a, r in zip(aplicaciones, reparto, strict=True)
                    ],
                    "pagos_cliente": [str(u) for u in pagos],
                    "sincronizaciones_pendientes": [str(s.uuid) for s in pendientes],
                    "total": f"{sum((r['monto'] for r in reparto), Decimal('0')):.2f}",
                },
                (motivo or "").strip(),
            )
            return p

    @classmethod
    def reintentar(cls, propuesta, perfil, motivo: str = "") -> CorrelacionPropuesta:
        """Reintenta en Cartera lo que quedo pendiente; nunca crea aplicaciones nuevas (no duplica el pago)."""
        from apps.bancos.services.payment_application_service import PaymentApplicationService

        with transaction.atomic():
            p, _tx = cls._bloquear(propuesta)
            if p.estado_aplicacion != EA.PENDIENTE_APLICACION:
                raise EstadoNoPermitido(
                    "Solo se reintenta una propuesta pendiente de aplicar en Cartera."
                )
            uuids = set()
            for ev in p.eventos.filter(
                accion__in=[CorrelacionEvento.Accion.APLICAR, CorrelacionEvento.Accion.REINTENTAR]
            ):
                uuids.update((ev.detalle or {}).get("sincronizaciones_pendientes") or [])
            sincronizaciones = list(
                SincronizacionBancaria.objects.select_for_update().filter(uuid__in=list(uuids))
            )
            resueltas, siguen = [], []
            for s in sincronizaciones:
                (resueltas if PaymentApplicationService.reintentar(s) else siguen).append(s)
            anterior = p.estado_aplicacion
            if not siguen:
                p.estado_aplicacion = EA.APLICADA
                p.aplicado_por = perfil
                p.aplicado_en = timezone.now()
                p.save(
                    update_fields=["estado_aplicacion", "aplicado_por", "aplicado_en", "updated_at"]
                )
            cls._evento(
                p,
                perfil,
                CorrelacionEvento.Accion.REINTENTAR,
                anterior,
                {
                    "sincronizaciones_resueltas": [str(s.uuid) for s in resueltas],
                    "sincronizaciones_pendientes": [str(s.uuid) for s in siguen],
                    "errores": [s.ultimo_error for s in siguen],
                },
                (motivo or "").strip(),
            )
            return p
