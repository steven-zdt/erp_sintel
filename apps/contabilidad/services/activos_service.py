"""
Ficha contable de los activos fijos y auxiliar conciliado con el mayor (plan de auditoria, fase 7.1).

Solo registra datos con soporte y calcula: no crea ni cambia asientos. Un dato que falta queda como
faltante; no se supone ni se completa con otro (regla «sin certeza no se asume»).
"""

import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from apps.contabilidad.models import (
    BitacoraFichaActivo,
    CuentaContable,
    FichaActivoFijo,
    MovimientoContable,
)

CERO = Decimal("0")
CENTAVO = Decimal("0.01")
GRUPO_ACTIVOS = "15"
# Cuentas del grupo 15 que restan del costo (depreciacion, amortizacion, agotamiento y provisiones).
CUENTAS_QUE_RESTAN = ("1592", "1595", "1596", "1597", "1598", "1599")
CUENTA_DEPRECIACION = "1592"
CAMPOS = (
    "cuenta_costo",
    "origen",
    "proveedor_nit",
    "proveedor_nombre",
    "factura_numero",
    "titularidad_verificada",
    "soporte",
    "vida_util_meses",
    "valor_residual",
    "metodo",
    "fecha_inicio_depreciacion",
)
ORIGENES_CON_FACTURA = (
    FichaActivoFijo.Origen.COMPRA,
    FichaActivoFijo.Origen.FINANCIADO,
    FichaActivoFijo.Origen.LEASING,
)
RETIRADOS = ("BAJA", "VENDIDO")


def es_cuenta_de_costo(codigo: str) -> bool:
    return codigo.startswith(GRUPO_ACTIVOS) and not codigo.startswith(CUENTAS_QUE_RESTAN)


def cuentas_de_costo() -> list:
    """Cuentas de movimiento donde puede estar el costo de un activo."""
    cuentas = CuentaContable.objects.filter(codigo__startswith=GRUPO_ACTIVOS, activa=True).order_by(
        "codigo"
    )
    return [c for c in cuentas if len(c.codigo) >= 6 and es_cuenta_de_costo(c.codigo)]


def reconocimientos(ids) -> dict:
    """
    Por activo, el asiento aprobado que lo reconocio: (cuenta, fecha, numero). Si el libro lo tiene en mas de
    una cuenta de costo no se elige ninguna.
    """
    filas = (
        MovimientoContable.objects.filter(
            asiento__estado="APROBADO",
            asiento__documento_origen_modelo="ActivoFijo",
            asiento__documento_origen_id__in=list(ids),
            cuenta_codigo__startswith=GRUPO_ACTIVOS,
            debe__gt=0,
        )
        .order_by("asiento__fecha", "asiento_id")
        .values_list(
            "asiento__documento_origen_id", "cuenta_codigo", "asiento__fecha", "asiento__numero"
        )
    )
    por_activo = defaultdict(list)
    for activo_id, cuenta, fecha, numero in filas:
        if es_cuenta_de_costo(cuenta):
            por_activo[activo_id].append((cuenta, fecha, numero))
    return {
        activo_id: v[0] if len({x[0] for x in v}) == 1 else ("", v[0][1], v[0][2])
        for activo_id, v in por_activo.items()
    }


def _ficha(activo):
    try:
        return activo.ficha_contable
    except FichaActivoFijo.DoesNotExist:
        return None


def faltantes(activo, ficha, cuenta: str) -> list:
    """Lo que le falta a un activo para ser un respaldo confirmado."""
    f = ficha or FichaActivoFijo()
    datos = [
        ("descripción", activo.descripcion),
        ("categoría", activo.categoria_id),
        ("ubicación", activo.ubicacion),
        ("custodio", activo.responsable),
        ("fecha de adquisición", activo.fecha_adquisicion),
        ("costo", activo.costo_adquisicion),
        ("cuenta contable", cuenta),
        ("origen de la adquisición", f.origen),
        ("soporte", f.soporte),
        ("vida útil", f.vida_util_meses),
        ("valor residual", f.valor_residual is not None),
        ("método de depreciación", f.metodo),
        ("inicio de la depreciación", f.fecha_inicio_depreciacion),
    ]
    if f.origen in ORIGENES_CON_FACTURA:
        datos += [
            ("proveedor", f.proveedor_nit and f.proveedor_nombre),
            ("factura o contrato", f.factura_numero),
        ]
    datos.append(("titularidad verificada", f.titularidad_verificada))
    return [nombre for nombre, valor in datos if not valor]


def _fines_de_mes(desde: date, hasta: date) -> int:
    """Cuantos fines de mes hay entre las dos fechas (una cuota por cada uno)."""
    if hasta < desde:
        return 0
    meses = (hasta.year - desde.year) * 12 + hasta.month - desde.month
    if hasta.day == calendar.monthrange(hasta.year, hasta.month)[1]:
        meses += 1
    return meses


