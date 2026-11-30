"""
Estado del informe financiero a una fecha de corte (auditoria contable CTB-01 y CTB-09, 2026-11-27): excepciones,
aprobacion y rotulos obligatorios.

Un informe es DEFINITIVO solo si el corte es el fin de un periodo CERRADO, no tiene excepciones criticas y hay una
aprobacion registrada que sigue correspondiendo al libro. La aprobacion queda en la bitacora del periodo: la anula una
reapertura, una anulacion expresa o cualquier cambio en los movimientos aprobados hasta el corte.
"""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from django.apps import apps as django_apps
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.contabilidad.cierre import sin_cierre
from apps.contabilidad.models import (
    AsientoContable,
    CuentaContable,
    MovimientoContable,
    PeriodoContable,
)
from apps.contabilidad.services import conciliaciones_service, periodo_service
from apps.core.corte_saldos import fecha_corte_saldos_iniciales

APRUEBA, ANULA, REAPERTURA = "APRUEBA_INFORME", "ANULA_INFORME", "REAPERTURA"
CRITICA, AVISO = "critica", "aviso"
VIGENTE, SIN_APROBACION, DESACTUALIZADA = "VIGENTE", "SIN_APROBACION", "DESACTUALIZADA"
PRELIMINAR, DEFINITIVO = "PRELIMINAR", "DEFINITIVO"
NOMBRE_MINIMO = 3
SIN_DATO = "No registrado"
# Cuentas de las clases 1 y 2 cuyo saldo normal es el contrario al de su clase (deterioros, depreciacion y amortizacion
# acumuladas) o que muestran una posicion neta (IVA 2408). El efectivo (11) tiene su propia excepcion.
SALDO_EN_CUALQUIER_SENTIDO = (
    "11",
    "1299",
    "1399",
    "1499",
    "1592",
    "1596",
    "1597",
    "1598",
    "1599",
    "1698",
    "1699",
    "1798",
    "1899",
    "2408",
)
# Cuentas por cobrar, proveedores, cuentas por pagar y obligaciones laborales: su auxiliar es por tercero.
GRUPOS_CON_TERCERO = ("13", "22", "23", "25")


def huella(corte: date) -> str:
    """Resumen del contenido del libro aprobado hasta el corte. No depende de identificadores: un asiento borrado y
    generado de nuevo igual conserva la huella. El cierre del propio año no cuenta (no cambia los estados)."""
    filas = (
        MovimientoContable.objects.filter(
            sin_cierre(corte.year), asiento__estado="APROBADO", asiento__fecha__lte=corte
        )
        .order_by("asiento__fecha", "cuenta_codigo", "tercero_nit", "debe", "haber")
        .values_list("asiento__fecha", "cuenta_codigo", "tercero_nit", "debe", "haber")
    )
    resumen = hashlib.sha256()
    for fila in filas.iterator():
        resumen.update("|".join(str(v or "") for v in fila).encode())
        resumen.update(b"\n")
    return resumen.hexdigest()


# --------------------------------------------------------------------------------------------------------------------
# Excepciones
# --------------------------------------------------------------------------------------------------------------------
def _excepcion(tipo: str, severidad: str, detalle: str, cantidad: int = 1) -> dict[str, Any]:
    return {"tipo": tipo, "severidad": severidad, "detalle": detalle, "cantidad": cantidad}


def pagos_con_fecha_distinta(corte: date) -> list[dict[str, Any]]:
    """Pagos a proveedores cuya fecha no es la del movimiento bancario que los respalda, dentro del año del corte.
    Bancos es el dueño de la fecha efectiva: se avisan para revisarlos con el extracto, no se corrigen solos."""
    if not (
        django_apps.is_installed("apps.proveedores") and django_apps.is_installed("apps.bancos")
    ):
        return []
    from apps.bancos.models import TransaccionBancaria
    from apps.proveedores.models import PagoProveedor

    pagos = list(
        PagoProveedor.objects.filter(
            estado="CONFIRMADO", monto__gt=0, respaldo_transaccion_uuid__isnull=False
        ).select_related("cuenta_pagar__proveedor")
    )
    movimientos = {
        t.uuid: t
        for t in TransaccionBancaria.objects.filter(
            uuid__in=[p.respaldo_transaccion_uuid for p in pagos]
        )
    }
    inicio = date(corte.year, 1, 1)
    distintos = []
    for pago in pagos:
        movimiento = movimientos.get(pago.respaldo_transaccion_uuid)
        if movimiento is None or movimiento.fecha == pago.fecha:
            continue
        if not (inicio <= pago.fecha <= corte or inicio <= movimiento.fecha <= corte):
            continue
        proveedor = pago.cuenta_pagar.proveedor
        distintos.append(
            {
                "factura": pago.cuenta_pagar.numero_factura,
                "proveedor": str(proveedor) if proveedor else "",
                "monto": f"{pago.monto:.2f}",
                "fecha_pago": pago.fecha.isoformat(),
                "fecha_movimiento": movimiento.fecha.isoformat(),
                "valor_movimiento": f"{abs(movimiento.valor):.2f}",
                "dias": (pago.fecha - movimiento.fecha).days,
                "cruza_mes": (pago.fecha.year, pago.fecha.month)
                != (movimiento.fecha.year, movimiento.fecha.month),
            }
        )
    return sorted(distintos, key=lambda d: (not d["cruza_mes"], d["fecha_pago"], d["factura"]))


