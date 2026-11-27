"""
Guarda unica de los periodos cerrados (auditoria contable CTB-03, 2026-11-27).

Antes el cierre solo se respetaba en los servicios: un script con `AsientoContable.objects.create` escribia en
un mes cerrado, y otro lo reabria con `.update(estado="ABIERTO")`. Ahora la regla vive junto al modelo:

- Un asiento, sus movimientos y sus impuestos no se crean, cambian ni borran si la fecha cae en un periodo
  CERRADO, salvo dentro de `periodo_cerrado_autorizado(...)`. Solo lo abren las operaciones que el usuario
  decidio permitir en meses cerrados: eliminar y generar de nuevo (quedan anotadas) y el cierre anual.
- Un periodo CERRADO no cambia de estado ni de fechas, ni se borra, salvo dentro de `reapertura_autorizada()`,
  que usa la reapertura formal (con motivo y bitacora).

Cubre `save`, `delete` (tambien en cascada y por queryset), `update`, `bulk_create` y `bulk_update`. No cubre
SQL directo ni las cargas `raw` (restaurar un respaldo).
"""

from contextlib import contextmanager
from contextvars import ContextVar

from django.apps import apps as django_apps
from django.db import models
from django.db.models.signals import pre_delete, pre_save
from rest_framework.exceptions import ValidationError

_escritura = ContextVar("contabilidad_periodo_cerrado_autorizado", default=False)
_reapertura = ContextVar("contabilidad_reapertura_autorizada", default=False)
CAMPOS_PROTEGIDOS_PERIODO = ("estado", "fecha_inicio", "fecha_fin")


@contextmanager
def _activar(variable):
    token = variable.set(True)
    try:
        yield
    finally:
        variable.reset(token)


def periodo_cerrado_autorizado():
    """Permite escribir en el libro de un periodo cerrado. Quien lo usa deja constancia de por que."""
    return _activar(_escritura)


def reapertura_autorizada():
    """Permite cambiar un periodo cerrado. Solo para la reapertura formal y la limpieza de pruebas."""
    return _activar(_reapertura)


def exigir_periodos_abiertos(fechas) -> None:
    """Rechaza la operacion si alguna de las fechas cae en un periodo cerrado y nadie la autorizo."""
    if _escritura.get():
        return
    Periodo = django_apps.get_model("contabilidad", "PeriodoContable")
    for fecha in {f for f in fechas if f}:
        cerrado = (
            Periodo.objects.filter(estado="CERRADO", fecha_inicio__lte=fecha, fecha_fin__gte=fecha)
            .values_list("periodo", flat=True)
            .first()
        )
        if cerrado:
            raise ValidationError(
                {
                    "periodo": f"El periodo {cerrado} esta cerrado: el libro de ese mes no admite cambios."
                }
            )


def _fechas_de_asientos(ids) -> list:
    Asiento = django_apps.get_model("contabilidad", "AsientoContable")
    return list(
        Asiento.objects.filter(pk__in=[i for i in ids if i])
        .order_by()
        .values_list("fecha", flat=True)
    )


# ------------------------------------------------------------------ querysets (no disparan signals)
class AsientoQuerySet(models.QuerySet):
    def update(self, **cambios):
        if not _escritura.get():
            exigir_periodos_abiertos(
                [*self.order_by().values_list("fecha", flat=True).distinct(), cambios.get("fecha")]
            )
        return super().update(**cambios)

    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        exigir_periodos_abiertos(o.fecha for o in objs)
        return super().bulk_create(objs, *args, **kwargs)


class LineaQuerySet(models.QuerySet):
    """Movimientos e impuestos: su fecha es la del asiento."""

    def update(self, **cambios):
        if not _escritura.get():
            destino = cambios.get("asiento") or cambios.get("asiento_id")
            ids = set(self.order_by().values_list("asiento_id", flat=True).distinct())
            ids.add(getattr(destino, "pk", destino))
            exigir_periodos_abiertos(_fechas_de_asientos(ids))
        return super().update(**cambios)

    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        if not _escritura.get():
            exigir_periodos_abiertos(_fechas_de_asientos({o.asiento_id for o in objs}))
        return super().bulk_create(objs, *args, **kwargs)


class PeriodoQuerySet(models.QuerySet):
    def update(self, **cambios):
        reabre = cambios.get("estado", "CERRADO") != "CERRADO"
        mueve = any(c in cambios for c in ("fecha_inicio", "fecha_fin"))
        if (reabre or mueve) and not _reapertura.get() and self.filter(estado="CERRADO").exists():
            raise _periodo_protegido()
        return super().update(**cambios)


def _periodo_protegido() -> ValidationError:
    return ValidationError(
        {
            "periodo": "Un periodo cerrado no se modifica ni se elimina: use la reapertura "
            "(con motivo) en la pestaña de periodos."
        }
    )


# ------------------------------------------------------------------ signals (save y delete)
def _guardar_asiento(sender, instance, raw=False, **kwargs):
    if raw or _escritura.get():
        return
    fechas = [instance.fecha]
    if instance.pk:
        fechas += _fechas_de_asientos([instance.pk])  # tambien la que tenia
    exigir_periodos_abiertos(fechas)


def _borrar_asiento(sender, instance, **kwargs):
    if not _escritura.get():
        exigir_periodos_abiertos([instance.fecha])


def _guardar_linea(sender, instance, raw=False, **kwargs):
    if raw or _escritura.get():
        return
    ids = {instance.asiento_id}
    if instance.pk:
        ids.update(sender.objects.filter(pk=instance.pk).values_list("asiento_id", flat=True))
    exigir_periodos_abiertos(_fechas_de_asientos(ids))


def _borrar_linea(sender, instance, **kwargs):
    if not _escritura.get():
        exigir_periodos_abiertos(_fechas_de_asientos([instance.asiento_id]))


def _guardar_periodo(sender, instance, raw=False, **kwargs):
    if raw or _reapertura.get() or not instance.pk:
        return
    antes = sender.objects.filter(pk=instance.pk).values(*CAMPOS_PROTEGIDOS_PERIODO).first()
    if antes and antes["estado"] == "CERRADO":
        if any(str(getattr(instance, c)) != str(antes[c]) for c in CAMPOS_PROTEGIDOS_PERIODO):
            raise _periodo_protegido()


def _borrar_periodo(sender, instance, **kwargs):
    if not _reapertura.get() and instance.estado == "CERRADO":
        raise _periodo_protegido()


def conectar() -> None:
    reglas = (
        ("AsientoContable", _guardar_asiento, _borrar_asiento),
        ("MovimientoContable", _guardar_linea, _borrar_linea),
        ("ImpuestoDocumento", _guardar_linea, _borrar_linea),
        ("PeriodoContable", _guardar_periodo, _borrar_periodo),
    )
    for nombre, al_guardar, al_borrar in reglas:
        modelo = django_apps.get_model("contabilidad", nombre)
        pre_save.connect(al_guardar, sender=modelo, dispatch_uid=f"guarda_save_{nombre}")
        pre_delete.connect(al_borrar, sender=modelo, dispatch_uid=f"guarda_delete_{nombre}")
