"""
Partidas que componen la diferencia entre el libro y los extractos (plan post-auditoria, caso 11). Solo lectura.

Cada asiento de bancos y cada movimiento de extracto aparece una sola vez, de modo que las partidas siempre suman la
diferencia total. Un asiento y un movimiento se emparejan solo por un dato registrado (el origen del asiento, la
aplicacion hecha en Bancos o la referencia TX del asiento) o por tener la misma fecha y el mismo valor.

Las parejas sugeridas (mismo valor, fechas cercanas) son una ayuda para revisar: no emparejan ni quitan partidas.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.apps import apps as django_apps
from django.db.models import Sum

from apps.contabilidad.services import periodo_service
from apps.core.corte_saldos import fecha_corte_saldos_iniciales

CERO = Decimal("0.00")
# Los movimientos sin asiento por debajo de este valor (intereses diarios) se listan sumados: es solo presentacion.
MOVIMIENTO_MENOR = Decimal("1000.00")
# Distancia maxima entre el asiento y el movimiento de una pareja sugerida.
DIAS_SUGERENCIA = 31
# Referencia que dejan los asientos registrados a partir de un movimiento sin documento: "TX-<id> ...".
REFERENCIA_TX = re.compile(r"^TX-(\d+)\b")
APLICACIONES_VENTA = ("FACTURA_VENTA", "CARTERA")
APLICACIONES_COMPRA = ("FACTURA_COMPRA", "CUENTA_POR_PAGAR")
# Documentos de pago a una factura: (app, modelo, relacion con la obligacion, tipos de aplicacion).
PAGOS = (
    ("clientes", "PagoCliente", "cartera", APLICACIONES_VENTA),
    ("proveedores", "PagoProveedor", "cuenta_pagar", APLICACIONES_COMPRA),
)


def partidas(corte: date, asientos: list[dict]) -> tuple[list[dict], list[dict]]:
    """
    Detalle de la diferencia de bancos al `corte` (fin de mes) y parejas sugeridas entre lo que quedo sin emparejar.

    `asientos` son los de cuentas bancarias hasta el corte, uno por asiento: id, uuid, numero, fecha, descripcion,
    app, modelo, documento y valor (debe menos haber). Las lineas con un asiento llevan su uuid para abrirlo.
    """
    from apps.bancos.models import ExtractoBancario, TransaccionBancaria

    historia = fecha_corte_saldos_iniciales()
    extractos = [
        e
        for e in ExtractoBancario.objects.filter(anio__lte=corte.year)
        .select_related("cuenta")
        .order_by("anio", "mes", "cuenta_id")
        if historia < date(e.anio, e.mes, 1) <= corte
    ]
    if not extractos:
        return [], []
    inicio = date(extractos[0].anio, extractos[0].mes, 1)
    movimientos = {
        t["id"]: t
        for t in TransaccionBancaria.objects.filter(extracto__in=extractos)
        .order_by("fecha", "id")
        .values("id", "extracto__cuenta_id", "fecha", "descripcion", "valor")
    }
    del_periodo = {a["id"]: a for a in asientos if a["fecha"] >= inicio and a["valor"]}

    resultado = _anteriores(inicio, extractos)
    resultado += _sin_cuadrar(corte, extractos, movimientos.values())
    sin_emparejar, solo_libro, solo_extracto = _emparejar(del_periodo, movimientos)
    resultado += sin_emparejar
    resultado.sort(key=lambda d: (-abs(d["diferencia"]), d["referencia"], d["nombre"]))
    return resultado, _sugerir(solo_libro, solo_extracto)


def _linea(
    referencia: str, nombre: str, libro: Decimal, extracto: Decimal, asiento: dict | None = None
) -> dict:
    return {
        "asiento_uuid": str(asiento["uuid"]) if asiento else None,
        "referencia": referencia,
        "nombre": nombre,
        "libro": libro,
        "modulo": extracto,
        "diferencia": libro - extracto,
    }


def _anteriores(inicio: date, extractos: list) -> list[dict]:
    """La diferencia que ya traia el saldo antes del primer extracto."""
    primeros: dict = {}
    for e in extractos:
        primeros.setdefault(e.cuenta_id, e)
    vispera = inicio - timedelta(days=1)
    libro = periodo_service.saldo_bancos(vispera)
    saldo = sum((e.saldo_inicial for e in primeros.values()), CERO)
    if libro == saldo:
        return []
    nombre = (
        f"Diferencia anterior al primer extracto (libro al {vispera:%d/%m/%Y} contra saldo inicial)"
    )
    return [_linea(vispera.isoformat(), nombre, libro, saldo)]


def _sin_cuadrar(corte: date, extractos: list, movimientos) -> list[dict]:
    """Lo que el saldo de los extractos no explica con sus movimientos, por cuenta."""
    sumas: dict = defaultdict(lambda: CERO)
    for t in movimientos:
        sumas[t["extracto__cuenta_id"]] += t["valor"]
    por_cuenta: dict = defaultdict(list)
    for e in extractos:
        por_cuenta[e.cuenta_id].append(e)
    resultado = []
    for cuenta_id, propios in por_cuenta.items():
        ultimo = propios[-1]
        del_corte = (ultimo.anio, ultimo.mes) == (corte.year, corte.month)
        final = ultimo.saldo_final if del_corte else CERO
        explicado = propios[0].saldo_inicial + sumas[cuenta_id]
        if final == explicado:
            continue
        motivo = (
            "Saldos de extracto que no cuadran con sus movimientos (o meses sin cargar)"
            if del_corte
            else f"Falta el extracto de {corte:%m/%Y}"
        )
        resultado.append(
            _linea(corte.isoformat(), f"{motivo}: {ultimo.cuenta.nombre}", explicado, final)
        )
    return resultado


def _enlaces(asientos: dict, movimientos: dict) -> list[tuple[int, int]]:
    """(asiento, movimiento) unidos por un dato registrado."""
    from apps.bancos.models import MovimientoBancarioAplicacion

    aplicaciones = list(
        MovimientoBancarioAplicacion.objects.filter(transaccion_id__in=movimientos)
        .order_by()
        .values("id", "transaccion_id", "tipo_referencia", "referencia_uuid", "monto_aplicado")
    )
    por_id = {a["id"]: a["transaccion_id"] for a in aplicaciones}
    por_documento: dict = defaultdict(list)
    for a in aplicaciones:
        por_documento[(a["tipo_referencia"], a["referencia_uuid"])].append(a)

    origenes: dict = defaultdict(dict)
    enlaces = []
    for asiento in asientos.values():
        app, modelo, pk = asiento["app"], asiento["modelo"], asiento["documento"]
        if (app, modelo) == periodo_service.ORIGEN_MOVIMIENTO_BANCARIO:
            enlaces.append((asiento["id"], pk))
        elif (app, modelo) == ("bancos", "MovimientoBancarioAplicacion"):
            enlaces.append((asiento["id"], por_id.get(pk)))
        elif app and pk:
            origenes[(app, modelo)][pk] = asiento["id"]
        else:
            referencia = REFERENCIA_TX.match(asiento["descripcion"] or "")
            movimiento = movimientos.get(int(referencia[1])) if referencia else None
            if movimiento and movimiento["fecha"] == asiento["fecha"]:
                enlaces.append((asiento["id"], movimiento["id"]))

    for app, modelo, obligacion, tipos in PAGOS:
        ids = origenes.get((app, modelo))
        if not ids:
            continue
        pagos = django_apps.get_model(app, modelo).objects.filter(id__in=ids)
        for pk, factura, propia, fecha, monto in pagos.values_list(
            "id", f"{obligacion}__factura_uuid", f"{obligacion}__uuid", "fecha", "monto"
        ):
            iguales = [
                a["transaccion_id"]
                for tipo in tipos
                for documento in (factura, propia)
                if documento
                for a in por_documento.get((tipo, documento), ())
                if a["monto_aplicado"] == abs(monto)
                and movimientos[a["transaccion_id"]]["fecha"] == fecha
            ]
            # Dos aplicaciones iguales no dicen cual es la de este pago.
            if len(iguales) == 1:
                enlaces.append((ids[pk], iguales[0]))

    for (app, modelo), campo, tipo in (
        (("gastos", "DocumentoSoporte"), "id", "GASTO"),
        (("empleados", "Devengo"), "id", "NOMINA"),
        (("empleados", "PeriodoNomina"), "periodo_id", "NOMINA"),
    ):
        ids = origenes.get((app, modelo))
        if not ids:
            continue
        clase = "Devengo" if modelo == "PeriodoNomina" else modelo
        documentos = django_apps.get_model(app, clase).objects.filter(**{f"{campo}__in": ids})
        for pk, documento in documentos.values_list(campo, "uuid"):
            enlaces.extend(
                (ids[pk], a["transaccion_id"]) for a in por_documento.get((tipo, documento), ())
            )
    return [(a, t) for a, t in enlaces if t in movimientos]


def _grupos(enlaces: list[tuple[int, int]]) -> list[tuple[set, set]]:
    """Asientos y movimientos conectados entre si por los enlaces."""
    padre: dict = {}

    def raiz(nodo):
        while padre.setdefault(nodo, nodo) != nodo:
            padre[nodo] = padre[padre[nodo]]
            nodo = padre[nodo]
        return nodo

    for asiento, movimiento in enlaces:
        padre[raiz(("a", asiento))] = raiz(("t", movimiento))
    grupos: dict = defaultdict(lambda: (set(), set()))
    for nodo in list(padre):
        tipo, pk = nodo
        grupos[raiz(nodo)][0 if tipo == "a" else 1].add(pk)
    return list(grupos.values())


def _emparejar(asientos: dict, movimientos: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """Partidas sin emparejar y, de ellas, los asientos y los movimientos que quedaron solos."""
    resultado = []
    solo_libro = []
    usados_a: set = set()
    usados_t: set = set()
    for del_grupo_a, del_grupo_t in _grupos(_enlaces(asientos, movimientos)):
        usados_a |= del_grupo_a
        usados_t |= del_grupo_t
        libro = sum((asientos[i]["valor"] for i in del_grupo_a), CERO)
        extracto = sum((movimientos[i]["valor"] for i in del_grupo_t), CERO)
        if libro == extracto:
            continue
        primero = min((asientos[i] for i in del_grupo_a), key=lambda a: (a["fecha"], a["numero"]))
        fecha = min([primero["fecha"], *(movimientos[i]["fecha"] for i in del_grupo_t)])
        nombre = (
            f"Relacionados que no suman igual ({len(del_grupo_a)} asiento(s), "
            f"{len(del_grupo_t)} movimiento(s)): {primero['numero']} {primero['descripcion']}"
        )
        resultado.append(_linea(fecha.isoformat(), nombre, libro, extracto, primero))

    libres: dict = defaultdict(list)
    for pk, movimiento in movimientos.items():
        if pk not in usados_t:
            libres[(movimiento["fecha"], movimiento["valor"])].append(movimiento)
    for pk, asiento in sorted(asientos.items()):
        if pk in usados_a:
            continue
        iguales = libres.get((asiento["fecha"], asiento["valor"]))
        if iguales:
            iguales.pop()
            continue
        solo_libro.append(asiento)
        resultado.append(
            _linea(
                f"{asiento['fecha'].isoformat()} {asiento['numero']}",
                f"En el libro y sin movimiento en el extracto: {asiento['descripcion']}",
                asiento["valor"],
                CERO,
                asiento,
            )
        )
    sueltos = [m for iguales in libres.values() for m in iguales]
    solo_extracto = list(sueltos)
    menores = [m for m in sueltos if abs(m["valor"]) < MOVIMIENTO_MENOR]
    if len(menores) > 1:
        sueltos = [m for m in sueltos if abs(m["valor"]) >= MOVIMIENTO_MENOR]
        fechas = [m["fecha"] for m in menores]
        nombre = (
            f"En el extracto y sin asiento: {len(menores)} movimientos de menos de {MOVIMIENTO_MENOR:,.0f} "
            f"entre {min(fechas):%d/%m/%Y} y {max(fechas):%d/%m/%Y}"
        )
        total = sum((m["valor"] for m in menores), CERO)
        resultado.append(_linea(max(fechas).isoformat(), nombre, CERO, total))
    for movimiento in sueltos:
        resultado.append(
            _linea(
                movimiento["fecha"].isoformat(),
                f"En el extracto y sin asiento: {movimiento['descripcion']}",
                CERO,
                movimiento["valor"],
            )
        )
    return resultado, solo_libro, solo_extracto


def _sugerir(asientos: list[dict], movimientos: list[dict]) -> list[dict]:
    """
    Parejas de un asiento y un movimiento sueltos con el mismo valor (hasta la tolerancia) y fechas cercanas.

    Cada uno aparece en una sola pareja, la mas cercana; `alternativas` cuenta las otras que tambien eran posibles.
    """
    tolerancia = periodo_service.TOLERANCIA_CONCILIACION
    por_valor: dict = defaultdict(list)
    for movimiento in movimientos:
        if abs(movimiento["valor"]) >= MOVIMIENTO_MENOR:
            por_valor[int(movimiento["valor"])].append(movimiento)

    candidatas = []
    for a in asientos:
        entero = int(a["valor"])
        for t in (t for v in (entero - 1, entero, entero + 1) for t in por_valor.get(v, ())):
            dias = abs((t["fecha"] - a["fecha"]).days)
            distancia = abs(a["valor"] - t["valor"])
            if dias <= DIAS_SUGERENCIA and distancia <= tolerancia and a["valor"] * t["valor"] > 0:
                candidatas.append((dias, distancia, a["fecha"], a["id"], t["id"], a, t))

    de_asiento = Counter(c[3] for c in candidatas)
    de_movimiento = Counter(c[4] for c in candidatas)
    usados_a: set = set()
    usados_t: set = set()
    resultado = []
    for dias, _, _, asiento_id, movimiento_id, a, t in sorted(candidatas, key=lambda c: c[:5]):
        if asiento_id in usados_a or movimiento_id in usados_t:
            continue
        usados_a.add(asiento_id)
        usados_t.add(movimiento_id)
        resultado.append(
            {
                "asiento": a["numero"],
                "asiento_uuid": str(a["uuid"]),
                "fecha_libro": a["fecha"],
                "descripcion_libro": a["descripcion"],
                "libro": a["valor"],
                "fecha_extracto": t["fecha"],
                "descripcion_extracto": t["descripcion"],
                "extracto": t["valor"],
                "dias": dias,
                "alternativas": de_asiento[asiento_id] + de_movimiento[movimiento_id] - 2,
            }
        )
    resultado.sort(key=lambda s: (s["alternativas"] > 0, s["dias"], -abs(s["libro"]), s["asiento"]))
    return resultado


def asientos_de_banco(movimientos) -> list[dict]:
    """Un renglon por asiento a partir de las lineas de cuentas bancarias (`MovimientoContable`)."""
    campos = {
        "id": "asiento_id",
        "uuid": "asiento__uuid",
        "numero": "asiento__numero",
        "fecha": "asiento__fecha",
        "descripcion": "asiento__descripcion",
        "app": "asiento__documento_origen_app",
        "modelo": "asiento__documento_origen_modelo",
        "documento": "asiento__documento_origen_id",
    }
    filas = (
        movimientos.order_by()
        .values(*campos.values())
        .annotate(debe=Sum("debe"), haber=Sum("haber"))
    )
    return [
        {**{clave: f[campo] for clave, campo in campos.items()}, "valor": f["debe"] - f["haber"]}
        for f in filas
    ]
