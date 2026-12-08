"""
Cotizacion del proveedor (PDF) y costo real de una orden de compra.

Decision del usuario 2026-12-08: son datos para COMPARAR. No cambian los totales de la orden, la cuenta
por pagar ni el consumo de las requisiciones.
"""

from typing import Any

from django.db import transaction

from apps.compras.models import OrdenCompra

MAX_BYTES = 10 * 1024 * 1024


class SoporteProveedorService:
    @staticmethod
    @transaction.atomic
    def registrar(orden: OrdenCompra, **datos) -> tuple[bool, Any, int]:
        """Guarda solo lo que viene en `datos` (archivo, costo_real, observacion)."""

        def error(codigo, mensaje):
            return False, {"error": codigo, "message": mensaje}, 422

        if orden.estado == "ANULADA":
            return error("orden_anulada", "La orden está anulada.")
        if not datos:
            return error("sin_datos", "Adjunte el PDF o indique el costo real del proveedor.")

        orden = OrdenCompra.objects.select_for_update().get(pk=orden.pk)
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
        return True, orden, 200
