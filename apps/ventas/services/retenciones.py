"""
Retenciones de una Venta, tomadas de lo configurado en el cliente (segun su RUT).

El cliente captura si retiene ReteFuente / ReteICA / ReteIVA y a que porcentajes; Contabilidad
las refleja en `ConfiguracionRetenciones` y esta clase las aplica a cada venta en BORRADOR,
guardandolas como `contabilidad.Retencion` (documento origen `ventas.Venta`). Una venta ya
facturada o anulada conserva su foto: no se recalcula.

Bases: ReteFuente y ReteICA sobre el subtotal; ReteIVA sobre el IVA de la venta.
"""

from decimal import Decimal

from django.db import transaction

from apps.ventas.models import Venta

APP = "ventas"
MODELO = "Venta"
TIPOS = ("RETEFUENTE", "RETEICA", "RETEIVA")


class VentaRetencionesService:
    @staticmethod
    @transaction.atomic
    def sincronizar(venta: Venta) -> list:
        """Recalcula las retenciones de una venta en BORRADOR con la configuracion vigente del
        cliente. Para cualquier otro estado no hace nada."""
        from apps.contabilidad.models import Retencion
        from apps.contabilidad.services.retenciones_service import RetencionesService

        if venta.estado != Venta.Estado.BORRADOR:
            return []

        Retencion.objects.filter(
            documento_origen_app=APP, documento_origen_modelo=MODELO, documento_origen_id=venta.id
        ).delete()

        config = RetencionesService.obtener_retenciones_desde_tercero(
            nit=venta.cliente.numero_documento, tipo_tercero="CLIENTE", naturaleza="VENTA"
        )
        creadas = []
        for tipo in TIPOS:
            porcentaje = config.get(f"{tipo.lower()}_porcentaje", Decimal("0.00"))
            base = venta.impuestos if tipo == "RETEIVA" else venta.subtotal
            if porcentaje <= 0 or not base or base <= 0:
                continue
            creadas.append(
                RetencionesService.crear_retencion(
                    tipo=tipo,
                    porcentaje=porcentaje,
                    base=base,
                    documento_origen_app=APP,
                    documento_origen_modelo=MODELO,
                    documento_origen_id=venta.id,
                    naturaleza="VENTA",
                    notas="Auto-generada desde la configuracion del cliente",
                )
            )
        return creadas

    @staticmethod
    def eliminar(venta: Venta) -> None:
        """Borra las retenciones de una venta que nunca se facturo (anulada o eliminada)."""
        from apps.contabilidad.models import Retencion

        Retencion.objects.filter(
            documento_origen_app=APP, documento_origen_modelo=MODELO, documento_origen_id=venta.id
        ).delete()

    @staticmethod
    def refrescar_borradores_de_cliente(cliente) -> int:
        """Cambio de retenciones en el cliente -> sus ventas en BORRADOR se recalculan."""
        n = 0
        for venta in Venta.objects.filter(cliente=cliente, estado=Venta.Estado.BORRADOR):
            VentaRetencionesService.sincronizar(venta)
            n += 1
        return n

    @staticmethod
    def totales(venta: Venta) -> dict:
        """Montos retenidos de la venta y total a cobrar (total - retenciones)."""
        from apps.contabilidad.services.retenciones_service import RetencionesService

        por_tipo = RetencionesService.totales_retenciones_por_documentos(
            APP, MODELO, [venta.id]
        ).get(venta.id, {})
        cero = Decimal("0.00")
        retefuente = por_tipo.get("RETEFUENTE", cero)
        reteica = por_tipo.get("RETEICA", cero)
        reteiva = por_tipo.get("RETEIVA", cero)
        return {
            "retefuente": retefuente,
            "reteica": reteica,
            "reteiva": reteiva,
            "total_retenciones": retefuente + reteica + reteiva,
            "total_a_cobrar": venta.total_neto - (retefuente + reteica + reteiva),
        }