def depreciacion_calculada(activo, ficha, corte: date):
    """Depreciacion acumulada en linea recta al corte; None si falta algun dato para calcularla."""
    if (
        ficha is None
        or not activo.costo_adquisicion
        or not ficha.vida_util_meses
        or ficha.valor_residual is None
        or ficha.metodo != FichaActivoFijo.Metodo.LINEA_RECTA
        or not ficha.fecha_inicio_depreciacion
    ):
        return None
    base = activo.costo_adquisicion - ficha.valor_residual
    meses = _fines_de_mes(ficha.fecha_inicio_depreciacion, corte)
    if meses >= ficha.vida_util_meses:
        return base
    return min((base / ficha.vida_util_meses).quantize(CENTAVO) * meses, base)


def _saldos_mayor(corte: date) -> dict:
    filas = (
        MovimientoContable.objects.filter(
            asiento__estado="APROBADO",
            asiento__fecha__lte=corte,
            cuenta_codigo__startswith=GRUPO_ACTIVOS,
        )
        .values("cuenta_codigo")
        .annotate(debe=Sum("debe"), haber=Sum("haber"))
        .order_by("cuenta_codigo")
    )
    return {f["cuenta_codigo"]: f["debe"] - f["haber"] for f in filas}


def auxiliar(corte: date) -> dict:
    """Auxiliar de activos fijos al corte y su conciliacion con el mayor."""
    from apps.inventario.models import ActivoFijo

    activos = list(
        ActivoFijo.objects.select_related("categoria", "ficha_contable").order_by("codigo")
    )
    libro = reconocimientos(a.id for a in activos)
    filas = []
    por_cuenta = defaultdict(lambda: [0, CERO])
    posteriores = 0
    for activo in activos:
        if activo.fecha_adquisicion and activo.fecha_adquisicion > corte:
            posteriores += 1
            continue
        ficha = _ficha(activo)
        cuenta_libro, fecha_libro, numero = libro.get(activo.id, ("", None, ""))
        cuenta = (ficha.cuenta_costo if ficha else "") or cuenta_libro
        retirado = bool(
            activo.estado in RETIRADOS and activo.fecha_venta and activo.fecha_venta <= corte
        )
        pendientes = faltantes(activo, ficha, cuenta)
        depreciacion = None if retirado else depreciacion_calculada(activo, ficha, corte)
        avisos = []
        if cuenta_libro and cuenta != cuenta_libro:
            avisos.append(f"El asiento {numero} lo tiene en la cuenta {cuenta_libro}.")
        if fecha_libro is None:
            avisos.append("No tiene un asiento propio que lo reconozca.")
        elif fecha_libro > corte:
            avisos.append(f"El libro lo reconoce después del corte ({fecha_libro:%d/%m/%Y}).")
        if activo.estado in RETIRADOS and not activo.fecha_venta:
            avisos.append("Dado de baja o vendido sin fecha: verificar su salida del libro.")
        if not retirado:
            por_cuenta[cuenta][0] += 1
            por_cuenta[cuenta][1] += activo.costo_adquisicion
        filas.append(
            {
                "uuid": str(activo.uuid),
                "codigo": activo.codigo,
                "nombre": activo.nombre,
                "categoria": activo.categoria.nombre if activo.categoria else "",
                "estado": activo.estado,
                "retirado": retirado,
                "custodio": activo.responsable or "",
                "fecha_adquisicion": activo.fecha_adquisicion,
                "cuenta": cuenta,
                "asiento": numero,
                "fecha_reconocimiento": fecha_libro,
                "costo": activo.costo_adquisicion,
                "depreciacion": depreciacion,
                "valor_en_libros": None
                if depreciacion is None
                else activo.costo_adquisicion - depreciacion,
                "faltantes": pendientes,
                "respaldo_confirmado": not pendientes,
                "avisos": avisos,
            }
        )

    mayor = _saldos_mayor(corte)
    cuentas = {c for c, v in mayor.items() if v and es_cuenta_de_costo(c)} | set(por_cuenta)
    nombres = dict(
        CuentaContable.objects.filter(codigo__in=cuentas).values_list("codigo", "nombre")
    )
    conciliacion = []
    for cuenta in sorted(cuentas):
        cantidad, en_auxiliar = por_cuenta.get(cuenta, (0, CERO))
        en_mayor = mayor.get(cuenta, CERO)
        conciliacion.append(
            {
                "cuenta": cuenta,
                "nombre": nombres.get(cuenta, "") if cuenta else "Activos sin cuenta contable",
                "activos": cantidad,
                "auxiliar": en_auxiliar,
                "mayor": en_mayor,
                "diferencia": en_mayor - en_auxiliar,
            }
        )

    vigentes = [f for f in filas if not f["retirado"]]
    sin_calculo = sum(1 for f in vigentes if f["depreciacion"] is None)
    calculada = sum((f["depreciacion"] or CERO for f in vigentes), CERO)
    en_libro = -sum((v for c, v in mayor.items() if c.startswith(CUENTA_DEPRECIACION)), CERO)
    costo = sum((f["costo"] for f in vigentes), CERO)
    confirmado = sum((f["costo"] for f in vigentes if f["respaldo_confirmado"]), CERO)
    return {
        "corte": corte,
        "resumen": {
            "activos": len(vigentes),
            "retirados": len(filas) - len(vigentes),
            "adquiridos_despues_del_corte": posteriores,
            "costo": costo,
            "costo_con_respaldo_confirmado": confirmado,
            "costo_sin_respaldo_confirmado": costo - confirmado,
            "activos_con_faltantes": sum(1 for f in vigentes if f["faltantes"]),
        },
        "conciliacion": conciliacion,
        "depreciacion": {
            "calculada": calculada,
            "activos_sin_calculo": sin_calculo,
            "mayor": en_libro,
            # Con activos sin calculo la diferencia no dice nada: no se muestra.
            "diferencia": None if sin_calculo else en_libro - calculada,
        },
        "cuadra": not sin_calculo
        and en_libro == calculada
        and all(not c["diferencia"] for c in conciliacion),
        "activos": filas,
    }


