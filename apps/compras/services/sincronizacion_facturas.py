"""
Sincronizar Compras con Facturas (boton «Sincronizar con Facturas» de Compras).

Una factura de compra cargada en Facturas no crea sola una solicitud de compra ni una orden (la orden nace del
proceso de compra y la factura se vincula a ella). Lo que SI se sincroniza aqui:
  - la cuenta por pagar de cada compra (misma regla de `SincronizacionCxPConFacturas`: vincula el
    proveedor registrado despues y crea la CxP con certeza);
  - el conteo de facturas de compra con y sin orden vinculada, para que se vea que falta vincular.
No se crean requisiciones ni ordenes automaticamente (decision de negocio pendiente del usuario).
"""

from __future__ import annotations

from decimal import Decimal

from apps.core.corte_saldos import es_anterior_o_igual_al_corte

LIMITE_DETALLE = 25


class SincronizacionComprasConFacturas:
    @staticmethod
    def ejecutar() -> dict:
        from apps.facturas.models import Factura
        from apps.proveedores.services.sincronizacion_facturas import SincronizacionCxPConFacturas

        cxp = SincronizacionCxPConFacturas.ejecutar()

        con_orden = sin_orden = 0
        detalle_sin_orden: list[dict] = []
        compras = (
            Factura.objects.filter(naturaleza=Factura.Naturaleza.COMPRA)
            .exclude(tipo=Factura.TipoFactura.NC)
            .exclude(estado__in=(Factura.Estado.ANULADA, Factura.Estado.RECHAZADA))
            .select_related("orden_compra_origen")
            .order_by("fecha_emision", "id")
        )
        for factura in compras.iterator():
            if (
                not factura.total
                or factura.total <= Decimal("0")
                or not factura.fecha_emision
                or es_anterior_o_igual_al_corte(factura.fecha_emision)
            ):
                continue
            if hasattr(factura, "orden_compra_origen"):
                con_orden += 1
            else:
                sin_orden += 1
                if len(detalle_sin_orden) < LIMITE_DETALLE:
                    detalle_sin_orden.append(
                        {
                            "numero": factura.numero,
                            "proveedor": factura.emisor_razon_social,
                            "total": str(factura.total),
                        }
                    )
        return {
            "modulo": "compras",
            "cuentas_por_pagar": cxp,
            "facturas_con_orden": con_orden,
            "facturas_sin_orden": sin_orden,
            "sin_orden": detalle_sin_orden,
        }
