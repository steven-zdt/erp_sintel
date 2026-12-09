"""
Control de costos de una orden de compra contra su centro de costos (decision del usuario 2026-12-08).

Las ordenes asociadas a una factura de venta o a una cotizacion no pueden, sumadas, superar su valor.
Si lo superan, la orden exige una nota que explique por que debe aprobarse; la aprueba un ADMIN.

El centro es la factura de venta y/o la cotizacion de la orden; si no tiene ninguna, las cotizaciones de
sus solicitudes de compra. Se compara total con total (ambos con impuestos). Las ordenes anuladas no consumen.
"""

from decimal import Decimal

from django.db.models import Q, Sum

from apps.compras.models import OrdenCompra
from apps.compras.services.budget_control_service import ESTADOS_ORDEN_ACTIVA
from apps.core.formatting import formatear_cop

CERO = Decimal("0.00")


class ControlCostosService:
    @staticmethod
    def evaluar(orden: OrdenCompra) -> dict:
        """{"excede", "controles": [{tipo, referencia, limite, otras, esta_orden, exceso}], "sin_valor"}."""
        centros = []  # (tipo, referencia, limite, filtro de las ordenes que consumen ese centro)
        factura = orden.factura_venta
        if factura:
            centros.append(
                ("Factura de venta", factura.numero, factura.total, Q(factura_venta=factura))
            )
        cotizaciones = [orden.cotizacion] if orden.cotizacion else []
        if not cotizaciones and not factura:
            from apps.cotizaciones.models import Cotizacion

            cotizaciones = list(
                Cotizacion.objects.filter(
                    requisiciones_vinculadas__requisicion__ordenes_compra_vinculadas__orden_compra=orden
                ).distinct()
            )
        if cotizaciones:
            heredan = Q(
                cotizacion__isnull=True,
                factura_venta__isnull=True,
                requisiciones_vinculadas__requisicion__cotizaciones_vinculadas__cotizacion__in=cotizaciones,
            )
            centros.append(
                (
                    "Cotización",
                    ", ".join(c.numero_cotizacion for c in cotizaciones),
                    sum((c.total_con_impuestos or CERO for c in cotizaciones), CERO),
                    Q(cotizacion__in=cotizaciones) | heredan,
                )
            )

        controles, sin_valor = [], []
        for tipo, referencia, limite, filtro in centros:
            if not limite or limite <= 0:
                # Sin valor no hay contra que comparar: se informa, no se inventa un limite.
                sin_valor.append(f"{tipo} {referencia}")
                continue
            ids = OrdenCompra.objects.filter(filtro, estado__in=ESTADOS_ORDEN_ACTIVA).values("id")
            otras = (
                OrdenCompra.objects.filter(id__in=ids)
                .exclude(pk=orden.pk)
                .aggregate(t=Sum("total"))["t"]
                or CERO
            )
            controles.append(
                {
                    "tipo": tipo,
                    "referencia": referencia,
                    "limite": limite,
                    "otras": otras,
                    "esta_orden": orden.total,
                    "exceso": max(otras + orden.total - limite, CERO),
                }
            )
        return {
            "excede": any(c["exceso"] > 0 for c in controles),
            "controles": controles,
            "sin_valor": sin_valor,
        }

    @staticmethod
    def describir(control: dict) -> str:
        return (
            f"{control['tipo']} {control['referencia']}: las órdenes suman "
            f"{formatear_cop(control['otras'] + control['esta_orden'])} y el valor es "
            f"{formatear_cop(control['limite'])} (exceso {formatear_cop(control['exceso'])})."
        )

    @classmethod
    def falta_nota(cls, orden: OrdenCompra) -> dict | None:
        """Error listo para responder cuando supera el centro de costos y no explica por que."""
        if (orden.nota_sobrecosto or "").strip():
            return None
        resultado = cls.evaluar(orden)
        if not resultado["excede"]:
            return None
        detalle = " ".join(cls.describir(c) for c in resultado["controles"] if c["exceso"] > 0)
        return {
            "error": "costo_excede_centro",
            "message": f"La orden supera su centro de costos. {detalle} "
            "Escriba la nota que explica por qué debe aprobarse.",
        }