def _efectivo_negativo(corte: date) -> list[dict]:
    saldo = periodo_service.saldo_bancos(corte)
    if saldo >= 0 or periodo_service.extracto_en_sobregiro(corte):
        return []
    return [
        _excepcion(
            "efectivo_negativo_sin_extracto",
            CRITICA,
            f"Bancos queda en {saldo:,.2f} en el libro al {corte:%d/%m/%Y} y ningun extracto muestra sobregiro: "
            "es un saldo sin conciliar.",
        )
    ]


def _partida_doble(corte: date) -> list[dict]:
    sumas = MovimientoContable.objects.filter(
        asiento__estado="APROBADO", asiento__fecha__lte=corte
    ).aggregate(debe=Sum("debe"), haber=Sum("haber"))
    diferencia = (sumas["debe"] or Decimal("0")) - (sumas["haber"] or Decimal("0"))
    if not diferencia:
        return []
    return [
        _excepcion(
            "partida_doble", CRITICA, f"Debitos y creditos del libro difieren en {diferencia:,.2f}."
        )
    ]


def _saldos_contrarios(corte: date) -> list[dict]:
    """Activos en credito o pasivos en debito: suele ser un pago sin su causacion o una cuenta mal elegida."""
    filas = (
        MovimientoContable.objects.filter(
            asiento__estado="APROBADO",
            asiento__fecha__lte=corte,
            cuenta_codigo__regex=r"^[12]",
        )
        .values("cuenta_codigo")
        .annotate(debe=Sum("debe"), haber=Sum("haber"))
        .order_by("cuenta_codigo")
    )
    contrarios = []
    for fila in filas:
        codigo, saldo = fila["cuenta_codigo"], fila["debe"] - fila["haber"]
        if codigo.startswith(SALDO_EN_CUALQUIER_SENTIDO):
            continue
        if (codigo[0] == "1" and saldo < 0) or (codigo[0] == "2" and saldo > 0):
            lado = "debito" if saldo > 0 else "credito"
            contrarios.append(f"{codigo} ({lado} {abs(saldo):,.2f})")
    if not contrarios:
        return []
    return [
        _excepcion(
            "saldo_contrario_naturaleza",
            AVISO,
            f"{len(contrarios)} cuenta(s) con saldo contrario a su naturaleza al {corte:%d/%m/%Y}: "
            f"{_primeros(contrarios)}. Revisarlas contra su auxiliar.",
            len(contrarios),
        )
    ]


def _sin_tercero(corte: date) -> list[dict]:
    """Movimientos del año sin NIT en cuentas que se llevan por tercero (o que la cuenta marca como obligatorio)."""
    exigen = list(
        CuentaContable.objects.filter(exige_tercero=True).values_list("codigo", flat=True)
    )
    filas = list(
        MovimientoContable.objects.filter(
            Q(cuenta_codigo__regex=rf"^({'|'.join(GRUPOS_CON_TERCERO)})")
            | Q(cuenta_codigo__in=exigen),
            Q(tercero_nit__isnull=True) | Q(tercero_nit=""),
            sin_cierre(),
            asiento__estado="APROBADO",
            asiento__fecha__range=(date(corte.year, 1, 1), corte),
        )
        .values("cuenta_codigo")
        .annotate(cantidad=Count("id"))
        .order_by("-cantidad", "cuenta_codigo")
    )
    if not filas:
        return []
    total = sum(f["cantidad"] for f in filas)
    cuentas = [f"{f['cuenta_codigo']} ({f['cantidad']})" for f in filas]
    return [
        _excepcion(
            "movimientos_sin_tercero",
            AVISO,
            f"{total} movimiento(s) del año sin tercero en cuentas por cobrar, por pagar u obligaciones laborales: "
            f"{_primeros(cuentas)}. El auxiliar por tercero y la informacion exogena quedan incompletos.",
            total,
        )
    ]


