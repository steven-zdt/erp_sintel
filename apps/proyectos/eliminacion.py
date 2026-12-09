"""
Eliminacion en cascada de proyectos (decision del usuario 2026-11-30): borrar un proyecto, en cualquier fase,
borra su presupuesto, costos, inversiones, tareas, pedidos, equipo, documentos e historial; las ordenes de
compra, requisiciones, ventas, gastos y servicios que lo referian se conservan sin el vinculo. Borrar una
plantilla conserva los proyectos (usan su copia).
"""

from apps.core.eliminacion import Eliminacion, antes_de_eliminar


def _proyecto(proyecto, eliminacion: Eliminacion) -> None:
    from apps.compras.models import OrdenCompra
    from apps.compras.requisiciones.models import RequisicionCompra
    from apps.gastos.models import DocumentoSoporte
    from apps.inventario.models import HistorialServicio
    from apps.ventas.models import Venta

    for modelo, nombre in (
        (OrdenCompra, "orden(es) de compra"),
        (RequisicionCompra, "solicitud de compra(es)"),
        (Venta, "venta(s)"),
    ):
        cantidad = modelo.objects.filter(proyecto=proyecto).count()
        if cantidad:
            eliminacion.aviso(f"Se conservan {cantidad} {nombre}, sin el proyecto.")
    for modelo, nombre in ((DocumentoSoporte, "gasto(s)"), (HistorialServicio, "servicio(s)")):
        cantidad = modelo.objects.filter(proyecto_uuid=proyecto.uuid).update(proyecto_uuid=None)
        if cantidad:
            eliminacion.aviso(f"Se conservan {cantidad} {nombre}, sin el proyecto.")
    if proyecto.fase_actual != "BORRADOR":
        eliminacion.aviso(f"El proyecto estaba en fase {proyecto.fase_actual}.")


def _plantilla(plantilla, eliminacion: Eliminacion) -> None:
    if plantilla.activa:
        eliminacion.aviso("Es la plantilla vigente: deje otra activa antes de crear proyectos.")


def conectar() -> None:
    antes_de_eliminar("proyectos.Proyecto", _proyecto)
    antes_de_eliminar("proyectos.PlantillaProyecto", _plantilla)
