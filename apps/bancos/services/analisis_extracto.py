"""
Analisis previo de un extracto bancario, SIN guardar nada.

El archivo manda: de el salen la cuenta, el periodo y los saldos, y la pantalla de carga se rellena con eso en
lugar de pedirselo al usuario (un mes o una cuenta mal elegidos son el error mas comun). Aqui tambien se valida
el contenido: que cuadre por dentro, que sus fechas caigan en el periodo, que la cuenta exista, que el mes no
este ya cargado y que encadene con el saldo del mes anterior.

Cada comprobacion es `{codigo, nivel, mensaje}` con nivel `ok` | `aviso` | `error`; `puede_importar` es False si
hay algun `error`.
"""

from __future__ import annotations

import calendar
import contextlib
import datetime
import re
import unicodedata
from decimal import Decimal

from rest_framework.exceptions import ValidationError

from apps.bancos.models import CuentaBancaria, ExtractoBancario
from apps.bancos.services.importers import get_importer_for
from apps.bancos.services.importers.base import StatementParsingError, UnsupportedFormatError

TOLERANCIA = Decimal("0.01")
MESES = (
    "",
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
)


def _digitos(texto) -> str:
    return re.sub(r"\D", "", str(texto or ""))


def _normalizar(texto) -> str:
    base = unicodedata.normalize("NFD", str(texto or "").strip().lower())
    return re.sub(
        r"[^a-z0-9]+", " ", "".join(c for c in base if unicodedata.category(c) != "Mn")
    ).strip()


def _chequeo(codigo: str, nivel: str, mensaje: str) -> dict:
    return {"codigo": codigo, "nivel": nivel, "mensaje": mensaje}


def _fmt(valor: Decimal | None) -> str:
    """Formato colombiano (1.234.567,89), el mismo del resto de la pantalla."""
    if valor is None:
        return "—"
    return f"{valor:,.2f}".translate(str.maketrans(",.", ".,"))


def _fecha_texto(fecha: datetime.date) -> str:
    return fecha.strftime("%d/%m/%Y")


def _leer(archivo, nombre: str):
    nombre = nombre or ""
    if nombre.lower().endswith(".zip"):
        raise ValidationError(
            "Un ZIP no se importa directamente: sus movimientos no traen saldos, y sin ellos no se puede "
            "validar que el extracto cuadre. Sube el extracto mensual en Excel que descarga el banco."
        )
    try:
        importador = get_importer_for(nombre)
        return importador.importar(archivo, nombre)
    except (UnsupportedFormatError, StatementParsingError) as exc:
        raise ValidationError(str(exc)) from exc


def _resolver_fechas(estado) -> tuple[list[tuple[int, datetime.date | None, object]], str | None]:
    """(fila, fecha, transaccion) con el año resuelto desde el periodo declarado del archivo."""
    desde, hasta = estado.periodo_desde, estado.periodo_hasta
    resueltas = []
    for tx in estado.transactions:
        fecha = tx.fecha
        if fecha is None and tx.dia_sin_anio and tx.mes_sin_anio and desde and hasta:
            for anio in sorted({desde.year, hasta.year}):
                with contextlib.suppress(ValueError):
                    candidata = datetime.date(anio, tx.mes_sin_anio, tx.dia_sin_anio)
                    if desde <= candidata <= hasta:
                        fecha = candidata
                        break
        resueltas.append((tx.source_row_number, fecha, tx))
    return resueltas, None


def _periodo(estado, resueltas) -> tuple[int, int] | None:
    """(anio, mes) del extracto: el mes de HASTA (DESDE es el cierre del mes anterior); sin encabezado, el mes
    de los movimientos si traen año."""
    if estado.periodo_hasta:
        return estado.periodo_hasta.year, estado.periodo_hasta.month
    fechas = [f for _, f, _ in resueltas if f]
    if fechas:
        mayor = max(fechas)
        return mayor.year, mayor.month
    return None