def _primeros(textos: list[str], maximo: int = 5) -> str:
    return ", ".join(textos[:maximo]) + (" y otras" if len(textos) > maximo else "")


def _pendientes_del_cierre(periodo, corte: date) -> list[dict]:
    """Lo que solo se exige a un periodo cerrado: meses anteriores cerrados, sin borradores ni documentos fuera."""
    from apps.contabilidad.services.business_service import ContabilidadBusinessService

    inicio = date(corte.year, 1, 1)
    resultado = []
    abiertos = list(
        PeriodoContable.objects.filter(fecha_inicio__gte=inicio, fecha_fin__lt=periodo.fecha_inicio)
        .exclude(estado="CERRADO")
        .order_by("periodo")
        .values_list("periodo", flat=True)
    )
    if abiertos:
        resultado.append(
            _excepcion(
                "periodos_anteriores_abiertos",
                CRITICA,
                f"Hay meses anteriores sin cerrar: {', '.join(abiertos)}.",
                len(abiertos),
            )
        )
    borradores = AsientoContable.objects.filter(
        estado="BORRADOR", fecha__gte=inicio, fecha__lte=corte
    ).count()
    if borradores:
        resultado.append(
            _excepcion(
                "asientos_borrador",
                CRITICA,
                f"{borradores} asiento(s) en borrador en el año hasta el corte.",
                borradores,
            )
        )
    rango = SimpleNamespace(fecha_inicio=inicio, fecha_fin=corte, periodo=str(corte.year))
    for pendiente in ContabilidadBusinessService.documentos_sin_contabilizar(rango):
        resultado.append(
            _excepcion(
                pendiente["tipo"], CRITICA, pendiente["detalle"], pendiente.get("cantidad") or 1
            )
        )
    return resultado


def _diferencias_conciliacion(corte: date) -> list[dict[str, Any]]:
    """Aviso cuando el libro no coincide con el modulo que lleva ese saldo (plan post-auditoria, caso 18).

    Es aviso y sin umbral: nadie ha definido que diferencia es inmaterial. Bancos no se repite aqui porque su
    diferencia al fin del periodo ya es una excepcion critica.
    """
    distintas = [
        p
        for p in conciliaciones_service.conciliaciones(corte)["partidas"]
        if p["cuadra"] is False and p["clave"] != "bancos"
    ]
    if not distintas:
        return []
    cifras = "; ".join(f"{p['nombre']} {p['diferencia']:,.2f}" for p in distintas)
    return [
        _excepcion(
            "diferencia_conciliacion",
            AVISO,
            f"{len(distintas)} conciliacion(es) con diferencia entre el libro y su modulo al {corte:%d/%m/%Y} "
            f"(libro menos modulo): {cifras}. Revisarlas en las conciliaciones internas.",
            len(distintas),
        )
    ]


def _para_revision_manual(corte: date) -> list[dict]:
    """Documentos del año que ningun extractor contabiliza solo. Es aviso: no impide cerrar ni aprobar."""
    from apps.contabilidad.integracion.extractores import extractores_disponibles

    inicio, saldos = date(corte.year, 1, 1), fecha_corte_saldos_iniciales()
    casos = sorted(
        (
            caso
            for clase in extractores_disponibles().values()
            for caso in clase().revision_manual()
            if inicio <= caso.fecha <= corte and caso.fecha > saldos
        ),
        key=lambda c: (c.fecha, c.documento),
    )
    if not casos:
        return []
    textos = [f"{c.documento} del {c.fecha:%d/%m/%Y} ({c.motivo})" for c in casos]
    return [
        _excepcion(
            "documentos_para_revision_manual",
            AVISO,
            f"{len(casos)} documento(s) sin asiento que no se contabilizan solos: {_primeros(textos)}. "
            "Revisarlos a mano.",
            len(casos),
        )
    ]


