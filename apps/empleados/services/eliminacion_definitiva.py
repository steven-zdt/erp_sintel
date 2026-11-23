"""Eliminacion definitiva de nominas y empleados por el ADMIN (decision del usuario 2026-11-23).

Borra el registro sin importar su estado. Antes de borrar guarda una copia JSON en
`PRIVATE_MEDIA_ROOT/empleados_eliminados/` y los asientos contables no se borran: cada uno queda con su
reverso (fecha de hoy, en BORRADOR). Lo aceptado por la DIAN no se puede borrar.
"""

import json
import logging
from pathlib import Path

from django.apps import apps as django_apps
from django.conf import settings
from django.core import serializers
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.empleados.models import (
    Contrato,
    Devengo,
    Empleado,
    LiquidacionPrestacion,
    TransmisionNominaDIAN,
)

logger = logging.getLogger(__name__)


def _motivo(motivo) -> str:
    motivo = str(motivo or "").strip()
    if len(motivo) < 15:
        raise ValidationError({"motivo": "Explique el motivo (minimo 15 caracteres)."})
    return motivo


def _correo(perfil) -> str:
    return getattr(getattr(perfil, "user", None), "email", "") or "ADMIN"


def _guardar_copia(nombre: str, objetos, motivo: str, perfil) -> str:
    carpeta = Path(settings.PRIVATE_MEDIA_ROOT) / "empleados_eliminados"
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / f"{timezone.now():%Y%m%d%H%M%S%f}_{nombre}.json"
    ruta.write_text(
        json.dumps(
            {
                "eliminado_por": _correo(perfil),
                "fecha": timezone.now().isoformat(),
                "motivo": motivo,
                "objetos": json.loads(serializers.serialize("json", objetos)),
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    return ruta.name


def _preparar_devengo(devengo: Devengo) -> None:
    """Reversa el asiento y cierra las solicitudes; rechaza lo aceptado por la DIAN."""
    from apps.contabilidad.integracion.contabilizador import Contabilizador
    from apps.contabilidad.models import AsientoContable
    from apps.empleados.services.business_service import _cancelar_solicitudes_pendientes

    if TransmisionNominaDIAN.objects.filter(devengo=devengo, estado_dian="ACEPTADO").exists():
        raise ValidationError(
            {
                "transmision": f"La DIAN acepto la nomina {devengo.periodo_mes}: emita nota de ajuste."
            }
        )
    asiento = AsientoContable.objects.filter(
        documento_origen_app="empleados",
        documento_origen_modelo="Devengo",
        documento_origen_id=devengo.pk,
        documento_origen_reversado=False,
    ).first()
    if asiento is not None:
        if asiento.estado == "BORRADOR":
            raise ValidationError(
                {"asiento": f"El asiento {asiento.numero} esta en borrador: eliminelo primero."}
            )
        Contabilizador().reversar_asiento(asiento)
        asiento.documento_origen_reversado = True
        asiento.save(update_fields=["documento_origen_reversado"])
    _cancelar_solicitudes_pendientes(devengo.uuid, "La nomina fue eliminada.")


class EliminacionDefinitivaService:
    @staticmethod
    @transaction.atomic
    def nomina(devengo: Devengo, motivo, perfil=None) -> dict:
        motivo = _motivo(motivo)
        devengo = Devengo.objects.select_for_update().get(pk=devengo.pk)
        _preparar_devengo(devengo)
        transmisiones = list(TransmisionNominaDIAN.objects.filter(devengo=devengo))
        copia = _guardar_copia(f"nomina_{devengo.pk}", [devengo, *transmisiones], motivo, perfil)
        devengo.delete()
        logger.warning("[Empleados] %s elimino una nomina; copia %s", _correo(perfil), copia)
        return {"nominas": 1, "copia": copia}

    @staticmethod
    @transaction.atomic
    def empleado(empleado: Empleado, confirmacion, motivo, perfil=None) -> dict:
        motivo = _motivo(motivo)
        empleado = Empleado.objects.select_for_update().get(pk=empleado.pk)
        if str(confirmacion or "").strip() != empleado.numero_documento:
            raise ValidationError({"confirmacion": "Escriba el numero de documento del empleado."})
        tareas = django_apps.get_model("proyectos", "TareaCorta").objects.filter(empleado=empleado)
        if tareas.exists():
            raise ValidationError(
                {"tareas": "Tiene tareas asignadas en proyectos: reasignelas primero."}
            )
        devengos = list(Devengo.objects.select_for_update().filter(empleado=empleado))
        for devengo in devengos:
            _preparar_devengo(devengo)
        contratos = list(Contrato.objects.filter(empleado=empleado))
        liquidaciones = list(LiquidacionPrestacion.objects.filter(empleado=empleado))
        transmisiones = list(TransmisionNominaDIAN.objects.filter(devengo__in=devengos))
        copia = _guardar_copia(
            f"empleado_{empleado.pk}",
            [empleado, *contratos, *devengos, *liquidaciones, *transmisiones],
            motivo,
            perfil,
        )
        LiquidacionPrestacion.objects.filter(empleado=empleado).delete()
        Devengo.objects.filter(empleado=empleado).delete()
        Contrato.objects.filter(empleado=empleado).delete()
        empleado.delete()
        logger.warning("[Empleados] %s elimino un empleado; copia %s", _correo(perfil), copia)
        return {
            "nominas": len(devengos),
            "liquidaciones": len(liquidaciones),
            "contratos": len(contratos),
            "copia": copia,
        }
