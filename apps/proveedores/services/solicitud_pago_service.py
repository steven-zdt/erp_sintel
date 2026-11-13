"""
Pagos a proveedores que registra un OPERADOR y aprueba un ADMIN (D-P2, decision del usuario 2026-11-13).

- Un ADMIN registra y el pago se aplica directo (como siempre).
- Un OPERADOR registra una `SolicitudPagoProveedor`: se valida con un ensayo que se deshace (mismas reglas que el pago
  real), no baja el saldo ni genera asiento, y queda en el Centro de Aprobaciones (`PAGO_PROVEEDOR`).
- Al aprobar OTRO ADMIN (el motor generico impide la autoaprobacion) se aplica con las mismas reglas:
  registrado_por = quien lo pidio, confirmado_por = quien lo aprobo. Si ya no es aplicable (saldo, soporte usado,
  factura anulada...) la aprobacion responde 409 `pago_no_aplicable` y la solicitud sigue pendiente.
"""

import logging
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from ..models import CuentasPagar, SolicitudPagoProveedor
from .business_service import CuentasPagarBusinessService
from .cxp_mail_service import CxpMailService
from .pagos_proveedor_service import PagoProveedorService

logger = logging.getLogger(__name__)
CERO = Decimal("0.00")


class _EnsayoTerminado(Exception):
    """Fuerza el rollback del ensayo de validacion."""


def _texto_error(exc) -> str:
    detalle = getattr(exc, "detail", None)
    if detalle is None:
        return str(exc)
    if isinstance(detalle, dict):
        partes = []
        for valor in detalle.values():
            partes.append(
                " ".join(str(v) for v in valor) if isinstance(valor, list) else str(valor)
            )
        return " ".join(partes)
    if isinstance(detalle, list):
        return " ".join(str(v) for v in detalle)
    return str(detalle)