def excepciones(periodo, corte: date) -> list[dict[str, Any]]:
    """Lo que impide (critica) o advierte (aviso) sobre el informe de `periodo` al `corte`."""
    resultado = _partida_doble(corte)
    if corte == periodo.fecha_fin and corte <= timezone.localdate():
        for bloqueo in periodo_service.bloqueos_conciliacion(periodo):
            resultado.append(_excepcion(bloqueo["tipo"], CRITICA, bloqueo["detalle"]))
    resultado.extend(_efectivo_negativo(corte))
    resultado.extend(_saldos_contrarios(corte))
    resultado.extend(_sin_tercero(corte))
    resultado.extend(_diferencias_conciliacion(corte))
    resultado.extend(_para_revision_manual(corte))
    if periodo.estado == "CERRADO":
        resultado.extend(_pendientes_del_cierre(periodo, corte))
    huerfanos = periodo_service.asientos_sin_movimiento_bancario(corte)
    if huerfanos:
        resultado.append(
            _excepcion(
                "asiento_sin_movimiento_bancario",
                AVISO,
                f"{len(huerfanos)} asiento(s) cuyo movimiento bancario ya no existe (el extracto se elimino o se "
                f"proceso de nuevo): {', '.join(huerfanos[:5])}{' y otros' if len(huerfanos) > 5 else ''}. "
                "Revisarlos contra el extracto.",
                len(huerfanos),
            )
        )
    pagos = pagos_con_fecha_distinta(corte)
    if pagos:
        otro_mes = sum(p["cruza_mes"] for p in pagos)
        resultado.append(
            _excepcion(
                "pago_fecha_distinta",
                AVISO,
                f"{len(pagos)} pago(s) a proveedores con fecha distinta a la del movimiento bancario que los "
                f"respalda; {otro_mes} caen en otro mes.",
                len(pagos),
            )
        )
    return resultado


# --------------------------------------------------------------------------------------------------------------------
# Aprobacion
# --------------------------------------------------------------------------------------------------------------------
def aprobacion(periodo) -> tuple[Any, str]:
    """(registro, estado) de la aprobacion del informe al fin del periodo."""
    registro = (
        periodo.bitacora.filter(accion__in=[APRUEBA, ANULA, REAPERTURA])
        .select_related("usuario__user")
        .order_by("-created_at", "-id")
        .first()
    )
    if registro is None or registro.accion != APRUEBA:
        return None, SIN_APROBACION
    if registro.detalle.get("huella") != huella(periodo.fecha_fin):
        return registro, DESACTUALIZADA
    return registro, VIGENTE


def _texto(datos: dict, campo: str) -> str:
    """Texto escrito por una persona que viaja a Excel: no puede empezar como una formula."""
    return str(datos.get(campo) or "").strip().lstrip("=+-@ ")


def aprobar(periodo_id: int, datos: dict, usuario=None):
    """Registra la aprobacion del informe de un periodo cerrado sin excepciones criticas."""
    preparado_por = _texto(datos, "preparado_por")
    if len(preparado_por) < NOMBRE_MINIMO:
        raise ValidationError({"preparado_por": "Indique quien preparo el informe."})
    with transaction.atomic():
        periodo = PeriodoContable.objects.select_for_update().get(id=periodo_id)
        if periodo.estado != "CERRADO":
            raise ValidationError({"periodo": "Solo se aprueba el informe de un periodo cerrado."})
        if periodo.fecha_fin > timezone.localdate():
            raise ValidationError({"periodo": "El periodo todavia no ha terminado."})
        criticas = [e for e in excepciones(periodo, periodo.fecha_fin) if e["severidad"] == CRITICA]
        if criticas:
            raise ValidationError(
                {
                    "detail": "No se puede aprobar, hay excepciones sin resolver: "
                    + " ".join(e["detalle"] for e in criticas)
                }
            )
        if aprobacion(periodo)[1] == VIGENTE:
            raise ValidationError(
                {"periodo": "El informe ya esta aprobado: anule primero la aprobacion."}
            )
        return periodo_service.registrar(
            periodo,
            APRUEBA,
            usuario,
            motivo=_texto(datos, "observaciones"),
            detalle={
                "preparado_por": preparado_por,
                "certificado_por": _texto(datos, "certificado_por"),
                "tarjeta_profesional": _texto(datos, "tarjeta_profesional"),
                "huella": huella(periodo.fecha_fin),
            },
        )


def anular(periodo_id: int, motivo: str, usuario=None):
    motivo = periodo_service.exigir_motivo("motivo", motivo)
    with transaction.atomic():
        periodo = PeriodoContable.objects.select_for_update().get(id=periodo_id)
        if aprobacion(periodo)[1] == SIN_APROBACION:
            raise ValidationError({"periodo": "El informe de este periodo no tiene aprobacion."})
        return periodo_service.registrar(periodo, ANULA, usuario, motivo=motivo)


# --------------------------------------------------------------------------------------------------------------------
# Naturaleza y rotulos
# --------------------------------------------------------------------------------------------------------------------
def _nombre_usuario(perfil) -> str:
    if perfil is None:
        return "Sistema"
    user = perfil.user
    return f"{user.first_name} {user.last_name}".strip() or user.email


