"""
Eliminacion en cascada de cotizaciones (decision del usuario 2026-11-30): borrar una cotizacion, en cualquier
estado, borra sus items, soportes, historial y vinculos con solicitudes de compra; la factura, la venta y el proyecto
que la usaban se conservan sin el vinculo. Borrar una plantilla conserva las cotizaciones (usan su copia).
"""

from apps.core.eliminacion import Eliminacion, antes_de_eliminar, conservar_al_eliminar


def _cotizacion(cotizacion, eliminacion: Eliminacion) -> None:
    from apps.facturas.models import Factura
    from apps.ventas.models import Venta

    facturas = Factura.objects.filter(cotizacion_uuid=cotizacion.uuid).update(
        cotizacion_uuid=None, cotizacion_numero=""
    )
    if facturas:
        eliminacion.aviso(f"Se conservan {facturas} factura(s), sin la cotización.")
    ventas = Venta.objects.filter(cotizacion_uuid=cotizacion.uuid).update(cotizacion_uuid=None)
    if ventas:
        eliminacion.aviso(f"Se conservan {ventas} venta(s), sin la cotización.")
    if cotizacion.estado == "APROBADA":
        eliminacion.aviso("La cotización estaba aprobada por el cliente.")


def _plantilla(plantilla, eliminacion: Eliminacion) -> None:
    if plantilla.activa:
        eliminacion.aviso("Es la plantilla vigente: deje otra activa antes de crear cotizaciones.")


def conectar() -> None:
    conservar_al_eliminar("proyectos.Proyecto.cotizacion")
    antes_de_eliminar("cotizaciones.Cotizacion", _cotizacion)
    antes_de_eliminar("cotizaciones.PlantillaCotizacion", _plantilla)
