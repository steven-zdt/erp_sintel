import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name="apps.bancos.tasks.proponer_correlaciones_diario")
def proponer_correlaciones_diario() -> dict:
    """
    Actualiza cada dia la bandeja de propuestas de correlacion (decision del usuario 2026-11-12, tras el piloto
    de la Fase 7). Es lo mismo que el boton «Actualizar propuestas»: el motor PROPONE y no aplica nada; cada
    propuesta la sigue confirmando y aplicando una persona. Idempotente (misma evidencia = misma propuesta).
    """
    from apps.bancos.services.correlacion_propuestas_service import (
        CorrelacionPropuestasService,
        LoteEnCurso,
    )

    try:
        lote = CorrelacionPropuestasService.proponer(origen="TAREA")
    except LoteEnCurso:
        logger.info("correlacion.proponer_diario omitido: ya hay un lote en curso")
        return {"omitido": "lote_en_curso"}
    logger.info("correlacion.proponer_diario lote=%s %s", lote.uuid, lote.resumen)
    return {"lote": str(lote.uuid), **lote.resumen}


@shared_task(name="apps.bancos.tasks.proponer_egresos_diario")
def proponer_egresos_diario() -> dict:
    """
    Actualiza cada dia la bandeja de propuestas de EGRESOS (debitos del extracto -> pago a proveedores;
    decision del usuario 2026-11-13). Es lo mismo que el boton «Actualizar propuestas de egresos»: el motor
    SOLO PROPONE (no confirma, no aplica, no crea pagos); una persona revisa cada propuesta. Idempotente (misma
    evidencia = misma propuesta) y deja obsoleta la que ya no se explica de forma unica.
    """
    from django.core.cache import cache

    from apps.bancos.services.correlacion_egresos_service import CorrelacionEgresosService

    # Una sola corrida de la tarea a la vez; el candado vence solo si el proceso muere.
    if not cache.add("bancos:proponer_egresos:candado", "1", timeout=600):
        logger.info("egresos.proponer_diario omitido: ya hay una corrida en curso")
        return {"omitido": "corrida_en_curso"}
    try:
        salida = CorrelacionEgresosService.proponer(perfil=None, dry_run=False)
    finally:
        cache.delete("bancos:proponer_egresos:candado")
    resumen = {
        "creadas": salida["creadas"],
        "actualizadas": salida["actualizadas"],
        "obsoletas": salida["obsoletas"],
        **salida["resumen"],
    }
    logger.info("egresos.proponer_diario %s", resumen)
    return resumen
