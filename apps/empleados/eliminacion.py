"""
Lo que Empleados deshace al eliminar en cascada (decision del usuario 2026-11-30): el abono al prestamo de
cada nomina y liquidacion, y el asiento del pago del periodo. Lo pagado o aceptado por la DIAN tambien se
elimina, con aviso.
"""

from decimal import Decimal

from rest_framework.exceptions import ValidationError

from apps.core.eliminacion import Eliminacion, antes_de_eliminar

CERO = Decimal("0")


def _rehacer_pago_del_periodo(periodo_id: int, eliminacion: Eliminacion) -> None:
    """El pago de un periodo es un solo asiento: se genera de nuevo con las nominas que quedan."""
    from apps.contabilidad.services.business_service import ContabilidadBusinessService
    from apps.perfil.services.crud_service import PerfilCRUDService

    origen = ("empleados", "PeriodoNomina", periodo_id)
    servicio = ContabilidadBusinessService()
    if not servicio.tiene_asiento_de_origen(*origen):
        return
    usuario = eliminacion.usuario
    perfil = PerfilCRUDService.perfil_de(usuario) if usuario is not None else None
    try:
        servicio.recrear_asiento_de_origen(*origen, usuario=perfil)
        eliminacion.aviso(
            "El asiento del pago del periodo se genera de nuevo con las nóminas que quedan."
        )
    except ValidationError:  # no queda nada que pagar
        for borrado in servicio.eliminar_asientos_de_origen(*origen, eliminacion.motivo, perfil):
            eliminacion.anotar(borrado)


def _nomina(devengo, eliminacion: Eliminacion) -> None:
    from apps.empleados.services.crud_service import DevengoCRUDService

    if devengo.estado_pago == "PAGADO":
        eliminacion.aviso(
            "Hay nóminas pagadas: eliminarlas no devuelve el dinero ni cambia lo reportado a la PILA."
        )
    DevengoCRUDService.ajustar_prestamo(devengo, CERO)
    devengo.refresh_from_db()
    periodo_id = devengo.periodo_id
    if periodo_id and not eliminacion.incluye("empleados.PeriodoNomina", periodo_id):
        eliminacion.al_terminar(
            ("pago-periodo", periodo_id),
            lambda: _rehacer_pago_del_periodo(periodo_id, eliminacion),
        )


def _liquidacion(liquidacion, eliminacion: Eliminacion) -> None:
    """La definitiva pagada habia saldado el prestamo del contrato: se le devuelve lo descontado."""
    from apps.empleados.models import Contrato
    from apps.empleados.services.prima_nomina_service import LiquidacionNominaService

    if liquidacion.devengo_id:
        # La liquidacion va en una nomina: se le resta su valor (y se rehace su asiento si ya estaba contabilizada).
        LiquidacionNominaService.quitar(liquidacion, forzar=True)
        eliminacion.aviso("La liquidación se saca de la nómina donde iba y su neto a pagar baja.")
    if liquidacion.estado != "PAGADO":
        return
    eliminacion.aviso("Hay liquidaciones pagadas: eliminarlas no devuelve el dinero.")
    if liquidacion.tipo_liquidacion != "LIQUIDACION_DEFINITIVA":
        return
    if eliminacion.incluye("empleados.Contrato", liquidacion.contrato_id):
        return
    descontado = liquidacion.otras_deducciones
    sin_cubrir = min(max(-liquidacion.valor_total, CERO), descontado)
    if descontado != sin_cubrir:
        contrato = Contrato.objects.select_for_update().get(pk=liquidacion.contrato_id)
        contrato.prestamos_empresa += descontado - sin_cubrir
        contrato.save(update_fields=["prestamos_empresa", "updated_at"])
        eliminacion.aviso("El préstamo descontado en la liquidación vuelve al saldo del contrato.")


def _transmision(transmision, eliminacion: Eliminacion) -> None:
    if transmision.estado_dian == "ACEPTADO":
        eliminacion.aviso(
            "La DIAN aceptó documentos de nómina incluidos: eliminarlos aquí no los anula en la DIAN."
        )


def conectar() -> None:
    antes_de_eliminar("empleados.Devengo", _nomina)
    antes_de_eliminar("empleados.LiquidacionPrestacion", _liquidacion)
    antes_de_eliminar("empleados.TransmisionNominaDIAN", _transmision)
