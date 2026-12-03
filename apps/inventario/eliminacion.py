"""
Al eliminar en cascada un documento se borran los movimientos de inventario que genero (cualquier app) y se
recalcula la existencia; puede quedar negativa, con aviso (decision del usuario 2026-11-30).
"""

from apps.core.eliminacion import CUALQUIERA, Eliminacion, antes_de_eliminar, conservar_al_eliminar


def _del_documento(objeto, eliminacion: Eliminacion) -> None:
    from apps.inventario.models import MovimientoInventario

    for movimiento in MovimientoInventario.objects.filter(
        documento_origen_app=objeto._meta.app_label,
        documento_origen_modelo=type(objeto).__name__,
        documento_origen_id=objeto.pk,
    ):
        eliminacion.eliminar(movimiento)


def _movimiento(movimiento, eliminacion: Eliminacion) -> None:
    producto_id = movimiento.producto_id
    if producto_id:
        eliminacion.al_terminar(
            ("existencia", producto_id), lambda: _recalcular(producto_id, eliminacion)
        )


def _recalcular(producto_id: int, eliminacion: Eliminacion) -> None:
    from apps.inventario.models import Producto
    from apps.inventario.services.business_service import KardexService

    producto = Producto.objects.filter(pk=producto_id).first()
    if producto is None:  # el producto tambien se elimino
        return
    existencia = KardexService.recalcular_stock_producto(producto_id)
    eliminacion.aviso("El costo promedio de los productos no se recalcula.")
    if existencia < 0:
        eliminacion.aviso(
            f"El producto {producto.nombre} queda con existencia negativa ({existencia.normalize():f}): "
            "esa mercancía ya había salido; ajuste el inventario."
        )


def _producto(producto, eliminacion: Eliminacion) -> None:
    if producto.activo:
        eliminacion.aviso("El producto estaba activo.")
    if producto.stock_actual:
        eliminacion.aviso(f"Se borra con existencia de {producto.stock_actual.normalize():f}.")


def _servicio(servicio, eliminacion: Eliminacion) -> None:
    if servicio.activo:
        eliminacion.aviso("El servicio estaba activo.")


def _activo(activo, eliminacion: Eliminacion) -> None:
    from apps.inventario.models import ActivoFijo

    if activo.estado not in (ActivoFijo.Estado.BAJA, ActivoFijo.Estado.VENDIDO):
        eliminacion.aviso("El activo fijo estaba en uso.")


def _categoria(categoria, eliminacion: Eliminacion) -> None:
    from apps.inventario.models import ActivoFijo, Producto, Servicio

    total = sum(
        modelo.objects.filter(categoria=categoria).count()
        for modelo in (Producto, Servicio, ActivoFijo)
    )
    if total:
        eliminacion.aviso(
            f"Se conservan {total} producto(s), servicio(s) o activo(s), sin categoría."
        )


def _plantilla(plantilla, eliminacion: Eliminacion) -> None:
    if plantilla.activa:
        eliminacion.aviso(
            "Es la plantilla vigente: deje otra activa antes de registrar movimientos."
        )


def conectar() -> None:
    conservar_al_eliminar(
        "ventas.ItemVenta.producto",
        "ventas.ItemVenta.servicio",
        "proyectos.Proyecto.servicio_asociado",
    )
    antes_de_eliminar("inventario.Producto", _producto)
    antes_de_eliminar("inventario.Servicio", _servicio)
    antes_de_eliminar("inventario.ActivoFijo", _activo)
    antes_de_eliminar("inventario.CategoriaItem", _categoria)
    antes_de_eliminar("inventario.PlantillaMovimiento", _plantilla)
    antes_de_eliminar(CUALQUIERA, _del_documento)
    antes_de_eliminar("inventario.MovimientoInventario", _movimiento)
