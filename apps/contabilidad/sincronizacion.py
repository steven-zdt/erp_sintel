"""Sincronizacion contable al guardar (decision del usuario 2026-11-23).

Al guardar o borrar un documento con efecto contable se encola la integracion (agrupada: varias
escrituras seguidas producen una sola corrida). Contabilidad sigue LEYENDO los documentos (Modelo Pull).
"""

import logging

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models.signals import post_delete, post_save

logger = logging.getLogger(__name__)

MODELOS = (
    ("facturas", "Factura"),
    ("facturas", "NotaCredito"),
    ("gastos", "DocumentoSoporte"),
    ("empleados", "Devengo"),
    ("empleados", "PeriodoNomina"),
    ("empleados", "LiquidacionPrestacion"),
    ("clientes", "PagoCliente"),
    ("proveedores", "PagoProveedor"),
    ("bancos", "MovimientoBancarioAplicacion"),
    ("contabilidad", "Retencion"),
    ("inventario", "MovimientoInventario"),
)
CLAVE = "contabilidad:sincronizacion-encolada"
ESPERA = 5


def _encolar():
    from apps.contabilidad.tasks import ejecutar_integracion_contable_task

    try:
        if cache.add(CLAVE, 1, timeout=ESPERA):
            ejecutar_integracion_contable_task.apply_async(countdown=ESPERA)
    except Exception:  # sin broker no se impide guardar: lo recoge la corrida periodica
        logger.exception("contabilidad: no se pudo encolar la sincronizacion")


def _documento_cambio(sender, **kwargs):
    if settings.CONTABILIDAD_CONTABILIZACION_AUTOMATICA and not kwargs.get("raw"):
        transaction.on_commit(_encolar)


def conectar():
    from django.apps import apps

    for app, modelo in MODELOS:
        clase = apps.get_model(app, modelo)
        for senal in (post_save, post_delete):
            senal.connect(
                _documento_cambio,
                sender=clase,
                dispatch_uid=f"contab-sync-{app}-{modelo}-{id(senal)}",
                weak=False,
            )
