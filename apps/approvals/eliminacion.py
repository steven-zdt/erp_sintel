"""Al eliminar un documento se cierran sus solicitudes pendientes en el Centro de Aprobaciones."""

from apps.core.eliminacion import CUALQUIERA, Eliminacion, antes_de_eliminar


def _cerrar_solicitudes(objeto, eliminacion: Eliminacion) -> None:
    from apps.approvals.services.business_service import ApprovalBusinessService

    identificador = getattr(objeto, "uuid", None)
    if identificador:
        ApprovalBusinessService.cancelar_pendientes_de_documento(
            identificador, "El documento fue eliminado."
        )


def conectar() -> None:
    antes_de_eliminar(CUALQUIERA, _cerrar_solicitudes)
