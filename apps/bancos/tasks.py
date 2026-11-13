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
