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


# --- Contexto del ejercicio durante una peticion ------------------------------------------------
# `EjercicioMiddleware` publica la peticion actual; los selectores consultan `ejercicio_activo()`
# sin que cada servicio tenga que recibir el parametro. Fuera de una peticion (Celery, comandos,
# scripts) no hay contexto y cada selector usa su comportamiento por defecto.
import contextvars  # noqa: E402

SIN_CONTEXTO = object()
_peticion_actual: contextvars.ContextVar = contextvars.ContextVar(
    "peticion_ejercicio", default=None
)
_RESUELTO = "_ejercicio_resuelto"


def publicar_peticion(request):
    return _peticion_actual.set(request)


def retirar_peticion(token) -> None:
    _peticion_actual.reset(token)


def ejercicio_activo():
    """Ejercicio de la peticion en curso; None = `todos`; SIN_CONTEXTO = fuera de una peticion."""
    from django.conf import settings

    request = _peticion_actual.get()
    if request is None or not getattr(settings, "EJERCICIO_FILTRAR_LISTADOS", True):
        return SIN_CONTEXTO
    if not hasattr(request, _RESUELTO):
        setattr(request, _RESUELTO, ejercicio_de_request(request))
    return getattr(request, _RESUELTO)


def aplicar_ejercicio(qs, campo: str, *, sin_contexto: str = "nada", respaldo: str | None = None):
    """Filtra `qs` por el ejercicio de la peticion.

    sin_contexto="corte": fuera de una peticion se excluye lo anterior o igual al corte de saldos
    iniciales (Cartera/CxP/dashboard); "nada": no se filtra (Facturas).
    """
    actual = ejercicio_activo()
    if actual is SIN_CONTEXTO:
        if sin_contexto == "corte":
            sufijo = (
                "__date"
                if qs.model._meta.get_field(campo.split("__")[0]).get_internal_type()
                == "DateTimeField"
                else ""
            )
            return qs.filter(**{f"{campo}{sufijo}__gt": fecha_corte_saldos_iniciales()})
        return qs
    if respaldo and actual is not None:
        # Si el campo principal es NULL se usa el de respaldo (p. ej. created_at).
        from django.db.models import Q

        def _rango(nombre):
            tipo = qs.model._meta.get_field(nombre.split("__")[0]).get_internal_type()
            suf = "__date" if tipo == "DateTimeField" else ""
            return {
                f"{nombre}{suf}__gte": actual.fecha_inicio,
                f"{nombre}{suf}__lte": actual.fecha_fin,
            }

        return qs.filter(Q(**_rango(campo)) | Q(**{f"{campo}__isnull": True}, **_rango(respaldo)))
    return filtrar_por_ejercicio(qs, actual, campo)


def _actual_o_none():
    """Ejercicio activo como objeto, o None si no hay contexto o se pidio `todos`."""
    actual = ejercicio_activo()
    return None if actual is SIN_CONTEXTO else actual


def rango_ejercicio_activo() -> tuple[date, date] | None:
    """(inicio, fin) del periodo de trabajo de la peticion; None sin contexto o con `todos`."""
    actual = _actual_o_none()
    return (actual.fecha_inicio, actual.fecha_fin) if actual else None


def fecha_referencia() -> date:
    """Hoy, acotado al ejercicio de trabajo: un KPI "del mes" en 2025 habla de dic-2025, no de hoy."""
    hoy = timezone.localdate()
    actual = _actual_o_none()
    if actual is None:
        return hoy
    return min(max(hoy, actual.fecha_inicio), actual.fecha_fin)


def clave_ejercicio() -> str:
    """Sufijo de cache por ejercicio: el año, `todos` o `-` fuera de una peticion."""
    actual = ejercicio_activo()
    if actual is SIN_CONTEXTO:
        return "-"
    return str(actual.anio) if actual else TODOS


def aplicar_ejercicio_mes(qs, campo: str):
    """Para campos de texto `YYYY-MM` (periodo_mes): del mes de inicio al mes de fin del ejercicio."""
    actual = _actual_o_none()
    if actual is None:
        return qs
    return qs.filter(
        **{
            f"{campo}__gte": f"{actual.fecha_inicio:%Y-%m}",
            f"{campo}__lte": f"{actual.fecha_fin:%Y-%m}",
        }
    )


