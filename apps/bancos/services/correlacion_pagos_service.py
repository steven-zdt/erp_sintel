"""
Correlacion de soportes de pago del correo con movimientos del extracto (Plan del Agente de Correlacion,
Fase 2: motor en SIMULACION).

Solo LEE: no crea propuestas, no vincula, no aplica pagos ni toca Cartera, Facturas o contabilidad. Consume lo
que ya existe -- `SoportePagoCorreo` (Maildigester/Bancos) y `TransaccionBancaria` (importador de extractos) --
y no vuelve a leer ningun buzon. Las decisiones (confirmar, aplicar a Cartera) siguen en los servicios de Bancos.

Principios (plan §5):
- El correo es evidencia de que existe un comprobante; el extracto, de que hubo un movimiento. Una coincidencia
  es una PROPUESTA con razones, nunca un pago.
- Bandas explicables, no probabilidades: FUERTE / PROBABLE / DEBIL / CONTRADICTORIA.
- Sin tolerancia monetaria oculta: la tolerancia es un parametro versionado (por defecto 0) y la diferencia
  exacta se muestra siempre.
- Nunca se inventa una fecha: si el soporte no trae fecha de operacion, la fecha no cuenta como evidencia (la de
  recepcion del correo se informa aparte).
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal

from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce

from apps.bancos.models import MovimientoBancarioAplicacion, SoportePagoCorreo, TransaccionBancaria

from .emparejamiento_service import _palabras_cubiertas, _solo_digitos, _tokens

CERO = Decimal("0.00")

FUERTE = "FUERTE"
PROBABLE = "PROBABLE"
DEBIL = "DEBIL"
CONTRADICTORIA = "CONTRADICTORIA"
ORDEN_BANDA = {FUERTE: 3, PROBABLE: 2, DEBIL: 1, CONTRADICTORIA: 0}


@dataclass(frozen=True)
class ReglasCorrelacion:
    """Parametros versionados: nada de umbrales sueltos en los ViewSets."""

    version: str = "2026-11-v2"
    ventana_dias: int = 4
    # v2 (decision del usuario 2026-11-12, tras el piloto de la Fase 7: 3 aciertos de 3, 0 errores): un pago de
    # varias facturas se busca primero en el buzon; si ningun soporte lo explica y sus facturas salen de una
    # UNICA combinacion de saldos del cliente que suma exacto el abono, se propone (siempre con confirmacion
    # humana) en vez de quedar en revision manual. Varias combinaciones posibles siguen yendo a revision.
    proponer_combinacion_unica_sin_soporte: bool = True
    largo_min_referencia: int = 6
    tolerancia_monto: Decimal = Decimal("0.00")
    max_candidatos_por_soporte: int = 5
    max_filas_por_lista: int = 200
    # Abonos del banco que no son cobros de clientes (intereses, reversos de cargos propios). Se comparan con el
    # INICIO de la descripcion del extracto, en mayusculas.
    prefijos_no_cobro: tuple[str, ...] = (
        "ABONO INTERESES",
        "INTERESES",
        "REV ",
        "REVERSO",
        "REVERSION",
    )


def _reglas_publicas(reglas: ReglasCorrelacion) -> dict:
    datos = asdict(reglas)
    datos["tolerancia_monto"] = str(reglas.tolerancia_monto)
    datos["prefijos_no_cobro"] = list(reglas.prefijos_no_cobro)
    return datos


def es_abono_no_cobro(tx, reglas: ReglasCorrelacion) -> bool:
    descripcion = (tx.descripcion or "").strip().upper()
    return any(descripcion.startswith(p) for p in reglas.prefijos_no_cobro)


def _alnum(texto: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", (texto or "").upper())


def _cop(valor) -> str:
    return f"{Decimal(valor or 0):.2f}"


def _pesos(valor) -> str:
    """Para los mensajes: pesos sin decimales y con punto de miles ($4.859.319)."""
    n = round(Decimal(valor or 0))
    return ("-$" if n < 0 else "$") + f"{abs(n):,}".replace(",", ".")


class CorrelacionPagosService:
    # ------------------------------------------------------------------ universo (selectores)
    @staticmethod
    def movimientos_elegibles(desde=None, hasta=None, cuenta_uuid=None):
        """Abonos (valor > 0) de cuentas activas, con el valor ya aplicado y el disponible."""
        qs = (
            TransaccionBancaria.objects.filter(valor__gt=0, extracto__cuenta__activo=True)
            .select_related("extracto", "extracto__cuenta")
            .annotate(
                _aplicado=Coalesce(
                    Sum("aplicaciones__monto_aplicado"),
                    Value(CERO),
                    output_field=DecimalField(max_digits=15, decimal_places=2),
                )
            )
        )
        if desde:
            qs = qs.filter(fecha__gte=desde)
        if hasta:
            qs = qs.filter(fecha__lte=hasta)
        if cuenta_uuid:
            qs = qs.filter(extracto__cuenta__uuid=cuenta_uuid)
        return list(qs.order_by("fecha", "id"))

    @staticmethod
    def soportes_elegibles(desde=None, hasta=None):
        """Soportes de cobro: no ignorados y que no son pagos salientes."""
        qs = (
            SoportePagoCorreo.objects.exclude(estado=SoportePagoCorreo.Estado.IGNORADO)
            .exclude(sentido="SALIDA")
            .select_related("cuenta_bancaria", "transaccion", "transaccion__extracto")
        )
        if desde:
            qs = qs.filter(Q(fecha_pago__gte=desde) | Q(fecha_pago__isnull=True))
        if hasta:
            qs = qs.filter(Q(fecha_pago__lte=hasta) | Q(fecha_pago__isnull=True))
        return list(qs.order_by("-recibido_en", "-id"))

    # ------------------------------------------------------------------ evaluacion de un par
    @classmethod
    def evaluar(cls, soporte, tx, reglas: ReglasCorrelacion | None = None) -> dict:
        """
        Compara un soporte con un movimiento y devuelve banda, senales (con su fuerza), contradicciones y
        las diferencias exactas. No consulta ni escribe nada.
        """
        reglas = reglas or ReglasCorrelacion()
        senales: list[dict] = []
        contradicciones: list[str] = []
        texto_tx = f"{tx.descripcion or ''} {tx.dcto or ''}"
        tx_alnum = _alnum(texto_tx)
        disponible = tx.valor - getattr(tx, "_aplicado", CERO)

        # --- referencia bancaria
        ref = _alnum(soporte.referencia)
        ref_coincide = len(ref) >= reglas.largo_min_referencia and ref in tx_alnum
        if ref_coincide:
            senales.append(
                {
                    "codigo": "REFERENCIA",
                    "fuerza": "fuerte",
                    "texto": f"La referencia {soporte.referencia} del soporte aparece en el movimiento",
                }
            )

        # --- monto (diferencia exacta, sin ajustes)
        diferencia = None
        monto_exacto = False
        if soporte.monto is not None:
            diferencia = tx.valor - soporte.monto
            monto_exacto = abs(diferencia) <= reglas.tolerancia_monto
            if monto_exacto:
                senales.append(
                    {
                        "codigo": "MONTO",
                        "fuerza": "media",
                        "texto": "El valor del soporte es igual al del movimiento",
                    }
                )
            elif ref_coincide:
                contradicciones.append(
                    f"La referencia coincide pero el valor difiere en {_pesos(diferencia)}"
                )

        # --- cuenta destino
        if soporte.cuenta_bancaria_id:
            if soporte.cuenta_bancaria_id == tx.extracto.cuenta_id:
                senales.append(
                    {
                        "codigo": "CUENTA_DESTINO",
                        "fuerza": "media",
                        "texto": f"El soporte indica la cuenta {tx.extracto.cuenta.nombre}",
                    }
                )
            else:
                contradicciones.append(
                    "La cuenta destino del soporte es otra cuenta: "
                    f"{soporte.cuenta_bancaria.nombre} frente a {tx.extracto.cuenta.nombre}"
                )

        # --- fecha: solo la fecha de operacion del soporte cuenta; la del correo se informa aparte
        dias = None
        fecha_en_ventana = False
        if soporte.fecha_pago:
            dias = (tx.fecha - soporte.fecha_pago).days
            fecha_en_ventana = abs(dias) <= reglas.ventana_dias
            if fecha_en_ventana:
                senales.append(
                    {
                        "codigo": "FECHA",
                        "fuerza": "debil",
                        "texto": f"La fecha del pago esta a {abs(dias)} dia(s) del movimiento",
                    }
                )

        # --- identificacion del pagador
        identificado = False
        doc = _solo_digitos(soporte.documento_tercero).lstrip("0")
        if len(doc) >= 7 and doc in _solo_digitos(texto_tx):
            identificado = True
            senales.append(
                {
                    "codigo": "NIT",
                    "fuerza": "media",
                    "texto": f"El NIT {soporte.documento_tercero} del soporte aparece en el movimiento",
                }
            )
        else:
            propios = _tokens(soporte.pagador)
            if len(propios) >= 2 and _palabras_cubiertas(propios, _tokens(tx.descripcion)) == len(
                propios
            ):
                identificado = True
                senales.append(
                    {
                        "codigo": "PAGADOR",
                        "fuerza": "media",
                        "texto": f"El pagador '{soporte.pagador}' aparece en el movimiento",
                    }
                )

        # --- factura citada
        facturas = [f for f in re.split(r"[,;\s]+", soporte.facturas_referidas or "") if f]
        citadas = [f for f in facturas if len(_alnum(f)) >= 3 and _alnum(f) in tx_alnum]
        if citadas:
            senales.append(
                {
                    "codigo": "FACTURA",
                    "fuerza": "media",
                    "texto": f"El movimiento cita la factura {', '.join(citadas)}",
                }
            )

        # --- contradicciones de estado
        ya_vinculado = soporte.transaccion_id == tx.id
        if ya_vinculado:
            senales.append(
                {
                    "codigo": "VINCULO_EXISTENTE",
                    "fuerza": "fuerte",
                    "texto": "El soporte ya esta vinculado a este movimiento",
                }
            )
        if not ya_vinculado and disponible < (soporte.monto or CERO) and disponible < tx.valor:
            contradicciones.append(
                f"El movimiento ya tiene aplicado {_pesos(getattr(tx, '_aplicado', CERO))} "
                f"y solo quedan {_pesos(disponible)} disponibles"
            )
        if soporte.transaccion_id and soporte.transaccion_id != tx.id:
            contradicciones.append("El soporte ya esta vinculado a otro movimiento")

        codigos = {s["codigo"] for s in senales}
        if contradicciones:
            banda = CONTRADICTORIA
        elif ref_coincide and monto_exacto:
            banda = FUERTE
        elif ya_vinculado and monto_exacto:
            banda = FUERTE
        elif (
            monto_exacto
            and "CUENTA_DESTINO" in codigos
            and fecha_en_ventana
            and (identificado or citadas)
        ):
            banda = FUERTE
        elif (
            monto_exacto
            and fecha_en_ventana
            and (identificado or citadas or "CUENTA_DESTINO" in codigos)
        ):
            banda = PROBABLE
        elif monto_exacto and "CUENTA_DESTINO" in codigos and (identificado or citadas):
            banda = PROBABLE
        else:
            banda = DEBIL

        return {
            "banda": banda,
            "senales": senales,
            "contradicciones": contradicciones,
            "diferencias": {
                "valor_soporte": _cop(soporte.monto) if soporte.monto is not None else None,
                "valor_banco": _cop(tx.valor),
                "diferencia_valor": _cop(diferencia) if diferencia is not None else None,
                "dias_entre_fechas": dias,
                "fecha_soporte": soporte.fecha_pago.isoformat() if soporte.fecha_pago else None,
                "fecha_movimiento": tx.fecha.isoformat(),
                "recibido_en": soporte.recibido_en.isoformat() if soporte.recibido_en else None,
            },
            "disponible_movimiento": _cop(disponible),
        }

    # ------------------------------------------------------------------ generacion de candidatos
    @classmethod
    def _candidatos_de(cls, soporte, movimientos, por_monto, reglas) -> list:
        """Movimientos que merecen compararse: referencia, o valor igual con fecha/cuenta compatible."""
        vistos = {}
        ref = _alnum(soporte.referencia)
        if len(ref) >= reglas.largo_min_referencia:
            for tx in movimientos:
                if ref in _alnum(f"{tx.descripcion or ''} {tx.dcto or ''}"):
                    vistos[tx.id] = tx
        if soporte.monto is not None:
            for tx in por_monto.get(soporte.monto.quantize(CERO), []):
                if soporte.fecha_pago:
                    if abs((tx.fecha - soporte.fecha_pago).days) <= reglas.ventana_dias:
                        vistos[tx.id] = tx
                elif (
                    soporte.cuenta_bancaria_id
                    and soporte.cuenta_bancaria_id == tx.extracto.cuenta_id
                ):
                    vistos[tx.id] = tx
        if soporte.transaccion_id:
            for tx in por_monto.get(soporte.transaccion.valor.quantize(CERO), []):
                if tx.id == soporte.transaccion_id:
                    vistos[tx.id] = tx
        return list(vistos.values())

    @staticmethod
    def _ref_publica(soporte) -> dict:
        return {
            "uuid": str(soporte.uuid),
            "remitente": soporte.remitente,
            "asunto": soporte.asunto,
            "banco": soporte.banco,
            "referencia": soporte.referencia,
            "valor": _cop(soporte.monto) if soporte.monto is not None else None,
            "fecha_pago": soporte.fecha_pago.isoformat() if soporte.fecha_pago else None,
            "recibido_en": soporte.recibido_en.isoformat() if soporte.recibido_en else None,
            "pagador": soporte.pagador,
            "documento_tercero": soporte.documento_tercero,
            "estado": soporte.estado,
            "nombre_adjunto": soporte.nombre_adjunto,
        }

    @staticmethod
    def _tx_publica(tx) -> dict:
        return {
            "uuid": str(tx.uuid),
            "fecha": tx.fecha.isoformat(),
            "descripcion": tx.descripcion,
            "documento": tx.dcto,
            "valor": _cop(tx.valor),
            "aplicado": _cop(getattr(tx, "_aplicado", CERO)),
            "cuenta": tx.extracto.cuenta.nombre,
            "conciliado": tx.conciliado,
        }

    # ------------------------------------------------------------------ simulacion completa
    @classmethod
    def simular(
        cls,
        desde: date | None = None,
        hasta: date | None = None,
        cuenta_uuid=None,
        reglas: ReglasCorrelacion | None = None,
    ) -> dict:
        """
        Corre la correlacion sobre lo ya indexado y devuelve el reporte. No persiste nada: puede repetirse
        cuantas veces se quiera y siempre da lo mismo para los mismos datos.
        """
        reglas = reglas or ReglasCorrelacion()
        movimientos = cls.movimientos_elegibles(desde, hasta, cuenta_uuid)
        soportes = cls.soportes_elegibles(desde, hasta)
        por_monto = defaultdict(list)
        for tx in movimientos:
            por_monto[tx.valor.quantize(CERO)].append(tx)

        propuestas, sin_movimiento, sin_datos = [], [], 0
        mejor_por_tx = defaultdict(list)  # tx.id -> [(soporte, banda)]
        for s in soportes:
            if s.monto is None and len(_alnum(s.referencia)) < reglas.largo_min_referencia:
                sin_datos += 1
                continue
            evaluados = []
            for tx in cls._candidatos_de(s, movimientos, por_monto, reglas):
                ev = cls.evaluar(s, tx, reglas)
                evaluados.append((ev, tx))
            evaluados.sort(key=lambda p: (-ORDEN_BANDA[p[0]["banda"]], -len(p[0]["senales"])))
            utiles = [p for p in evaluados if p[0]["banda"] != DEBIL or len(evaluados) == 1]
            if not evaluados:
                sin_movimiento.append(cls._ref_publica(s))
                continue
            mejor_banda = evaluados[0][0]["banda"]
            empatados = [p for p in evaluados if p[0]["banda"] == mejor_banda]
            ambigua = mejor_banda in (FUERTE, PROBABLE) and len(empatados) > 1
            propuestas.append(
                {
                    "soporte": cls._ref_publica(s),
                    "banda": mejor_banda,
                    "ambigua": ambigua,
                    "candidatos": [
                        {**ev, "movimiento": cls._tx_publica(tx)}
                        for ev, tx in (utiles or evaluados)[: reglas.max_candidatos_por_soporte]
                    ],
                }
            )
            for ev, tx in evaluados:
                if ev["banda"] in (FUERTE, PROBABLE):
                    mejor_por_tx[tx.id].append((s, ev["banda"]))

        con_candidato = {
            p["candidatos"][0]["movimiento"]["uuid"]
            for p in propuestas
            if p["banda"] != CONTRADICTORIA
        }
        sin_soporte = [
            cls._tx_publica(tx)
            for tx in movimientos
            if str(tx.uuid) not in con_candidato
            and not tx.conciliado
            and tx.valor - tx._aplicado > CERO
            and not es_abono_no_cobro(tx, reglas)
        ]
        inconsistencias = cls._inconsistencias(soportes, movimientos, mejor_por_tx, reglas)

        por_banda = defaultdict(int)
        for p in propuestas:
            por_banda[p["banda"]] += 1
        limite = reglas.max_filas_por_lista
        return {
            "modo": "dry_run",
            "reglas": _reglas_publicas(reglas),
            "filtros": {
                "desde": desde.isoformat() if desde else None,
                "hasta": hasta.isoformat() if hasta else None,
                "cuenta": str(cuenta_uuid) if cuenta_uuid else None,
            },
            "resumen": {
                "soportes_evaluados": len(soportes),
                "soportes_sin_valor_ni_referencia": sin_datos,
                "movimientos_de_entrada": len(movimientos),
                "propuestas": len(propuestas),
                "por_banda": {
                    b: por_banda.get(b, 0) for b in (FUERTE, PROBABLE, DEBIL, CONTRADICTORIA)
                },
                "propuestas_ambiguas": sum(1 for p in propuestas if p["ambigua"]),
                "soportes_sin_movimiento": len(sin_movimiento),
                "movimientos_sin_soporte": len(sin_soporte),
                "inconsistencias": len(inconsistencias),
            },
            "propuestas": propuestas[:limite],
            "soportes_sin_movimiento": sin_movimiento[:limite],
            "movimientos_sin_soporte": sin_soporte[:limite],
            "inconsistencias": inconsistencias[:limite],
        }

    # ------------------------------------------------------------------ inconsistencias
    @classmethod
    def _inconsistencias(cls, soportes, movimientos, mejor_por_tx, reglas) -> list[dict]:
        from apps.clientes.models import PagoCliente

        salida: list[dict] = []

        # Un mismo pago con dos soportes (reenvio, otra copia): comparten valor y referencia o fecha+pagador.
        grupos = defaultdict(list)
        for s in soportes:
            if s.monto is None:
                continue
            ref = _alnum(s.referencia)
            if len(ref) >= reglas.largo_min_referencia:
                grupos[("ref", ref, s.monto)].append(s)
            elif s.fecha_pago and s.pagador:
                grupos[("fp", s.fecha_pago, s.monto, _alnum(s.pagador))].append(s)
        for clave, miembros in grupos.items():
            if len(miembros) > 1:
                salida.append(
                    {
                        "tipo": "SOPORTE_DUPLICADO",
                        "severidad": "aviso",
                        "detalle": "Varios soportes con el mismo valor y "
                        + ("referencia" if clave[0] == "ref" else "fecha y pagador")
                        + ": probablemente es un mismo pago. No debe aplicarse dos veces.",
                        "soportes": [str(m.uuid) for m in miembros],
                    }
                )

        # Un vinculo hecho a mano cuyo valor no coincide con el movimiento.
        for s in soportes:
            if s.transaccion_id and s.monto is not None and s.transaccion.valor != s.monto:
                salida.append(
                    {
                        "tipo": "VINCULO_CON_DIFERENCIA",
                        "severidad": "aviso",
                        "detalle": "El soporte esta vinculado a un movimiento de otro valor "
                        f"(diferencia {_pesos(s.transaccion.valor - s.monto)}).",
                        "soportes": [str(s.uuid)],
                        "movimiento": str(s.transaccion.uuid),
                    }
                )

        # Aplicaciones que superan el valor del movimiento.
        for tx in movimientos:
            if tx._aplicado > tx.valor:
                salida.append(
                    {
                        "tipo": "MOVIMIENTO_SOBREAPLICADO",
                        "severidad": "error",
                        "detalle": f"Se aplicaron {_pesos(tx._aplicado)} a un movimiento de {_pesos(tx.valor)}.",
                        "movimiento": str(tx.uuid),
                    }
                )

        # Riesgo de doble pago: el soporte ya genero un pago en Cartera (confirmado por el usuario) y su
        # movimiento bancario puede volver a aplicarse por la via de Bancos (otro pago por el mismo dinero).
        usados = {
            str(u)
            for u in PagoCliente.objects.filter(
                soporte_correo_uuid__isnull=False, estado="CONFIRMADO", monto__gt=0
            ).values_list("soporte_correo_uuid", flat=True)
        }
        por_id = {tx.id: tx for tx in movimientos}
        for s in soportes:
            if str(s.uuid) not in usados:
                continue
            destino = [por_id.get(s.transaccion_id)] if s.transaccion_id else []
            destino += [
                por_id[tx_id]
                for tx_id, lista in mejor_por_tx.items()
                if any(x[0].id == s.id for x in lista) and tx_id in por_id
            ]
            for tx in {t.id: t for t in destino if t}.values():
                if tx._aplicado > CERO:
                    salida.append(
                        {
                            "tipo": "POSIBLE_DOBLE_PAGO",
                            "severidad": "error",
                            "detalle": "El soporte ya se registro como pago en Cartera y el movimiento "
                            f"bancario tiene {_pesos(tx._aplicado)} aplicados: revise que el mismo "
                            "dinero no se haya contado dos veces.",
                            "soportes": [str(s.uuid)],
                            "movimiento": str(tx.uuid),
                        }
                    )
                else:
                    salida.append(
                        {
                            "tipo": "RIESGO_DOBLE_PAGO",
                            "severidad": "aviso",
                            "detalle": "El soporte ya se registro como pago en Cartera y su movimiento "
                            "bancario aun no esta aplicado: aplicarlo por Bancos duplicaria el pago.",
                            "soportes": [str(s.uuid)],
                            "movimiento": str(tx.uuid),
                        }
                    )
        return salida


# ---------------------------------------------------------------------- enfoque extracto primero
# Decision del usuario 2026-11-11: la fuente primaria es el extracto. Cada abono se intenta explicar con lo que
# dice el banco (cliente por NIT/nombre, factura por numero o saldo); el buzon se consulta solo si el extracto
# no basta o si el abono cubre varias facturas.
CLARO_POR_EXTRACTO = "CLARO_POR_EXTRACTO"
RESUELTO_CON_SOPORTE = "RESUELTO_CON_SOPORTE"
REVISION_MANUAL = "REVISION_MANUAL"
SOPORTE_YA_USADO_EN_CARTERA = "SOPORTE_YA_USADO_EN_CARTERA"
NO_ES_COBRO = "NO_ES_COBRO"
EXPLICADO_FUERA_DE_CARTERA = "EXPLICADO_FUERA_DE_CARTERA"
ESTADOS_EXTRACTO = (
    CLARO_POR_EXTRACTO,
    RESUELTO_CON_SOPORTE,
    REVISION_MANUAL,
    SOPORTE_YA_USADO_EN_CARTERA,
    EXPLICADO_FUERA_DE_CARTERA,
    NO_ES_COBRO,
)

MOTIVO_SIN_CLIENTE = "SIN_CLIENTE"
MOTIVO_FACTURA_NO_DETERMINADA = "FACTURA_NO_DETERMINADA"
MOTIVO_VARIAS_FACTURAS = "VARIAS_FACTURAS"
MOTIVO_VALOR_DISTINTO_AL_SALDO = "VALOR_DISTINTO_AL_SALDO"


# Dominios de correo que nunca identifican a un cliente (publicos, bancos, pasarelas y los de SINTEL).
DOMINIOS_NO_CLIENTE = (
    "gmail",
    "hotmail",
    "outlook",
    "yahoo",
    "live",
    "icloud",
    "sintel",
    "bancolombia",
    "davivienda",
    "bancodebogota",
    "bbva",
    "achcolombia",
    "nequi",
    "daviplata",
    "colpatria",
    "scotiabank",
    "itau",
    "avvillas",
    "bancodeoccidente",
    "bancopopular",
    "nu",
    "google",
    "colombiahosting",
)

DETALLE_CONSISTENTE = "CONSISTENTE"
DETALLE_CON_DIFERENCIAS = "CON_DIFERENCIAS"
DETALLE_SIN_DETALLE = "SIN_DETALLE"


def _detalle_del_soporte(soporte) -> list[dict]:
    """Detalle guardado al indexar; para soportes viejos, lo que se pueda leer del asunto y las citas."""
    from services.maildigester.soportes_pago import detalle_facturas

    if soporte.detalle_facturas:
        return list(soporte.detalle_facturas)
    return detalle_facturas(
        soporte.asunto,
        getattr(soporte, "cuerpo_correo", "") or "",
        "\n".join(filter(None, [soporte.facturas_referidas, soporte.texto_resumen])),
    )


class CorrelacionExtractoPrimeroService:
    @staticmethod
    def validar_detalle_correo(soporte, cliente, tx) -> dict:
        """
        Cruza las facturas que el correo dice pagar (y el valor de cada una, si lo da) con la Cartera del
        cliente y con el valor del movimiento. Diferencias exactas, sin tolerancia ni repartos a ojo.
        """
        from apps.clientes.models import Cartera

        from .emparejamiento_service import _clave_factura

        detalle = _detalle_del_soporte(soporte)
        if not detalle:
            return {
                "resultado": DETALLE_SIN_DETALLE,
                "facturas": [],
                "diferencias": [],
                "asignaciones": [],
            }
        carteras = list(
            Cartera.objects.filter(cliente=cliente).only(
                "uuid", "numero_factura", "factura_uuid", "saldo", "estado_pago"
            )
        )
        por_clave = {_clave_factura(c.numero_factura): c for c in carteras}
        # Facturas del cliente que no estan en Cartera (anteriores al corte de saldos del 2025-12-31).
        from apps.facturas.models import Factura

        sin_cartera = {
            _clave_factura(n)
            for n in Factura.objects.filter(cliente_uuid=cliente.uuid)
            .exclude(uuid__in=[c.factura_uuid for c in carteras if c.factura_uuid])
            .values_list("numero", flat=True)
        }
        registradas = {
            _clave_factura(n)
            for n in Factura.objects.filter(naturaleza=Factura.Naturaleza.VENTA).values_list(
                "numero", flat=True
            )
        } | set(por_clave)
        filas, diferencias, asignaciones = [], [], []
        suma, todas_con_valor = CERO, True
        unica_sin_valor = len(detalle) == 1 and not detalle[0].get("valor")
        for d in detalle:
            numero = d["numero"]
            cartera = por_clave.get(_clave_factura(numero))
            if cartera is None and numero.isdigit():
                # "factura 381": solo si un unico numero del cliente termina en esos digitos
                cola = [c for c in carteras if re.sub(r"\D", "", c.numero_factura) == numero]
                cartera = cola[0] if len(cola) == 1 else None
            valor = Decimal(d["valor"]) if d.get("valor") else None
            fila = {
                "numero_correo": numero,
                "valor_correo": d.get("valor"),
                "fuente": d.get("fuente"),
            }
            if valor is None and unica_sin_valor and soporte.monto:
                # El correo cita UNA sola factura: el pago completo es para ella (lo dice el correo).
                valor = soporte.monto
                fila["valor_correo"] = _cop(valor)
                fila["fuente"] = f"{d.get('fuente')} (valor del soporte: unica factura citada)"
            if cartera is None and _clave_factura(numero) in sin_cartera:
                fila["estado"] = "ANTERIOR_AL_CORTE"
                diferencias.append(
                    f"{numero} es de {cliente.razon_social} pero no esta en Cartera "
                    "(anterior al corte de saldos): no se aplica aqui"
                )
                suma += valor or CERO
            elif cartera is None and _clave_factura(numero) not in registradas:
                fila["estado"] = "NO_REGISTRADA_EN_ERP"
                diferencias.append(
                    f"{numero} no esta cargada en el ERP (probablemente anterior al corte): "
                    "no se puede aplicar en Cartera"
                )
                suma += valor or CERO
            elif cartera is None:
                fila["estado"] = "NO_ES_DEL_CLIENTE"
                diferencias.append(f"{numero} no es una factura de {cliente.razon_social}")
                suma += valor or CERO
            elif cartera.saldo <= CERO:
                fila.update(numero=cartera.numero_factura, saldo="0.00", estado="YA_PAGADA")
                diferencias.append(f"{cartera.numero_factura} ya no tiene saldo")
                suma += valor or CERO
            else:
                aplicar = valor if valor is not None else cartera.saldo
                fila.update(numero=cartera.numero_factura, saldo=_cop(cartera.saldo))
                if valor is not None and valor > cartera.saldo:
                    fila["estado"] = "VALOR_MAYOR_AL_SALDO"
                    diferencias.append(
                        f"el correo asigna {_pesos(valor)} a {cartera.numero_factura}, "
                        f"cuyo saldo es {_pesos(cartera.saldo)}"
                    )
                else:
                    fila["estado"] = (
                        "ABONO_PARCIAL" if valor is not None and valor < cartera.saldo else "OK"
                    )
                    asignaciones.append(
                        {
                            "factura_uuid": str(cartera.factura_uuid),
                            "monto": _cop(aplicar),
                            "numero": cartera.numero_factura,
                        }
                    )
                suma += aplicar
            todas_con_valor = todas_con_valor and valor is not None
            filas.append(fila)
        diferencia = tx.valor - suma
        if diferencia != CERO:
            base = (
                "los valores del correo"
                if todas_con_valor
                else "los saldos de las facturas citadas"
            )
            diferencias.append(
                f"{base} suman {_pesos(suma)} y el movimiento es de {_pesos(tx.valor)} "
                f"(diferencia {_pesos(diferencia)})"
            )
        return {
            "resultado": DETALLE_CON_DIFERENCIAS if diferencias else DETALLE_CONSISTENTE,
            "facturas": filas,
            "suma": _cop(suma),
            "diferencia_con_movimiento": _cop(diferencia),
            "diferencias": diferencias,
            "asignaciones": asignaciones if not diferencias else [],
        }

    @staticmethod
    def _lectura(tx, cliente, senales, soporte=None) -> dict:
        from .emparejamiento_service import EmparejamientoClientesService as Emp

        if cliente is None:
            return {
                "cliente": None,
                "asignaciones": [],
                "confianza": "SIN_CLIENTE",
                "razones": senales,
            }
        citadas = Emp._numeros_citados(
            soporte.facturas_referidas if soporte else "",
            soporte.texto_resumen if soporte else "",
            tx.descripcion,
        )
        asignaciones, confianza, razones = Emp._resolver_facturas(tx, cliente, citadas)
        return {
            "cliente": {
                "uuid": str(cliente.uuid),
                "nombre": cliente.nombre_comercial or cliente.razon_social,
                "documento": cliente.numero_documento,
            },
            "asignaciones": asignaciones,
            "confianza": confianza,
            "razones": senales + razones,
        }

    @staticmethod
    def motivo_para_buzon(lectura: dict) -> str | None:
        """None si el extracto basta; si no, por que hay que mirar el buzon."""
        if lectura["cliente"] is None:
            return MOTIVO_SIN_CLIENTE
        if not lectura["asignaciones"]:
            return MOTIVO_FACTURA_NO_DETERMINADA
        if len(lectura["asignaciones"]) > 1:
            return MOTIVO_VARIAS_FACTURAS
        if lectura["confianza"] != "EXACTA":
            return MOTIVO_VALOR_DISTINTO_AL_SALDO
        return None

    @staticmethod
    def pagadores_conocidos(clientes) -> dict[str, object]:
        """
        NIT pagador -> cliente, aprendido de los soportes ya vinculados a un movimiento cuyas aplicaciones van a
        facturas de UN solo cliente (p. ej. un tercero que paga las facturas de otro: Seguridad Superior paga
        por Focus). Si el mismo NIT pago por varios clientes no se aprende nada: no se adivina.
        """
        from apps.facturas.models import Factura

        por_uuid = {c.uuid: c for c in clientes}
        vinculados = (
            SoportePagoCorreo.objects.filter(transaccion__isnull=False)
            .exclude(documento_tercero="")
            .values_list("documento_tercero", "transaccion_id")
        )
        por_tx = defaultdict(set)
        for doc, tx_id in vinculados:
            d = _solo_digitos(doc).lstrip("0")
            if len(d) >= 7:
                por_tx[tx_id].add(d)
        if not por_tx:
            return {}
        refs = MovimientoBancarioAplicacion.objects.filter(
            transaccion_id__in=list(por_tx), tipo_referencia="FACTURA_VENTA"
        ).values_list("transaccion_id", "referencia_uuid")
        refs = list(refs)
        cliente_de_factura = dict(
            Factura.objects.filter(uuid__in=[r for _, r in refs]).values_list(
                "uuid", "cliente_uuid"
            )
        )
        destinos = defaultdict(set)
        for tx_id, ref in refs:
            cliente_uuid = cliente_de_factura.get(ref)
            if cliente_uuid:
                for d in por_tx[tx_id]:
                    destinos[d].add(cliente_uuid)
        return {
            d: por_uuid[next(iter(us))]
            for d, us in destinos.items()
            if len(us) == 1 and next(iter(us)) in por_uuid
        }

    @staticmethod
    def _mejor_soporte(tx, soportes, por_monto, reglas):
        """(soporte, evaluacion, ambiguo) del soporte FUERTE/PROBABLE que mejor explica el abono."""
        vistos = {s.id: s for s in por_monto.get(tx.valor.quantize(CERO), [])}
        tx_alnum = _alnum(f"{tx.descripcion or ''} {tx.dcto or ''}")
        for s in soportes:
            ref = _alnum(s.referencia)
            if len(ref) >= reglas.largo_min_referencia and ref in tx_alnum:
                vistos[s.id] = s
        evaluados = []
        for s in vistos.values():
            ev = CorrelacionPagosService.evaluar(s, tx, reglas)
            if ev["banda"] in (FUERTE, PROBABLE):
                evaluados.append((ev, s))
        if not evaluados:
            return None, None, False
        evaluados.sort(key=lambda p: (-ORDEN_BANDA[p[0]["banda"]], -len(p[0]["senales"])))
        mejor = evaluados[0][0]["banda"]
        empatados = sum(1 for p in evaluados if p[0]["banda"] == mejor)
        return evaluados[0][1], evaluados[0][0], empatados > 1

    @staticmethod
    def _soporte_por_detalle(tx, soportes_detalle, reglas):
        """
        Soportes que no traen un valor total legible pero si el valor de cada factura (p. ej. el reporte de
        egreso de Fortox): explican el abono si sus valores suman EXACTAMENTE el movimiento y la fecha del
        pago esta en la ventana. La suma se compara sin tolerancia.
        """
        hallados = []
        for s in soportes_detalle:
            if abs((tx.fecha - s.fecha_pago).days) > reglas.ventana_dias:
                continue
            total = sum((Decimal(d["valor"]) for d in s.detalle_facturas), CERO)
            if total == tx.valor:
                hallados.append(s)
        if not hallados:
            return None, None, False
        s = hallados[0]
        dias = (tx.fecha - s.fecha_pago).days
        ev = {
            "banda": PROBABLE,
            "senales": [
                {
                    "codigo": "DETALLE_SUMA",
                    "fuerza": "media",
                    "texto": "Los valores por factura del correo suman exactamente el movimiento",
                },
                {
                    "codigo": "FECHA",
                    "fuerza": "debil",
                    "texto": f"La fecha del pago esta a {abs(dias)} dia(s) del movimiento",
                },
            ],
            "contradicciones": [],
            "diferencias": {
                "valor_soporte": None,
                "valor_banco": _cop(tx.valor),
                "diferencia_valor": "0.00",
                "dias_entre_fechas": dias,
                "fecha_soporte": s.fecha_pago.isoformat(),
                "fecha_movimiento": tx.fecha.isoformat(),
                "recibido_en": s.recibido_en.isoformat() if s.recibido_en else None,
            },
        }
        return s, ev, len(hallados) > 1

    @staticmethod
    def _cliente_por_remitente(soporte, clientes):
        """
        El cliente cuyo nombre empieza por la marca del dominio del remitente (focuselectronic.com.co ->
        Focus electronic..., fortoxsecurity.com -> FORTOX SECURITY...). Se ignoran dominios publicos, de
        bancos y los propios. Solo si un unico cliente encaja.
        """
        from .emparejamiento_service import _tokens

        m = re.search(r"@([a-z0-9.\-]+)", (soporte.remitente or "").lower())
        if not m:
            return None
        etiqueta = m.group(1).split(".")[0]
        if len(etiqueta) < 5 or any(
            etiqueta == x or (len(x) >= 5 and etiqueta.startswith(x)) for x in DOMINIOS_NO_CLIENTE
        ):
            return None
        hallados = []
        for c in clientes:
            nombre = re.findall(r"[a-z0-9]+", (c.razon_social or "").lower())
            primera = next((t for t in nombre if t in _tokens(c.razon_social)), "")
            if len(primera) >= 4 and etiqueta.startswith(primera):
                hallados.append(c)
        return hallados[0] if len(hallados) == 1 else None

    @staticmethod
    def _cliente_por_facturas(soporte, clientes):
        """El cliente duenio de TODAS las facturas citadas en el correo (si es uno solo)."""
        from apps.clientes.models import Cartera
        from apps.facturas.models import Factura

        from .emparejamiento_service import _clave_factura

        claves = {_clave_factura(d["numero"]) for d in _detalle_del_soporte(soporte)}
        claves = {c for c in claves if not c.isdigit()}
        if not claves:
            return None
        ids = set()
        for numero, cliente_id in Cartera.objects.values_list("numero_factura", "cliente_id"):
            if _clave_factura(numero) in claves:
                ids.add(cliente_id)
        por_uuid = {c.uuid: c for c in clientes}
        for numero, cliente_uuid in Factura.objects.filter(
            naturaleza=Factura.Naturaleza.VENTA, cliente_uuid__isnull=False
        ).values_list("numero", "cliente_uuid"):
            if _clave_factura(numero) in claves and cliente_uuid in por_uuid:
                ids.add(por_uuid[cliente_uuid].id)
        if len(ids) != 1:
            return None
        unico = next(iter(ids))
        return next((c for c in clientes if c.id == unico), None)

    @classmethod
    def simular(cls, desde=None, hasta=None, cuenta_uuid=None, reglas=None) -> dict:
        """Recorre los abonos sin aplicar del extracto. Solo LEE: no vincula, no aplica, no toca Cartera."""
        from apps.clientes.models import PagoCliente

        from .emparejamiento_service import EmparejamientoClientesService as Emp
        from .emparejamiento_service import _clientes_activos

        reglas = reglas or ReglasCorrelacion()
        movimientos = [
            tx
            for tx in CorrelacionPagosService.movimientos_elegibles(desde, hasta, cuenta_uuid)
            if not tx.conciliado and tx._aplicado == CERO
        ]
        soportes = [
            s
            for s in CorrelacionPagosService.soportes_elegibles()
            if s.monto is not None or len(_alnum(s.referencia)) >= reglas.largo_min_referencia
        ]
        por_monto = defaultdict(list)
        for s in soportes:
            if s.monto is not None:
                por_monto[s.monto.quantize(CERO)].append(s)
        soportes_detalle = [
            s
            for s in CorrelacionPagosService.soportes_elegibles()
            if s.monto is None
            and s.fecha_pago
            and s.detalle_facturas
            and all(d.get("valor") for d in s.detalle_facturas)
        ]
        usados_en_cartera = {
            str(u)
            for u in PagoCliente.objects.filter(
                soporte_correo_uuid__isnull=False, estado="CONFIRMADO", monto__gt=0
            ).values_list("soporte_correo_uuid", flat=True)
        }
        clientes = _clientes_activos()
        pagadores = cls.pagadores_conocidos(clientes)

        filas = []
        no_cobro = []
        for tx in movimientos:
            if es_abono_no_cobro(tx, reglas):
                no_cobro.append(tx)
                continue
            cliente, senales = Emp._identificar_cliente(tx, clientes, None)
            extracto = cls._lectura(tx, cliente, senales)
            motivo = cls.motivo_para_buzon(extracto)
            fila = {
                "movimiento": CorrelacionPagosService._tx_publica(tx),
                "lectura_extracto": extracto,
                "motivo_buzon": motivo,
                "soporte": None,
                "lectura_con_soporte": None,
                "observacion": "",
            }
            filas.append(fila)
            if motivo is None:
                fila["estado"] = CLARO_POR_EXTRACTO
                continue
            soporte, ev, ambiguo = cls._mejor_soporte(tx, soportes, por_monto, reglas)
            if soporte is None:
                soporte, ev, ambiguo = cls._soporte_por_detalle(tx, soportes_detalle, reglas)
            if soporte is None:
                if (
                    reglas.proponer_combinacion_unica_sin_soporte
                    and motivo == MOTIVO_VARIAS_FACTURAS
                    and extracto["confianza"] == "EXACTA"
                ):
                    fila["estado"] = CLARO_POR_EXTRACTO
                    fila["observacion"] = (
                        "Sin soporte en el correo: una unica combinacion de saldos del cliente suma exactamente "
                        "el abono. Confirmar las facturas antes de aplicar"
                    )
                    continue
                fila["estado"] = REVISION_MANUAL
                fila["observacion"] = "El extracto no basta y ningun soporte del correo lo explica"
                continue
            fila["soporte"] = {
                **CorrelacionPagosService._ref_publica(soporte),
                "banda": ev["banda"],
                "senales": ev["senales"],
                "diferencias": ev["diferencias"],
                "ambiguo": ambiguo,
            }
            if str(soporte.uuid) in usados_en_cartera:
                fila["estado"] = SOPORTE_YA_USADO_EN_CARTERA
                fila["observacion"] = (
                    "Este soporte ya genero un pago en Cartera: aplicar el movimiento duplicaria el pago"
                )
                continue
            cliente2, senales2 = Emp._identificar_cliente(tx, clientes, soporte)
            conocido = pagadores.get(_solo_digitos(soporte.documento_tercero).lstrip("0"))
            if conocido is not None and (cliente2 is None or cliente2.id != conocido.id):
                if cliente2 is None:
                    cliente2 = conocido
                    senales2 = senales2 + [
                        f"el NIT {soporte.documento_tercero} ya pago antes facturas de "
                        f"{conocido.razon_social} (pagador conocido)"
                    ]
                else:
                    fila["observacion"] = (
                        f"El pagador {soporte.documento_tercero} suele pagar por "
                        f"{conocido.razon_social}, no por {cliente2.razon_social}"
                    )
            if cliente2 is None:
                por_remitente = cls._cliente_por_remitente(soporte, clientes)
                if por_remitente is not None:
                    cliente2 = por_remitente
                    senales2 = senales2 + [
                        f"el correo llega del dominio de {por_remitente.razon_social}"
                    ]
            if cliente2 is None:
                por_facturas = cls._cliente_por_facturas(soporte, clientes)
                if por_facturas is not None:
                    cliente2 = por_facturas
                    senales2 = senales2 + [
                        f"las facturas citadas en el correo son de {por_facturas.razon_social}"
                    ]
            con_soporte = cls._lectura(tx, cliente2, senales2, soporte)
            fila["lectura_con_soporte"] = con_soporte
            # Segundo filtro (decision del usuario 2026-11-11): lo que el correo dice que paga se cruza con la
            # Cartera del cliente y con el valor del movimiento; si lo contradice, no se resuelve.
            validacion = (
                cls.validar_detalle_correo(soporte, cliente2, tx) if cliente2 is not None else None
            )
            fila["validacion_correo"] = validacion
            if validacion and validacion["resultado"] == DETALLE_CONSISTENTE:
                con_soporte["asignaciones"] = validacion["asignaciones"]
                con_soporte["confianza"] = "EXACTA"
                con_soporte["razones"] = con_soporte["razones"] + [
                    "el correo detalla las facturas y cuadra con el movimiento y la Cartera"
                ]
            resuelto = (
                not ambiguo
                and con_soporte["cliente"] is not None
                and bool(con_soporte["asignaciones"])
                and con_soporte["confianza"] == "EXACTA"
            )
            if validacion and validacion["resultado"] == DETALLE_CON_DIFERENCIAS:
                resuelto = False
                fila["observacion"] = "El detalle del correo no cuadra: " + "; ".join(
                    validacion["diferencias"]
                )
            elif (
                resuelto
                and len(con_soporte["asignaciones"]) > 1
                and (validacion is None or validacion["resultado"] == DETALLE_SIN_DETALLE)
            ):
                resuelto = False
                fila["observacion"] = (
                    "Las facturas salen solo de sumar saldos: el correo no dice a cuales va el pago"
                )
            fila["estado"] = RESUELTO_CON_SOPORTE if resuelto else REVISION_MANUAL
            fuera = {"NO_REGISTRADA_EN_ERP", "ANTERIOR_AL_CORTE"}
            if (
                not resuelto
                and not ambiguo
                and validacion
                and con_soporte["cliente"] is not None
                and validacion["facturas"]
                and all(f["estado"] in fuera for f in validacion["facturas"])
                and Decimal(validacion["diferencia_con_movimiento"]) == CERO
            ):
                # El cobro esta explicado (cliente, facturas y valores cuadran al peso) pero paga facturas
                # anteriores al corte de saldos: no hay Cartera donde aplicarlo. Va a Contabilidad, no aqui.
                fila["estado"] = EXPLICADO_FUERA_DE_CARTERA
                numeros = ", ".join(f["numero_correo"] for f in validacion["facturas"])
                fila["observacion"] = (
                    f"Pago de {con_soporte['cliente']['nombre']} por facturas anteriores al corte "
                    f"({numeros}); el detalle del correo suma exactamente el movimiento. "
                    "No hay Cartera donde aplicarlo: debe cruzarse contra el saldo inicial del cliente."
                )
                continue
            if not resuelto:
                previa = fila["observacion"]
                fila["observacion"] = "Hay soporte pero no alcanza para decidir" + (
                    " (varios soportes posibles)" if ambiguo else ""
                )
                if previa:
                    fila["observacion"] += f". {previa}"

        por_estado = defaultdict(int)
        por_motivo = defaultdict(int)
        for f in filas:
            por_estado[f["estado"]] += 1
            if f["motivo_buzon"]:
                por_motivo[f["motivo_buzon"]] += 1
        return {
            "modo": "dry_run",
            "enfoque": "extracto",
            "reglas": _reglas_publicas(reglas),
            "filtros": {
                "desde": desde.isoformat() if desde else None,
                "hasta": hasta.isoformat() if hasta else None,
                "cuenta": str(cuenta_uuid) if cuenta_uuid else None,
            },
            "resumen": {
                "abonos_sin_aplicar": len(filas) + len(no_cobro),
                "abonos_de_cobro": len(filas),
                "por_estado": {
                    **{e: por_estado.get(e, 0) for e in ESTADOS_EXTRACTO},
                    NO_ES_COBRO: len(no_cobro),
                },
                "valor_no_cobro": _cop(sum((tx.valor for tx in no_cobro), CERO)),
                "motivos_para_consultar_el_buzon": dict(por_motivo),
            },
            "movimientos": filas[: reglas.max_filas_por_lista],
            "no_es_cobro": [
                CorrelacionPagosService._tx_publica(tx)
                for tx in no_cobro[: reglas.max_filas_por_lista]
            ],
        }
