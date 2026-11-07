"""Ejercicios anuales: seleccion, resolucion por request, filtro por fecha y creacion.

El ejercicio de un registro se deriva de su fecha de negocio (sin columna `ejercicio`).
"""

import calendar
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .corte_saldos import fecha_corte_saldos_iniciales
from .models import Ejercicio

SESSION_KEY = "ejercicio_uuid"
HEADER = "HTTP_X_EJERCICIO"
PARAM = "ejercicio"
TODOS = "todos"

MESES = [
    "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
    "Septiembre", "Octubre", "Noviembre", "Diciembre",
]  # fmt: skip


# --- Lecturas ---------------------------------------------------------------------------------
def listar_ejercicios():
    return list(Ejercicio.objects.order_by("-anio"))


def ejercicio_de_fecha(fecha: date) -> Ejercicio | None:
    return Ejercicio.objects.filter(fecha_inicio__lte=fecha, fecha_fin__gte=fecha).first()


def ejercicio_de_hoy() -> Ejercicio | None:
    return ejercicio_de_fecha(timezone.localdate()) or Ejercicio.objects.order_by("-anio").first()


def _por_ref(ref) -> Ejercicio | None:
    """Busca por anio (2025) o por uuid; None si no existe o el formato es invalido."""
    ref = str(ref or "").strip()
    if not ref:
        return None
    if ref.isdigit():
        return Ejercicio.objects.filter(anio=int(ref)).first()
    try:
        return Ejercicio.objects.filter(uuid=ref).first()
    except ValidationError, ValueError:
        return None


def ejercicio_de_request(request) -> Ejercicio | None:
    """Ejercicio de trabajo: ?ejercicio= > cabecera X-Ejercicio > sesion > el de hoy.

    Devuelve None cuando se pide explicitamente `todos` (consulta entre años).
    """
    pedido = request.GET.get(PARAM) or request.META.get(HEADER)
    if pedido:
        if str(pedido).strip().lower() == TODOS:
            return None
        encontrado = _por_ref(pedido)
        if encontrado:
            return encontrado
    session = getattr(request, "session", None)
    if session is not None:
        elegido = _por_ref(session.get(SESSION_KEY))
        if elegido:
            return elegido
    return ejercicio_de_hoy()


def filtrar_por_ejercicio(qs, ejercicio: Ejercicio | None, campo: str = "fecha"):
    """Restringe un queryset al rango del ejercicio. `__date` si el campo es DateTimeField."""
    if ejercicio is None:
        return qs
    model_field = qs.model._meta.get_field(campo.split("__")[0])
    sufijo = "__date" if model_field.get_internal_type() == "DateTimeField" else ""
    return qs.filter(
        **{
            f"{campo}{sufijo}__gte": ejercicio.fecha_inicio,
            f"{campo}{sufijo}__lte": ejercicio.fecha_fin,
        }
    )


def elegir_en_sesion(request, ejercicio: Ejercicio) -> None:
    request.session[SESSION_KEY] = str(ejercicio.uuid)


# --- Creacion ---------------------------------------------------------------------------------
@transaction.atomic
def crear_ejercicio(
    *,
    anio: int,
    tratamiento_contable: str,
    fecha_inicio: date | None = None,
    fecha_fin: date | None = None,
    estado: str | None = None,
    observaciones: str = "",
    perfil=None,
) -> Ejercicio:
    """Crea un ejercicio validando año unico, sin solapamiento y coherencia con el corte.

    Si CONTABILIZA crea sus 12 periodos contables mensuales; si SOLO_CONSULTA no crea ninguno
    (asi el Pull no puede contabilizarlo).
    """
    if not 2000 <= int(anio) <= 2100:
        raise ValidationError({"anio": "El año debe estar entre 2000 y 2100."})
    if tratamiento_contable not in Ejercicio.Tratamiento.values:
        raise ValidationError({"tratamiento_contable": "Tratamiento invalido."})
    inicio = fecha_inicio or date(int(anio), 1, 1)
    fin = fecha_fin or date(int(anio), 12, 31)
    if fin < inicio:
        raise ValidationError({"fecha_fin": "La fecha final no puede ser anterior a la inicial."})
    if Ejercicio.objects.filter(anio=anio).exists():
        raise ValidationError({"anio": f"Ya existe el ejercicio {anio}."})
    if Ejercicio.objects.filter(fecha_inicio__lte=fin, fecha_fin__gte=inicio).exists():
        raise ValidationError({"fecha_inicio": "El rango se solapa con otro ejercicio."})
    if (
        tratamiento_contable == Ejercicio.Tratamiento.SOLO_CONSULTA
        and fin > fecha_corte_saldos_iniciales()
    ):
        raise ValidationError(
            {
                "tratamiento_contable": "Un ejercicio de solo consulta debe terminar en o antes "
                f"del corte de saldos iniciales ({fecha_corte_saldos_iniciales()})."
            }
        )
    if tratamiento_contable == Ejercicio.Tratamiento.CONTABILIZA and inicio <= (
        fecha_corte_saldos_iniciales()
    ):
        raise ValidationError(
            {
                "tratamiento_contable": "Un ejercicio que contabiliza debe empezar despues del "
                f"corte de saldos iniciales ({fecha_corte_saldos_iniciales()})."
            }
        )
    if estado is None:
        estado = (
            Ejercicio.Estado.ABIERTO
            if tratamiento_contable == Ejercicio.Tratamiento.CONTABILIZA
            else Ejercicio.Estado.HISTORICO
        )
    ejercicio = Ejercicio.objects.create(
        anio=anio,
        fecha_inicio=inicio,
        fecha_fin=fin,
        estado=estado,
        tratamiento_contable=tratamiento_contable,
        observaciones=observaciones,
        creado_por=perfil,
    )
    if tratamiento_contable == Ejercicio.Tratamiento.CONTABILIZA:
        _crear_periodos_contables(ejercicio)
    return ejercicio


def _crear_periodos_contables(ejercicio: Ejercicio) -> None:
    from apps.contabilidad.models import (
        PeriodoContable,  # import diferido: evita ciclo core<->contabilidad
    )

    for mes in range(1, 13):
        inicio = date(ejercicio.anio, mes, 1)
        fin = date(ejercicio.anio, mes, calendar.monthrange(ejercicio.anio, mes)[1])
        if inicio > ejercicio.fecha_fin or fin < ejercicio.fecha_inicio:
            continue
        PeriodoContable.objects.get_or_create(
            periodo=f"{ejercicio.anio}-{mes:02d}",
            defaults={"fecha_inicio": inicio, "fecha_fin": fin, "estado": "ABIERTO"},
        )