def aplicar_ejercicio_anio(qs, campo: str):
    """Para campos enteros de año (ExtractoBancario.anio)."""
    actual = _actual_o_none()
    if actual is None:
        return qs
    return qs.filter(
        **{f"{campo}__gte": actual.fecha_inicio.year, f"{campo}__lte": actual.fecha_fin.year}
    )


def aplicar_ejercicio_solapado(
    qs, campo_inicio: str, campo_fin: str | None = None, *, fin_alterno: str | None = None,
    respaldo_inicio: str | None = None,
):  # fmt: skip
    """Maestros con vigencia (contratos, proyectos): pertenecen a todo ejercicio que intersecta
    su rango. `campo_fin` NULL = vigencia abierta; `fin_alterno` se usa si `campo_fin` es NULL;
    `respaldo_inicio` si `campo_inicio` es NULL (se compara su fecha)."""
    actual = _actual_o_none()
    if actual is None:
        return qs
    from django.db.models import Q

    ini, fin = actual.fecha_inicio, actual.fecha_fin
    cond_ini = Q(**{f"{campo_inicio}__lte": fin})
    if respaldo_inicio:
        tipo = qs.model._meta.get_field(respaldo_inicio).get_internal_type()
        suf = "__date" if tipo == "DateTimeField" else ""
        cond_ini |= Q(**{f"{campo_inicio}__isnull": True, f"{respaldo_inicio}{suf}__lte": fin})
    if not campo_fin:
        return qs.filter(cond_ini)
    cond_fin = Q(**{f"{campo_fin}__gte": ini})
    abierto = Q(**{f"{campo_fin}__isnull": True})
    if fin_alterno:
        abierto &= Q(**{f"{fin_alterno}__gte": ini}) | Q(**{f"{fin_alterno}__isnull": True})
    return qs.filter(cond_ini & (cond_fin | abierto))


def validar_fecha_en_ejercicio(fecha, *, campo: str = "fecha") -> None:
    """Al CREAR un documento: su fecha debe caer en el periodo de trabajo y este debe permitir operar.

    No aplica a cargas/importaciones (cada documento se clasifica por su propia fecha) ni fuera de
    una peticion. Lanza `django.core.exceptions.ValidationError`.
    """
    actual = ejercicio_activo()
    if actual is SIN_CONTEXTO or actual is None:
        return
    if not actual.permite_operar:
        raise ValidationError(
            {
                campo: f"El periodo de trabajo {actual.anio} esta {actual.get_estado_display().lower()}: "
                "no permite crear documentos. Cambie de periodo o use la carga historica."
            }
        )
    fecha = fecha or timezone.localdate()
    if not (actual.fecha_inicio <= fecha <= actual.fecha_fin):
        raise ValidationError(
            {
                campo: f"La fecha {fecha} no pertenece al periodo de trabajo {actual.anio} "
                f"({actual.fecha_inicio} a {actual.fecha_fin})."
            }
        )


# --- Periodos historicos: pagos "no gestionados" ------------------------------------------------
def _rangos_no_operables() -> list[tuple[date, date]]:
    """(inicio, fin) de los ejercicios que no permiten operar, cacheado por peticion."""
    request = _peticion_actual.get()
    cache = getattr(request, "_rangos_no_operables", None) if request is not None else None
    if cache is None:
        cache = [
            (e.fecha_inicio, e.fecha_fin)
            for e in Ejercicio.objects.exclude(estado=Ejercicio.Estado.ABIERTO)
        ]
        if request is not None:
            request._rangos_no_operables = cache
    return cache


def pago_no_gestionado(fecha) -> bool:
    """True si `fecha` cae en un ejercicio HISTORICO/CERRADO: el estado de pago de sus documentos
    no se gestiona en el ERP (el XML no dice si se pago), solo se consulta."""
    if fecha is None:
        return False
    if isinstance(fecha, str):
        try:
            fecha = date.fromisoformat(fecha[:10])
        except ValueError:
            return False
    if hasattr(fecha, "date"):
        fecha = timezone.localtime(fecha).date() if timezone.is_aware(fecha) else fecha.date()
    return any(ini <= fecha <= fin for ini, fin in _rangos_no_operables())


def pagos_no_gestionados_activo() -> bool:
    """True si el periodo de trabajo de la peticion es historico (un ejercicio concreto, no `todos`)."""
    actual = _actual_o_none()
    return actual is not None and not actual.permite_operar