def buscar_cuenta(numero_archivo: str | None) -> CuentaBancaria | None:
    digitos = _digitos(numero_archivo)
    if not digitos:
        return None
    for cuenta in CuentaBancaria.objects.all():
        if _digitos(cuenta.numero) == digitos:
            return cuenta
    return None


def analizar(archivo, nombre: str, cuenta: CuentaBancaria | None = None) -> dict:
    estado = _leer(archivo, nombre)
    resueltas, _ = _resolver_fechas(estado)
    periodo = _periodo(estado, resueltas)
    checks: list[dict] = []

    # ── cuenta ───────────────────────────────────────────────────────────
    sugerida = buscar_cuenta(estado.cuenta_numero)
    if estado.cuenta_numero:
        if sugerida is None:
            checks.append(
                _chequeo(
                    "cuenta",
                    "error",
                    f"La cuenta {estado.cuenta_numero} del archivo no esta registrada. Crea primero esa "
                    "cuenta bancaria y vuelve a subir el extracto.",
                )
            )
        elif cuenta is not None and cuenta.pk != sugerida.pk:
            checks.append(
                _chequeo(
                    "cuenta",
                    "error",
                    f"El archivo es de la cuenta {sugerida.nombre} ({estado.cuenta_numero}), no de "
                    f"{cuenta.nombre} ({cuenta.numero}).",
                )
            )
        else:
            checks.append(
                _chequeo("cuenta", "ok", f"Cuenta {sugerida.nombre} ({estado.cuenta_numero}).")
            )
    else:
        checks.append(
            _chequeo(
                "cuenta",
                "aviso",
                "El archivo no dice de que cuenta es: confirma la cuenta a mano.",
            )
        )
    cuenta_final = cuenta or sugerida

    # ── periodo ──────────────────────────────────────────────────────────
    anio = mes = None
    if periodo:
        anio, mes = periodo
        rango = ""
        if estado.periodo_desde and estado.periodo_hasta:
            rango = (
                f" ({_fecha_texto(estado.periodo_desde)} al {_fecha_texto(estado.periodo_hasta)})"
            )
        checks.append(_chequeo("periodo", "ok", f"Periodo: {MESES[mes]} {anio}{rango}."))
        hasta = estado.periodo_hasta
        if hasta and hasta.day != calendar.monthrange(hasta.year, hasta.month)[1]:
            checks.append(
                _chequeo(
                    "periodo_completo",
                    "aviso",
                    f"El extracto termina el {_fecha_texto(hasta)}, no a fin de mes: parece un corte "
                    "parcial.",
                )
            )
        if hasta and hasta > datetime.date.today():
            checks.append(_chequeo("periodo_futuro", "aviso", "El periodo termina despues de hoy."))
    else:
        checks.append(
            _chequeo(
                "periodo",
                "aviso",
                "El archivo no dice a que mes corresponde: elige el mes y el año a mano.",
            )
        )

    # ── movimientos y cuadre ─────────────────────────────────────────────
    txs = [t for _, _, t in resueltas]
    creditos = sum((t.valor for t in txs if t.valor >= 0), Decimal("0"))
    debitos = sum((-t.valor for t in txs if t.valor < 0), Decimal("0"))
    saldo_inicial = estado.saldo_inicial_declarado
    if saldo_inicial is None and txs:
        saldo_inicial = txs[0].saldo - txs[0].valor
    saldo_final = estado.saldo_final_declarado
    if saldo_final is None and txs:
        saldo_final = txs[-1].saldo
    checks.append(
        _chequeo(
            "movimientos",
            "ok",
            f"{len(txs)} movimientos: abonos {_fmt(creditos)}, cargos {_fmt(debitos)}.",
        )
    )
    if estado.filas_omitidas:
        checks.append(
            _chequeo(
                "filas_omitidas",
                "aviso",
                f"{estado.filas_omitidas} fila(s) no se pudieron leer: {'; '.join(estado.errores[:3])}",
            )
        )

    if saldo_inicial is not None and saldo_final is not None:
        esperado = saldo_inicial + creditos - debitos
        if abs(esperado - saldo_final) > TOLERANCIA:
            checks.append(
                _chequeo(
                    "cuadre",
                    "error",
                    f"No cuadra: saldo inicial {_fmt(saldo_inicial)} + abonos {_fmt(creditos)} - cargos "
                    f"{_fmt(debitos)} = {_fmt(esperado)}, pero el saldo final es {_fmt(saldo_final)}.",
                )
            )
        else:
            checks.append(
                _chequeo(
                    "cuadre",
                    "ok",
                    f"Cuadra: {_fmt(saldo_inicial)} + abonos - cargos = {_fmt(saldo_final)}.",
                )
            )

    for etiqueta, declarado, calculado in (
        ("abonos", estado.total_creditos_declarado, creditos),
        ("cargos", estado.total_debitos_declarado, debitos),
    ):
        if declarado is not None and abs(declarado - calculado) > TOLERANCIA:
            checks.append(
                _chequeo(
                    f"total_{etiqueta}",
                    "error",
                    f"El resumen del banco dice {etiqueta} {_fmt(declarado)}, pero los movimientos suman "
                    f"{_fmt(calculado)}: falta o sobra alguna fila.",
                )
            )

    if txs and saldo_inicial is not None:
        corrido = saldo_inicial
        for numero, _, tx in resueltas:
            corrido += tx.valor
            if abs(corrido - tx.saldo) > TOLERANCIA:
                checks.append(
                    _chequeo(
                        "saldo_corrido",
                        "error",
                        f"El saldo de la fila {numero} ({tx.descripcion[:30]}) es {_fmt(tx.saldo)}, pero "
                        f"deberia ser {_fmt(corrido)}: hay un movimiento mal leido o faltante antes.",
                    )
                )
                break

    if estado.periodo_desde and estado.periodo_hasta:
        fuera = [
            n
            for n, f, _ in resueltas
            if f is None or not (estado.periodo_desde <= f <= estado.periodo_hasta)
        ]
        if fuera:
            checks.append(
                _chequeo(
                    "fechas",
                    "error",
                    f"{len(fuera)} movimiento(s) caen fuera del periodo del extracto (filas "
                    f"{', '.join(str(n) for n in fuera[:5])}).",
                )
            )
        else:
            checks.append(_chequeo("fechas", "ok", "Todas las fechas caen dentro del periodo."))

    # ── contra lo ya cargado ─────────────────────────────────────────────
    existente = None
    continuidad = None
    if cuenta_final is not None and anio and mes:
        existente = ExtractoBancario.objects.filter(cuenta=cuenta_final, anio=anio, mes=mes).first()
        if existente is not None:
            n = existente.transacciones.count()
            estado_txt = f"procesado, {n} movimientos" if existente.procesado else "sin procesar"
            checks.append(
                _chequeo(
                    "duplicado",
                    "error",
                    f"{MESES[mes]} {anio} ya esta cargado en esta cuenta ({estado_txt}). Para reemplazarlo, "
                    "elimina primero ese extracto.",
                )
            )
        anterior_anio, anterior_mes = (anio, mes - 1) if mes > 1 else (anio - 1, 12)
        previo = ExtractoBancario.objects.filter(
            cuenta=cuenta_final, anio=anterior_anio, mes=anterior_mes, procesado=True
        ).first()
        if previo is not None and saldo_inicial is not None:
            continuidad = {
                "mes_anterior": f"{MESES[anterior_mes]} {anterior_anio}",
                "saldo_final": str(previo.saldo_final),
            }
            if abs(previo.saldo_final - saldo_inicial) > TOLERANCIA:
                checks.append(
                    _chequeo(
                        "continuidad",
                        "aviso",
                        f"El saldo inicial ({_fmt(saldo_inicial)}) no coincide con el saldo final de "
                        f"{MESES[anterior_mes]} {anterior_anio} ({_fmt(previo.saldo_final)}): revisa si "
                        "falta un extracto o alguno esta mal.",
                    )
                )
            else:
                checks.append(
                    _chequeo(
                        "continuidad",
                        "ok",
                        f"Empalma con {MESES[anterior_mes]} {anterior_anio} (saldo {_fmt(saldo_inicial)}).",
                    )
                )
        elif ExtractoBancario.objects.filter(cuenta=cuenta_final, procesado=True).exists():
            checks.append(
                _chequeo(
                    "continuidad",
                    "aviso",
                    f"No hay extracto de {MESES[anterior_mes]} {anterior_anio}: no se puede comprobar que "
                    "este empalme con el anterior.",
                )
            )

    # ── titular ──────────────────────────────────────────────────────────
    if estado.titular:
        from apps.empresa.models import Empresa

        empresa = Empresa.get_solo()
        if empresa and _normalizar(empresa.razon_social) != _normalizar(estado.titular):
            checks.append(
                _chequeo(
                    "titular",
                    "aviso",
                    f"El titular del archivo ({estado.titular}) no es la empresa configurada "
                    f"({empresa.razon_social}).",
                )
            )

    return {
        "formato": estado.source_format,
        "archivo": estado.source_file_name,
        "titular": estado.titular,
        "cuenta_numero": estado.cuenta_numero,
        "cuenta": (
            {
                "uuid": str(cuenta_final.uuid),
                "nombre": cuenta_final.nombre,
                "numero": cuenta_final.numero,
                "activo": cuenta_final.activo,
            }
            if cuenta_final
            else None
        ),
        "periodo": (
            {
                "anio": anio,
                "mes": mes,
                "mes_nombre": MESES[mes],
                "desde": estado.periodo_desde.isoformat() if estado.periodo_desde else None,
                "hasta": estado.periodo_hasta.isoformat() if estado.periodo_hasta else None,
            }
            if anio and mes
            else None
        ),
        "saldo_inicial": str(saldo_inicial) if saldo_inicial is not None else None,
        "saldo_final": str(saldo_final) if saldo_final is not None else None,
        "total_abonos": str(creditos),
        "total_cargos": str(debitos),
        "movimientos": len(txs),
        "muestra": [
            {
                "fecha": f.isoformat() if f else None,
                "descripcion": t.descripcion,
                "valor": str(t.valor),
                "saldo": str(t.saldo),
            }
            for _, f, t in resueltas[:5]
        ],
        "extracto_existente": (
            {"uuid": str(existente.uuid), "procesado": existente.procesado} if existente else None
        ),
        "continuidad": continuidad,
        "checks": checks,
        "puede_importar": not any(c["nivel"] == "error" for c in checks),
    }


def discrepancias(archivo, nombre: str, cuenta: CuentaBancaria, mes: int, anio: int) -> list[str]:
    """Lo que el archivo dice de si mismo contra lo elegido al subirlo. Vacio si coincide o si el archivo no
    declara cuenta/periodo (CSV, PDF): solo se discute lo que el archivo afirma de forma explicita."""
    try:
        estado = _leer(archivo, nombre)
    except ValidationError:
        return []
    finally:
        with contextlib.suppress(Exception):
            archivo.seek(0)
    problemas = []
    digitos = _digitos(estado.cuenta_numero)
    if digitos and digitos != _digitos(cuenta.numero):
        problemas.append(
            f"El archivo es de la cuenta {estado.cuenta_numero}, pero elegiste {cuenta.nombre} "
            f"({cuenta.numero})."
        )
    hasta = estado.periodo_hasta
    if hasta and (hasta.year, hasta.month) != (anio, mes):
        problemas.append(
            f"El archivo corresponde a {MESES[hasta.month]} {hasta.year}, pero elegiste "
            f"{MESES[mes]} {anio}."
        )
    return problemas