def detalle(activo) -> dict:
    """Ficha de un activo con lo que le falta y su historial."""
    ficha = _ficha(activo)
    cuenta_libro, fecha_libro, numero = reconocimientos([activo.id]).get(activo.id, ("", None, ""))
    cuenta = (ficha.cuenta_costo if ficha else "") or cuenta_libro
    pendientes = faltantes(activo, ficha, cuenta)
    historial = BitacoraFichaActivo.objects.filter(ficha__activo=activo).select_related(
        "registrado_por__user"
    )
    return {
        "activo": {
            "uuid": str(activo.uuid),
            "codigo": activo.codigo,
            "nombre": activo.nombre,
            "costo": activo.costo_adquisicion,
            "fecha_adquisicion": activo.fecha_adquisicion,
            "custodio": activo.responsable or "",
        },
        "ficha": {campo: getattr(ficha, campo) for campo in CAMPOS} if ficha else None,
        "cuenta_reconocida": cuenta_libro,
        "asiento": numero,
        "fecha_reconocimiento": fecha_libro,
        "faltantes": pendientes,
        "respaldo_confirmado": not pendientes,
        "historial": [
            {
                "fecha": h.created_at,
                "motivo": h.motivo,
                "usuario": str(h.registrado_por.user) if h.registrado_por else "",
            }
            for h in historial.order_by("-created_at", "-id")
        ],
    }


def _validar(activo, valores: dict) -> None:
    errores = {}
    if len(valores["soporte"].strip()) < 5:
        errores["soporte"] = "Indique el documento que respalda estos datos."
    cuenta = valores["cuenta_costo"]
    if cuenta and cuenta not in {c.codigo for c in cuentas_de_costo()}:
        errores["cuenta_costo"] = "Debe ser una cuenta de movimiento activa del costo (grupo 15)."
    residual = valores["valor_residual"]
    if residual is not None and not CERO <= residual <= activo.costo_adquisicion:
        errores["valor_residual"] = "Debe estar entre 0 y el costo del activo."
    vida = valores["vida_util_meses"]
    if vida is not None and not 1 <= vida <= 1200:
        errores["vida_util_meses"] = "Debe estar entre 1 y 1200 meses."
    inicio = valores["fecha_inicio_depreciacion"]
    if inicio and activo.fecha_adquisicion and inicio < activo.fecha_adquisicion:
        errores["fecha_inicio_depreciacion"] = "No puede ser anterior a la fecha de adquisición."
    if errores:
        raise ValidationError(errores)


def _para_bitacora(valor):
    return valor if valor is None or isinstance(valor, bool | int) else str(valor)


@transaction.atomic
def guardar_ficha(activo, datos: dict, motivo: str, perfil) -> FichaActivoFijo:
    """Crea o cambia la ficha. Solo toca los campos recibidos; cambiarla exige un motivo."""
    ficha = FichaActivoFijo.objects.select_for_update().filter(activo=activo).first()
    nueva = ficha is None
    ficha = ficha or FichaActivoFijo(activo=activo)
    valores = {campo: datos.get(campo, getattr(ficha, campo)) for campo in CAMPOS}
    _validar(activo, valores)
    if not nueva and all(valores[c] == getattr(ficha, c) for c in CAMPOS):
        return ficha
    motivo = (motivo or "").strip()
    if not nueva and len(motivo) < 10:
        raise ValidationError({"motivo": "Explique el cambio (10 caracteres o más)."})
    for campo, valor in valores.items():
        setattr(ficha, campo, valor)
    ficha.save()
    BitacoraFichaActivo.objects.create(
        ficha=ficha,
        datos={campo: _para_bitacora(valor) for campo, valor in valores.items()},
        motivo=motivo[:300],
        registrado_por=perfil,
    )
    return ficha