class SolicitudPagoProveedorService:
    # ------------------------------------------------------------------ registrar
    @classmethod
    def _ejecutar(cls, datos: dict, *, perfil, confirmado_por=None, solicitud_uuid=None):
        """Aplica el pago de verdad (con o sin comprobante del correo). Devuelve (pagos, evidencia|None)."""
        aplicaciones = [
            {"cuenta_pagar_uuid": a["cuenta_pagar_uuid"], "valor": a["valor"]}
            for a in datos["aplicaciones"]
        ]
        if datos.get("soporte_uuid"):
            evidencia = CxpMailService.confirmar(
                soporte_uuid=datos["soporte_uuid"],
                aplicaciones=aplicaciones,
                fecha=datos.get("fecha"),
                medio=datos.get("medio", ""),
                referencia=datos.get("referencia", ""),
                observaciones=datos.get("observaciones", ""),
                perfil=perfil,
                confirmado_por=confirmado_por,
                solicitud_uuid=solicitud_uuid,
            )
            return None, evidencia
        pagos = PagoProveedorService.registrar_pago(
            aplicaciones=aplicaciones,
            fecha=datos.get("fecha"),
            medio=datos.get("medio", ""),
            referencia=datos.get("referencia", ""),
            observaciones=datos.get("observaciones", ""),
            valor_total_pago=datos.get("valor_total_pago"),
            transaccion_uuid=datos.get("transaccion_uuid"),
            perfil=perfil,
            confirmado_por=confirmado_por,
        )
        return pagos, None

    @classmethod
    @transaction.atomic
    def registrar(cls, *, usuario, perfil, datos: dict):
        """
        `datos`: aplicaciones, fecha, medio, referencia, observaciones, valor_total_pago, transaccion_uuid,
        soporte_uuid. Devuelve `("APLICADO", pagos, evidencia)` o `("PENDIENTE", solicitud, None)`.
        """
        if getattr(usuario, "rol", None) == "ADMIN":
            pagos, evidencia = cls._ejecutar(datos, perfil=perfil)
            return "APLICADO", pagos, evidencia

        # OPERADOR: se valida con las reglas reales y se deshace.
        resumen = {}
        try:
            with transaction.atomic():
                pagos, evidencia = cls._ejecutar(datos, perfil=perfil)
                resumen["total"] = (
                    pagos[0].valor_total_pago if pagos else evidencia.valor_pagado
                ) or CERO
                raise _EnsayoTerminado
        except _EnsayoTerminado:
            pass

        cuentas = [
            CuentasPagarBusinessService.resolver_cuenta_pagar(a["cuenta_pagar_uuid"])
            for a in datos["aplicaciones"]
        ]
        proveedor_id = cuentas[0].proveedor_id
        cuentas_pk = [c.pk for c in cuentas]
        for pendiente in SolicitudPagoProveedor.objects.filter(
            estado="PENDIENTE", proveedor_id=proveedor_id
        ):
            if set(pendiente.datos.get("cuentas_pk", [])) & set(cuentas_pk):
                raise ValidationError(
                    {
                        "aplicaciones": [
                            "Ya hay una solicitud de pago pendiente de aprobacion para una de estas facturas."
                        ]
                    }
                )

        def _txt(v):
            return str(v) if v else None

        guardado = {
            "aplicaciones": [
                {"cuenta_pagar_uuid": str(c.uuid), "valor": str(a["valor"])}
                for c, a in zip(cuentas, datos["aplicaciones"], strict=True)
            ],
            "cuentas_pk": cuentas_pk,
            "fecha": datos["fecha"].isoformat() if datos.get("fecha") else None,
            "medio": datos.get("medio", ""),
            "referencia": datos.get("referencia", ""),
            "observaciones": datos.get("observaciones", ""),
            "valor_total_pago": _txt(datos.get("valor_total_pago")),
            "transaccion_uuid": _txt(datos.get("transaccion_uuid")),
            "soporte_uuid": _txt(datos.get("soporte_uuid")),
        }
        solicitud = SolicitudPagoProveedor.objects.create(
            proveedor_id=proveedor_id,
            total=resumen["total"],
            datos=guardado,
            soporte_correo_uuid=datos.get("soporte_uuid"),
            solicitante=perfil,
        )

        from apps.approvals.models import SolicitudAprobacion
        from apps.approvals.services.business_service import ApprovalBusinessService

        ok, resultado, _codigo = ApprovalBusinessService.crear_solicitud(
            tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_PROVEEDOR,
            objeto_uuid=solicitud.uuid,
            solicitante=perfil,
            observaciones=(datos.get("observaciones") or "")[:300],
        )
        if not ok:
            raise ValidationError(
                {"detail": [(resultado or {}).get("message") or "No se pudo enviar a aprobacion."]}
            )
        return "PENDIENTE", solicitud, None

    # ------------------------------------------------------------------ vistas para el motor de aprobaciones
    @staticmethod
    def resolver(objeto_uuid):
        return (
            SolicitudPagoProveedor.objects.filter(uuid=objeto_uuid, estado="PENDIENTE")
            .select_related("proveedor")
            .first()
        )

    @staticmethod
    def snapshot(solicitud) -> dict:
        """Lo que el ADMIN revisa: si cambia el saldo de una factura o la solicitud, hay que reenviarla."""
        facturas = []
        for a in solicitud.datos.get("aplicaciones", []):
            cuenta = CuentasPagar.objects.filter(uuid=a["cuenta_pagar_uuid"]).first()
            facturas.append(
                {
                    "numero": cuenta.numero_factura if cuenta else "?",
                    "valor": a["valor"],
                    "saldo": str(cuenta.saldo) if cuenta else None,
                }
            )
        return {
            "valor": str(solicitud.total),
            "numero": f"Pago a {solicitud.proveedor.razon_social}",
            "tipo": "PAGO_PROVEEDOR",
            "documento_origen": "PAGO_PROVEEDOR",
            "proveedor": solicitud.proveedor.razon_social,
            "facturas": facturas,
            "medio": solicitud.datos.get("medio", ""),
            "referencia": solicitud.datos.get("referencia", ""),
            "con_comprobante_correo": bool(solicitud.soporte_correo_uuid),
        }

    @staticmethod
    def prioridad(solicitud) -> str:
        total = solicitud.total or CERO
        if total >= Decimal("20000000"):
            return "ALTA"
        if total >= Decimal("5000000"):
            return "MEDIA"
        return "BAJA"

    @classmethod
    def aprobar_desde_centro(cls, objeto_uuid, aprobador, observacion=""):
        """Aplica el pago pedido. `aprobador` es un Perfil distinto del solicitante (lo garantiza el motor)."""
        solicitud = (
            SolicitudPagoProveedor.objects.select_for_update().filter(uuid=objeto_uuid).first()
        )
        if solicitud is None:
            return (
                False,
                {"error": "solicitud_no_encontrada", "message": "La solicitud no existe."},
                404,
            )
        if solicitud.estado == "APLICADA":
            return True, solicitud, 200
        if solicitud.estado != "PENDIENTE":
            return (
                False,
                {"error": "estado_invalido", "message": f"La solicitud esta {solicitud.estado}."},
                409,
            )
        datos = dict(solicitud.datos)
        if datos.get("fecha"):
            datos["fecha"] = date.fromisoformat(datos["fecha"])
        elif not datos.get("soporte_uuid"):
            datos["fecha"] = None  # registrar_pago usa la fecha de hoy
        try:
            with transaction.atomic():
                pagos, evidencia = cls._ejecutar(
                    datos,
                    perfil=solicitud.solicitante,
                    confirmado_por=aprobador,
                    solicitud_uuid=solicitud.uuid,
                )
        except ValidationError as exc:
            return (
                False,
                {
                    "error": "pago_no_aplicable",
                    "message": "El pago ya no se puede aplicar: " + _texto_error(exc),
                },
                409,
            )
        solicitud.estado = "APLICADA"
        solicitud.resuelto_por = aprobador
        solicitud.resuelto_at = timezone.now()
        solicitud.grupo_resultante = pagos[0].grupo if pagos else evidencia.grupo
        solicitud.save(
            update_fields=[
                "estado",
                "resuelto_por",
                "resuelto_at",
                "grupo_resultante",
                "updated_at",
            ]
        )
        if evidencia is not None:
            transaction.on_commit(lambda: cls._archivar(evidencia))
        return True, solicitud, 200

    @staticmethod
    def _archivar(evidencia):
        try:
            CxpMailService.archivar_adjunto(evidencia)
        except Exception:  # el pago ya es valido; el adjunto queda NO_DISPONIBLE
            logger.exception("cxp: no se pudo archivar el adjunto de %s", evidencia.uuid)

    @staticmethod
    def devolver_desde_centro(objeto_uuid, usuario, motivo=""):
        solicitud = (
            SolicitudPagoProveedor.objects.select_for_update().filter(uuid=objeto_uuid).first()
        )
        if solicitud is None:
            return (
                False,
                {"error": "solicitud_no_encontrada", "message": "La solicitud no existe."},
                404,
            )
        if solicitud.estado == "PENDIENTE":
            solicitud.estado = "DEVUELTA"
            solicitud.resuelto_por = usuario
            solicitud.resuelto_at = timezone.now()
            solicitud.motivo = (motivo or "")[:300]
            solicitud.save(
                update_fields=["estado", "resuelto_por", "resuelto_at", "motivo", "updated_at"]
            )
        return True, solicitud, 200

    # ------------------------------------------------------------------ cancelar
    @staticmethod
    @transaction.atomic
    def cancelar(*, solicitud_uuid, usuario, perfil):
        """El solicitante (o un ADMIN) retira su solicitud pendiente: se libera el comprobante reservado."""
        solicitud = (
            SolicitudPagoProveedor.objects.select_for_update().filter(uuid=solicitud_uuid).first()
        )
        if solicitud is None:
            raise ValidationError({"solicitud_uuid": ["La solicitud no existe."]})
        if solicitud.estado != "PENDIENTE":
            raise ValidationError({"solicitud_uuid": ["Solo se cancela una solicitud pendiente."]})
        if getattr(usuario, "rol", None) != "ADMIN" and solicitud.solicitante_id != getattr(
            perfil, "id", None
        ):
            raise ValidationError({"solicitud_uuid": ["Solo quien la registro puede cancelarla."]})
        from apps.approvals.models import SolicitudAprobacion, SolicitudAprobacionHistorial
        from apps.approvals.services.crud_service import SolicitudAprobacionCRUDService

        aprobacion = SolicitudAprobacion.objects.filter(
            tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_PROVEEDOR,
            objeto_uuid=solicitud.uuid,
            estado=SolicitudAprobacion.Estado.PENDIENTE,
        ).first()
        if aprobacion:
            SolicitudAprobacionCRUDService.cambiar_estado(
                aprobacion,
                SolicitudAprobacion.Estado.CANCELADA,
                evento=SolicitudAprobacionHistorial.Evento.CANCELADA,
                usuario=perfil,
                observacion="Cancelada por quien registro el pago.",
            )
        solicitud.estado = "CANCELADA"
        solicitud.resuelto_por = perfil
        solicitud.resuelto_at = timezone.now()
        solicitud.save(update_fields=["estado", "resuelto_por", "resuelto_at", "updated_at"])
        return solicitud
