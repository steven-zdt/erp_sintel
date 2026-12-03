"""
Eliminacion en cascada de gastos (decisiones del usuario 2026-11-30): borrar un gasto borra su contabilidad,
retenciones y pagos aplicados; borrar una resolucion DIAN conserva sus gastos, que mantienen el numero sin la
resolucion; borrar una plantilla conserva los gastos.
"""

from apps.core.eliminacion import Eliminacion, antes_de_eliminar


def _gasto(gasto, eliminacion: Eliminacion) -> None:
    if gasto.movimiento_inventario_uuid:
        eliminacion.aviso("El movimiento de inventario vinculado se conserva.")
    proyecto_uuid = gasto.proyecto_uuid
    if proyecto_uuid:
        eliminacion.al_terminar(("proyecto", proyecto_uuid), lambda: _recalcular(proyecto_uuid))


def _recalcular(proyecto_uuid) -> None:
    from apps.gastos.services.business_service import _recalcular_proyecto

    _recalcular_proyecto(proyecto_uuid)


def _resolucion(resolucion, eliminacion: Eliminacion) -> None:
    from apps.gastos.models import DocumentoSoporte
    from apps.gastos.services.crud_service import ResolucionCRUDService

    cantidad = DocumentoSoporte.objects.filter(resolucion_dian=resolucion).update(
        prefijo_conservado=resolucion.prefijo, resolucion_dian=None
    )
    if cantidad:
        eliminacion.aviso(
            f"Se conservan {cantidad} gasto(s) con su número, sin la resolución DIAN."
        )
    if resolucion.vigente:
        eliminacion.aviso(
            "Es la resolución vigente: registre otra antes de crear documentos soporte."
        )
    eliminacion.al_terminar("resolucion_vigente", ResolucionCRUDService._invalidar_cache_vigente)


def _plantilla(plantilla, eliminacion: Eliminacion) -> None:
    if plantilla.activa:
        eliminacion.aviso("Es la plantilla vigente: deje otra activa antes de crear gastos.")


def conectar() -> None:
    antes_de_eliminar("gastos.DocumentoSoporte", _gasto)
    antes_de_eliminar("gastos.ResolucionDIAN", _resolucion)
    antes_de_eliminar("gastos.PlantillaGasto", _plantilla)