def _rotulos(corte: date, periodo, registro, estado_aprobacion: str, definitivo: bool) -> dict:
    from apps.empresa.models import Empresa

    empresa = Empresa.get_solo()
    detalle = registro.detalle if estado_aprobacion == VIGENTE else {}
    if estado_aprobacion == VIGENTE:
        texto_aprobacion = (
            f"Aprobado el {timezone.localtime(registro.created_at):%d/%m/%Y} por "
            f"{_nombre_usuario(registro.usuario)}"
        )
    elif estado_aprobacion == DESACTUALIZADA:
        texto_aprobacion = "Aprobacion desactualizada: el libro cambio despues de aprobar"
    else:
        texto_aprobacion = "Sin aprobacion"
    certifica = detalle.get("certificado_por", "")
    if certifica and detalle.get("tarjeta_profesional"):
        certifica += f" (T.P. {detalle['tarjeta_profesional']})"
    if corte > timezone.localdate():
        cifras = "Proyectadas"
    else:
        cifras = "Reales" if definitivo else "Preliminares"
    return {
        "fecha_corte": f"{corte:%d/%m/%Y}",
        "fecha_generacion": f"{timezone.localtime():%d/%m/%Y %H:%M}",
        "estado_periodo": f"{periodo.periodo} {periodo.estado}"
        if periodo
        else "Sin periodo definido",
        "estado_aprobacion": texto_aprobacion,
        "preparado_por": detalle.get("preparado_por") or SIN_DATO,
        "responsable_certificacion": certifica or SIN_DATO,
        "naturaleza_cifras": cifras,
        "moneda": "Pesos colombianos (COP), cifras en pesos",
        "marco_tecnico": str(empresa.get_grupo_niif_display() or SIN_DATO) if empresa else SIN_DATO,
    }


def naturaleza(corte: date) -> dict:
    """Si los estados a `corte` son definitivos o preliminares, por que, y los rotulos que deben llevar."""
    periodo = PeriodoContable.objects.filter(fecha_inicio__lte=corte, fecha_fin__gte=corte).first()
    lista = excepciones(periodo, corte) if periodo else []
    criticas = [e for e in lista if e["severidad"] == CRITICA]
    registro, estado_aprobacion = None, SIN_APROBACION
    if periodo is not None and periodo.estado == "CERRADO" and corte == periodo.fecha_fin:
        registro, estado_aprobacion = aprobacion(periodo)

    titulo = aviso = None
    if corte > timezone.localdate():
        titulo = "CORTE PROYECTADO"
        aviso = (
            f"El corte {corte:%d/%m/%Y} es una fecha futura (hoy es {timezone.localdate():%d/%m/%Y}): estas cifras "
            "son una proyeccion y no un cierre. No deben presentarse como definitivas ni certificarse."
        )
    elif periodo is None:
        titulo = "PERIODO SIN DEFINIR"
        aviso = f"No hay un periodo contable que contenga el corte {corte:%d/%m/%Y}: el informe es preliminar."
    elif periodo.estado != "CERRADO":
        titulo = "PERIODO ABIERTO"
        aviso = (
            f"El periodo {periodo.periodo} esta {periodo.estado}: todavia pueden entrar movimientos a ese corte, "
            "asi que el informe es preliminar."
        )
    elif corte != periodo.fecha_fin:
        titulo = "CORTE PARCIAL"
        aviso = (
            f"Solo se aprueba el informe al fin del periodo ({periodo.fecha_fin:%d/%m/%Y}): este corte es "
            "preliminar."
        )
    elif criticas:
        titulo = "CON EXCEPCIONES SIN RESOLVER"
        aviso = f"Hay {len(criticas)} excepcion(es) sin resolver: el informe es preliminar."
    elif estado_aprobacion != VIGENTE:
        titulo = "PENDIENTE DE APROBACIÓN"
        aviso = (
            "El libro cambio despues de la aprobacion: hay que aprobar de nuevo."
            if estado_aprobacion == DESACTUALIZADA
            else "El periodo esta cerrado pero el informe no se ha aprobado."
        )

    definitivo = titulo is None
    return {
        "estado": DEFINITIVO if definitivo else PRELIMINAR,
        "definitivo": definitivo,
        "etiqueta": f"ESTADOS FINANCIEROS AL {corte:%d/%m/%Y}"
        if definitivo
        else f"ESTADOS FINANCIEROS PRELIMINARES — {titulo}",
        "aviso": aviso,
        "aprobacion": estado_aprobacion,
        "excepciones": lista,
        "rotulos": _rotulos(corte, periodo, registro, estado_aprobacion, definitivo),
    }
