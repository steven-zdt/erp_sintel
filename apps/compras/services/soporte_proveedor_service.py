"""
Cotizacion del proveedor (PDF) y costo real de una orden de compra.

Decision del usuario 2026-12-08: son datos para COMPARAR. No cambian los totales de la orden, la cuenta
por pagar ni el consumo de las solicitudes de compra.
"""

from decimal import Decimal
from typing import Any

from django.db import transaction

from apps.compras.models import OrdenCompra

MAX_BYTES = 10 * 1024 * 1024


class SoporteProveedorService:
    @staticmethod
    @transaction.atomic
    def registrar(orden: OrdenCompra, **datos) -> tuple[bool, Any, int]:
        """Guarda solo lo que viene en `datos` (archivo, costo_real, observacion, costos por linea)."""

        def error(codigo, mensaje):
            return False, {"error": codigo, "message": mensaje}, 422

        if orden.estado == "ANULADA":
            return error("orden_anulada", "La orden está anulada.")
        if not datos:
            return error("sin_datos", "Adjunte el PDF o indique el costo real del proveedor.")

        orden = OrdenCompra.objects.select_for_update().get(pk=orden.pk)
        lineas = {item.uuid: item for item in orden.items.all()}
        costos = datos.get("costos") or []
        if any(c["item_uuid"] not in lineas for c in costos):
            return error("linea_desconocida", "Una de las líneas no pertenece a esta orden.")
        campos = ["updated_at"]
        archivo = datos.get("archivo")
        if archivo:
            cabecera = archivo.read(5)
            archivo.seek(0)
            if not archivo.name.lower().endswith(".pdf") or cabecera != b"%PDF-":
                return error("archivo_invalido", "La cotización del proveedor debe ser un PDF.")
            if archivo.size > MAX_BYTES:
                return error("archivo_muy_grande", "El PDF no puede superar 10 MB.")
            anterior = orden.cotizacion_proveedor_pdf.name
            almacen = orden.cotizacion_proveedor_pdf.storage
            orden.cotizacion_proveedor_pdf = archivo
            campos.append("cotizacion_proveedor_pdf")
            if anterior:
                transaction.on_commit(lambda: almacen.delete(anterior))
        if "costo_real" in datos:
            orden.costo_real_proveedor = datos["costo_real"]
            campos.append("costo_real_proveedor")
        if "observacion" in datos:
            orden.observacion_costo_proveedor = datos["observacion"]
            campos.append("observacion_costo_proveedor")
        orden.save(update_fields=campos)
        for costo in costos:
            linea = lineas[costo["item_uuid"]]
            linea.costo_real_unitario = costo["costo_unitario"]
            linea.save(update_fields=["costo_real_unitario", "updated_at"])
        return True, orden, 200

    @staticmethod
    def comparativo(orden: OrdenCompra) -> dict:
        """Por linea: lo estimado en la solicitud de compra, lo ordenado y lo que cobra el proveedor."""
        from apps.compras.requisiciones.models import RequisicionCompraItem

        items = list(orden.items.all())
        estimados = dict(
            RequisicionCompraItem.objects.filter(
                uuid__in=[i.requisicion_item_uuid for i in items if i.requisicion_item_uuid]
            ).values_list("uuid", "valor_unitario_estimado")
        )
        lineas, suma, con_costo = [], Decimal("0"), 0
        for item in items:
            real = item.costo_real_unitario
            diferencia = None
            if real is not None:
                con_costo += 1
                suma += real * item.cantidad
                diferencia = (real - item.valor_unitario) * item.cantidad
            lineas.append(
                {
                    "item": item,
                    "estimado": estimados.get(item.requisicion_item_uuid),
                    "diferencia": diferencia,
                }
            )
        return {
            "lineas": lineas,
            "suma_real": suma,
            "con_costo": con_costo,
            "total_lineas": len(items),
        }
