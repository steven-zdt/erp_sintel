"""
Sincronizar Cartera con Facturas (boton «Sincronizar con Facturas» de Cartera).

El listado de Cartera se arma en vivo desde las Facturas de VENTA, asi que lo que cambia al sincronizar es
lo que NO se puede deducir al leer:
  1. facturas cargadas antes de que el cliente existiera: se vinculan por NIT exacto (nunca se crea un
     cliente aqui);
  2. facturas ya vencidas sin fila de Cartera: se registran con su atraso (misma regla de la tarea diaria);
  3. facturas marcadas como PAGADAS cuya Cartera sigue abierta: se salda (misma regla que al guardar la factura).
Lo que no se puede resolver con certeza se devuelve con su motivo; nada se asume. Idempotente.
"""

from __future__ import annotations

from decimal import Decimal

from apps.core.corte_saldos import es_anterior_o_igual_al_corte

LIMITE_DETALLE = 25


def _motivo_omision(factura) -> str:
    from apps.facturas.models import Factura

    if factura.tipo == Factura.TipoFactura.NC:
        return "nota_credito"
    if factura.estado in (Factura.Estado.ANULADA, Factura.Estado.RECHAZADA):
        return "anulada_o_rechazada"
    if not factura.total or factura.total <= Decimal("0"):
        return "valor_cero"
    if not factura.fecha_emision:
        return "sin_fecha_emision"
    if es_anterior_o_igual_al_corte(factura.fecha_emision):
        return "anterior_al_corte"
    return ""


class SincronizacionCarteraConFacturas:
    @staticmethod
    def ejecutar() -> dict:
        from apps.clientes.models import Cartera, Cliente
        from apps.clientes.services.business_service import (
            CarteraBusinessService,
            ClienteBusinessService,
        )
        from apps.facturas.models import Factura

        clientes_por_nit = {
            ClienteBusinessService.normalize_document_number(nit): uuid
            for nit, uuid in Cliente.objects.filter(tipo_documento="NIT").values_list(
                "numero_documento", "uuid"
            )
        }
        clientes_uuid = set(clientes_por_nit.values())

        revisadas = vinculadas = pagos_sincronizados = 0
        omitidas: dict[str, int] = {}
        sin_cliente: list[dict] = []

        ventas = Factura.objects.filter(naturaleza=Factura.Naturaleza.VENTA).order_by(
            "fecha_emision", "id"
        )
        for factura in ventas.iterator():
            motivo = _motivo_omision(factura)
            if motivo:
                omitidas[motivo] = omitidas.get(motivo, 0) + 1
                continue
            revisadas += 1

            # (1) cliente registrado despues de cargar la factura: vinculo por NIT exacto.
            if not factura.cliente_uuid or factura.cliente_uuid not in clientes_uuid:
                nit = ClienteBusinessService.normalize_document_number(factura.receptor_nit)
                encontrado = clientes_por_nit.get(nit) if nit else None
                if encontrado:
                    Factura.objects.filter(pk=factura.pk).update(cliente_uuid=encontrado)
                    factura.cliente_uuid = encontrado
                    vinculadas += 1
                else:
                    omitidas["cliente_no_registrado"] = omitidas.get("cliente_no_registrado", 0) + 1
                    if len(sin_cliente) < LIMITE_DETALLE:
                        sin_cliente.append(
                            {
                                "numero": factura.numero,
                                "nit": factura.receptor_nit,
                                "razon_social": factura.receptor_razon_social,
                            }
                        )

            # (3) factura PAGADA con Cartera abierta: se salda (no hace nada sin fila de Cartera).
            if factura.estado_pago == Factura.EstadoPago.PAGADA:
                abierta = (
                    Cartera.objects.filter(factura_uuid=factura.uuid).exclude(estado_pago="PAGADA")
                ).exists()
                if abierta and CarteraBusinessService.sincronizar_pago_factura(factura):
                    pagos_sincronizados += 1

        # (2) vencidas sin Cartera (ya con los clientes recien vinculados).
        vencidas = CarteraBusinessService.sincronizar_facturas_vencidas()

        _invalidar_dashboard()
        return {
            "modulo": "cartera",
            "revisadas": revisadas,
            "clientes_vinculados": vinculadas,
            "vencidas_registradas": vencidas.get("registradas", 0),
            "pagos_sincronizados": pagos_sincronizados,
            "omitidas": omitidas,
            "sin_cliente": sin_cliente,
        }


def _invalidar_dashboard() -> None:
    try:
        from apps.dashboard.services.business_service import DashboardBusinessService

        DashboardBusinessService.invalidar_cache()
    except Exception:  # pragma: no cover
        pass
