"""
Sincronizar Cuentas por pagar con Facturas (boton «Sincronizar con Facturas» de CxP y Compras).

Las facturas de COMPRA nacen en la app Facturas; la CxP se crea al cargarlas SOLO si el proveedor ya
existe (D-P6). Este servicio vuelve a evaluar las compras que quedaron sin CxP:
  1. si el proveedor se registro DESPUES de cargar la factura, vincula la factura a el por NIT exacto
     (nunca crea un tercero: decision D-P6);
  2. crea la CxP con las mismas reglas de certeza de `materializar_al_cargar`;
  3. lo que sigue sin poder crearse se devuelve con su motivo para revision (regla «sin certeza no se
     asume»). Idempotente: correrlo dos veces no duplica nada.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import transaction

from apps.core.corte_saldos import es_anterior_o_igual_al_corte

LIMITE_DETALLE = 25


def _motivo_omision(factura, proveedor_existe: bool) -> str:
    """Motivo por el que una compra no tiene (todavia) CxP; cadena vacia si es creable."""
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
    if not proveedor_existe:
        return "proveedor_no_registrado"
    return ""


class SincronizacionCxPConFacturas:
    @staticmethod
    def ejecutar() -> dict:
        from apps.facturas.models import Factura
        from apps.proveedores.models import CuentasPagar, Proveedor
        from apps.proveedores.services.business_service import (
            CuentasPagarBusinessService,
            ProveedorBusinessService,
        )

        con_cxp = set(
            CuentasPagar.objects.exclude(factura_uuid__isnull=True).values_list(
                "factura_uuid", flat=True
            )
        )
        proveedores_por_nit = {
            ProveedorBusinessService.normalize_document_number(nit): uuid
            for nit, uuid in Proveedor.objects.filter(tipo_documento="NIT").values_list(
                "numero_documento", "uuid"
            )
        }
        proveedores_uuid = set(proveedores_por_nit.values())

        revisadas = creadas = vinculadas = 0
        omitidas: dict[str, int] = {}
        sin_proveedor: list[dict] = []

        candidatas = Factura.objects.filter(naturaleza=Factura.Naturaleza.COMPRA).order_by(
            "fecha_emision", "id"
        )
        for factura in candidatas.iterator():
            if factura.uuid in con_cxp:
                continue
            revisadas += 1

            # (1) el proveedor se registro despues de cargar la factura: se vincula por NIT exacto.
            if not factura.proveedor_uuid or factura.proveedor_uuid not in proveedores_uuid:
                nit = ProveedorBusinessService.normalize_document_number(factura.emisor_nit)
                encontrado = proveedores_por_nit.get(nit) if nit else None
                motivo_previo = _motivo_omision(factura, proveedor_existe=True)
                if encontrado and not motivo_previo:
                    Factura.objects.filter(pk=factura.pk).update(proveedor_uuid=encontrado)
                    factura.proveedor_uuid = encontrado
                    vinculadas += 1

            existe = bool(factura.proveedor_uuid) and factura.proveedor_uuid in proveedores_uuid
            motivo = _motivo_omision(factura, proveedor_existe=existe)
            if motivo:
                omitidas[motivo] = omitidas.get(motivo, 0) + 1
                if motivo == "proveedor_no_registrado" and len(sin_proveedor) < LIMITE_DETALLE:
                    sin_proveedor.append(
                        {
                            "numero": factura.numero,
                            "nit": factura.emisor_nit,
                            "razon_social": factura.emisor_razon_social,
                        }
                    )
                continue

            # (2) CxP con las reglas de certeza de la carga; un fallo de una no frena las demas.
            try:
                with transaction.atomic():
                    if CuentasPagarBusinessService.materializar_al_cargar(factura) is not None:
                        creadas += 1
            except Exception:  # pragma: no cover - se informa, no se oculta
                omitidas["error"] = omitidas.get("error", 0) + 1

        _invalidar_dashboard()
        return {
            "modulo": "cuentas_por_pagar",
            "revisadas": revisadas,
            "creadas": creadas,
            "proveedores_vinculados": vinculadas,
            "omitidas": omitidas,
            "sin_proveedor": sin_proveedor,
        }


def _invalidar_dashboard() -> None:
    """Las cifras del dashboard se cachean 15 min: tras sincronizar deben recalcularse."""
    try:
        from apps.dashboard.services.business_service import DashboardBusinessService

        DashboardBusinessService.invalidar_cache()
    except Exception:  # pragma: no cover - el cache nunca debe romper la sincronizacion
        pass
