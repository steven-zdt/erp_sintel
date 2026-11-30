"""
Lo que Compras deshace al eliminar en cascada (decisiones del usuario 2026-11-30): borrar una requisicion no
borra sus ordenes; borrar una plantilla no borra sus documentos; borrar una orden o una recepcion quita sus
entradas de inventario (la existencia puede quedar negativa, con aviso) y su obligacion por pagar, salvo la que
nace de una factura.
"""

from decimal import Decimal

from django.db.models import F, Value
from django.db.models.functions import Greatest

from apps.core.eliminacion import Eliminacion, antes_de_eliminar, conservar_al_eliminar

CERO = Decimal("0")


def _vinculo_con_requisicion(vinculo, eliminacion: Eliminacion) -> None:
    """Se borra el vinculo orden-requisicion: se avisa de la orden que queda, o se libera la requisicion."""
    orden, requisicion_id = vinculo.orden_compra, vinculo.requisicion_id
    if not eliminacion.incluye("compras.OrdenCompra", orden.pk):
        eliminacion.aviso(f"La orden de compra {orden} se conserva, sin esa requisición.")
    elif not eliminacion.incluye("compras_requisiciones.RequisicionCompra", requisicion_id):
        eliminacion.al_terminar(
            ("requisicion", requisicion_id), lambda: _liberar_requisicion(requisicion_id)
        )


def _liberar_requisicion(requisicion_id: int) -> None:
    from apps.compras.requisiciones.models import RequisicionCompra
    from apps.compras.services.requisicion_consumo_service import RequisicionConsumoService

    RequisicionConsumoService.reconciliar(
        RequisicionCompra.objects.filter(pk=requisicion_id), "Orden de compra eliminada."
    )


def _item_de_requisicion(item, eliminacion: Eliminacion) -> None:
    from apps.compras.models import ItemOrdenCompra

    ItemOrdenCompra.objects.filter(requisicion_item_uuid=item.uuid).update(
        requisicion_item_uuid=None
    )


def _orden(orden, eliminacion: Eliminacion) -> None:
    from apps.proveedores.models import CuentasPagar

    for cuenta in CuentasPagar.objects.filter(orden_compra_uuid=orden.uuid):
        if cuenta.factura_uuid:
            CuentasPagar.objects.filter(pk=cuenta.pk).update(orden_compra_uuid=None)
            eliminacion.aviso("La obligación por pagar de la factura se conserva, sin la orden.")
            continue
        if cuenta.valor_pagado > CERO:
            eliminacion.aviso(
                "Se borran obligaciones con pagos registrados: eliminarlas no devuelve el dinero."
            )
        eliminacion.eliminar(cuenta)
    if orden.factura_asociada_id:
        eliminacion.aviso("La factura de compra vinculada se conserva, sin la orden.")


def _linea_recibida(linea, eliminacion: Eliminacion) -> None:
    """Quita la entrada de inventario de la linea y devuelve lo recibido a la orden que se conserva."""
    from apps.compras.models import ItemOrdenCompra, RecepcionCompra
    from apps.inventario.models import MovimientoInventario

    for movimiento in MovimientoInventario.objects.filter(
        documento_origen_app="compras",
        documento_origen_modelo="RecepcionCompraItem",
        documento_origen_id=linea.pk,
    ):
        producto_id = movimiento.producto_id
        eliminacion.eliminar(movimiento)
        if producto_id:
            eliminacion.al_terminar(
                ("existencia", producto_id),
                lambda pk=producto_id: _recalcular_existencia(pk, eliminacion),
            )
    if linea.recepcion.estado != RecepcionCompra.Estado.CONFIRMADA:
        return
    orden_id = linea.item_orden_compra.orden_compra_id
    if eliminacion.incluye("compras.OrdenCompra", orden_id):
        return
    ItemOrdenCompra.objects.filter(pk=linea.item_orden_compra_id).update(
        cantidad_recibida=Greatest(F("cantidad_recibida") - linea.cantidad_recibida, Value(CERO))
    )
    eliminacion.al_terminar(("recibido", orden_id), lambda: _estado_de_recibo(orden_id))


def _recalcular_existencia(producto_id: int, eliminacion: Eliminacion) -> None:
    from apps.inventario.models import Producto
    from apps.inventario.services.business_service import KardexService

    existencia = KardexService.recalcular_stock_producto(producto_id)
    eliminacion.aviso("El costo promedio de los productos no se recalcula.")
    if existencia < 0:
        producto = Producto.objects.get(pk=producto_id)
        eliminacion.aviso(
            f"El producto {producto.nombre} queda con existencia negativa ({existencia.normalize():f}): "
            "esa mercancía ya había salido; ajuste el inventario."
        )


def _estado_de_recibo(orden_id: int) -> None:
    from apps.compras.models import OrdenCompra
    from apps.compras.services.crud_service import OrdenCompraCRUDService

    orden = OrdenCompra.objects.filter(pk=orden_id).first()
    if orden is None or orden.estado not in ("PARCIAL", "RECIBIDA"):
        return
    items = list(orden.items.all())
    if items and all(i.cantidad_recibida >= i.cantidad for i in items):
        nuevo = "RECIBIDA"
    elif any(i.cantidad_recibida > 0 for i in items):
        nuevo = "PARCIAL"
    else:
        nuevo = "APROBADA"
    if nuevo != orden.estado:
        OrdenCompraCRUDService.cambiar_estado(orden, nuevo)


def _plantilla(plantilla, eliminacion: Eliminacion) -> None:
    if plantilla.vigente:
        eliminacion.aviso(
            "Es una plantilla vigente: deje otra activa antes de crear documentos de ese tipo."
        )


def conectar() -> None:
    conservar_al_eliminar(
        "compras.OrdenCompra.plantilla", "compras_requisiciones.RequisicionCompra.plantilla"
    )
    antes_de_eliminar("compras.OrdenCompraRequisicion", _vinculo_con_requisicion)
    antes_de_eliminar("compras_requisiciones.RequisicionCompraItem", _item_de_requisicion)
    antes_de_eliminar("compras.OrdenCompra", _orden)
    antes_de_eliminar("compras.RecepcionCompraItem", _linea_recibida)
    antes_de_eliminar("compras.PlantillaOrdenCompra", _plantilla)
