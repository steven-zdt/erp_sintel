"""
Eliminacion en cascada de ventas: la factura se conserva salvo que sea ella la que se elimina; la salida de
inventario la quita Inventario y las retenciones y asientos, Contabilidad. Una resolucion o plantilla borrada
no borra sus ventas.
"""

from apps.core.eliminacion import Eliminacion, antes_de_eliminar, conservar_al_eliminar


def _venta(venta, eliminacion: Eliminacion) -> None:
    factura_id = venta.factura_asociada_id
    if factura_id and not eliminacion.incluye("facturas.Factura", factura_id):
        eliminacion.aviso("Las facturas de las ventas eliminadas se conservan.")


def _carga_de_nota(carga, eliminacion: Eliminacion) -> None:
    """Eliminar la nota desde Ventas elimina la nota credito, no solo el registro de su carga."""
    if carga.nota_credito_id:
        eliminacion.eliminar(carga.nota_credito)


def _plantilla(plantilla, eliminacion: Eliminacion) -> None:
    if plantilla.activa:
        eliminacion.aviso("Es la plantilla vigente: deje otra activa antes de crear ventas.")


def conectar() -> None:
    conservar_al_eliminar("ventas.Venta.resolucion")
    antes_de_eliminar("ventas.Venta", _venta)
    antes_de_eliminar("ventas.CargaNotaCredito", _carga_de_nota)
    antes_de_eliminar("ventas.PlantillaVenta", _plantilla)
