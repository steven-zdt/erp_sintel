"""Lo que Contabilidad deshace cuando se elimina un documento en cascada: sus asientos y sus retenciones."""

from apps.core.eliminacion import CUALQUIERA, Eliminacion, antes_de_eliminar


def _del_documento(objeto, eliminacion: Eliminacion) -> None:
    from apps.contabilidad.models import Retencion
    from apps.contabilidad.services.business_service import ContabilidadBusinessService
    from apps.perfil.services.crud_service import PerfilCRUDService

    app, modelo = objeto._meta.app_label, type(objeto).__name__
    usuario = eliminacion.usuario
    perfil = PerfilCRUDService.perfil_de(usuario) if usuario is not None else None
    # Sin reversos, tambien en un periodo cerrado (queda anotado alli).
    for borrado in ContabilidadBusinessService.eliminar_asientos_de_origen(
        app, modelo, objeto.pk, eliminacion.motivo, perfil
    ):
        eliminacion.anotar(borrado)
    for retencion in Retencion.objects.filter(
        documento_origen_app=app, documento_origen_modelo=modelo, documento_origen_id=objeto.pk
    ):
        eliminacion.eliminar(retencion)


def conectar() -> None:
    antes_de_eliminar(CUALQUIERA, _del_documento)
