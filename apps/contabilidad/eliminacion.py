"""Lo que Contabilidad deshace cuando se elimina un documento en cascada: sus asientos y sus retenciones."""

from apps.core.eliminacion import (
    CUALQUIERA,
    Eliminacion,
    antes_de_eliminar,
    reemplazar_eliminacion,
)


def _del_documento(objeto, eliminacion: Eliminacion) -> None:
    from apps.contabilidad.models import AsientoContable, Retencion
    from apps.contabilidad.services.business_service import ContabilidadBusinessService
    from apps.contabilidad.services.periodo_service import ORIGEN_MOVIMIENTO_BANCARIO
    from apps.perfil.services.crud_service import PerfilCRUDService

    app, modelo = objeto._meta.app_label, type(objeto).__name__
    usuario = eliminacion.usuario
    perfil = PerfilCRUDService.perfil_de(usuario) if usuario is not None else None
    # Sin reversos, tambien en un periodo cerrado (queda anotado alli).
    for borrado in ContabilidadBusinessService.eliminar_asientos_de_origen(
        app, modelo, objeto.pk, eliminacion.motivo, perfil
    ):
        eliminacion.anotar(borrado)
        if (app, modelo) == ORIGEN_MOVIMIENTO_BANCARIO and isinstance(borrado, AsientoContable):
            _avisar_asientos_de_banco(eliminacion)
    for retencion in Retencion.objects.filter(
        documento_origen_app=app, documento_origen_modelo=modelo, documento_origen_id=objeto.pk
    ):
        eliminacion.eliminar(retencion)


def _avisar_asientos_de_banco(eliminacion: Eliminacion) -> None:
    """Los asientos cargados desde el extracto no tienen extractor: borrados, no vuelven a generarse."""
    eliminacion.datos["asientos_de_banco"] = eliminacion.datos.get("asientos_de_banco", 0) + 1
    eliminacion.al_terminar(
        "asientos_de_banco",
        lambda: eliminacion.aviso(
            f"Se borran {eliminacion.datos['asientos_de_banco']} asiento(s) cargados desde movimientos "
            "del banco: no se pueden volver a generar (quedan en la copia)."
        ),
    )


def _asiento(asiento, eliminacion: Eliminacion) -> None:
    """Un asiento se borra completo (con sus movimientos e impuestos) por el servicio del libro: tambien en
    un periodo cerrado, donde queda anotado, y actualizando el cierre anual. Si viene de un documento se van
    tambien los que dependen de el. Sin reversos (decision del usuario 2026-11-27)."""
    from apps.contabilidad.models import AsientoContable
    from apps.contabilidad.services.business_service import (
        MOTIVO_ELIMINADO,
        ContabilidadBusinessService,
    )
    from apps.perfil.services.crud_service import PerfilCRUDService

    actual = AsientoContable.objects.filter(pk=asiento.pk).first()
    if actual is None:
        return
    usuario = eliminacion.usuario
    perfil = PerfilCRUDService.perfil_de(usuario) if usuario is not None else None
    servicio = ContabilidadBusinessService
    if actual.documento_origen_id:
        borrados = servicio.eliminar_asientos_de_origen(
            actual.documento_origen_app,
            actual.documento_origen_modelo,
            actual.documento_origen_id,
            eliminacion.motivo or MOTIVO_ELIMINADO,
            perfil,
        )
    else:
        borrados = servicio._borrar_asientos(
            [actual], eliminacion.motivo or MOTIVO_ELIMINADO, perfil
        )
        servicio._actualizar_cierres(borrados)
    for borrado in borrados:
        eliminacion.marcar(borrado)
        eliminacion.anotar(borrado)
    if len(borrados) > 1 and any(
        isinstance(b, AsientoContable) and b.pk != actual.pk for b in borrados
    ):
        eliminacion.aviso("Se borran tambien los asientos que dependian del asiento.")


def _linea_de_asiento(linea, eliminacion: Eliminacion) -> None:
    """Un movimiento nunca se borra suelto (descuadra): se borra el asiento completo."""
    eliminacion.aviso("Se borran asientos completos: un movimiento no se borra suelto.")
    eliminacion.eliminar(linea.asiento)


def _cuenta(cuenta, eliminacion: Eliminacion) -> None:
    """Las subcuentas dependen de su cuenta padre: se van con ella."""
    hijas = list(cuenta.cuentas_hijas.all())
    if hijas:
        eliminacion.aviso(f"Se borran tambien {len(hijas)} subcuenta(s).")
    for hija in hijas:
        eliminacion.eliminar(hija)


def _linea_de_plantilla(linea, eliminacion: Eliminacion) -> None:
    eliminacion.aviso("Una plantilla contable queda sin la linea de la cuenta eliminada: revisela.")


def _periodo(periodo, eliminacion: Eliminacion) -> None:
    """Un periodo se borra con sus asientos y su bitacora de cierres, tambien si esta cerrado (la guarda de
    periodos cerrados solo lo permite aqui, con la reapertura autorizada)."""
    from apps.contabilidad.guarda import reapertura_autorizada

    if periodo.estado == "CERRADO":
        eliminacion.aviso(
            "El periodo estaba cerrado: se borran sus asientos y su historial de cierres."
        )
    for asiento in list(periodo.asientos.all()):
        eliminacion.eliminar(asiento)
    for anotacion in list(periodo.bitacora.all()):
        eliminacion.eliminar(anotacion)
    with reapertura_autorizada():
        eliminacion.anotar(periodo)
        type(periodo)._base_manager.filter(pk=periodo.pk).delete()


def conectar() -> None:
    reemplazar_eliminacion("contabilidad.AsientoContable", _asiento)
    reemplazar_eliminacion("contabilidad.MovimientoContable", _linea_de_asiento)
    reemplazar_eliminacion("contabilidad.ImpuestoDocumento", _linea_de_asiento)
    antes_de_eliminar("contabilidad.CuentaContable", _cuenta)
    antes_de_eliminar("contabilidad.LineaPlantilla", _linea_de_plantilla)
    reemplazar_eliminacion("contabilidad.PeriodoContable", _periodo)
    antes_de_eliminar(CUALQUIERA, _del_documento)
