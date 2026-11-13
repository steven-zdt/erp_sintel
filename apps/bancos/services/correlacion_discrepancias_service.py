"""
Fase 6 del Plan del Agente de Correlacion: conciliacion, discrepancias y reportes (SOLO LECTURA).

Tres bandejas sobre lo que ya calcula el motor (no se reimplementa la correlacion):

- Movimientos sin soporte: abonos de cobro del extracto sin aplicar y sin soporte del correo que los
  explique (`CorrelacionExtractoPrimeroService`). Los intereses y reversos propios (NO_ES_COBRO) no entran.
- Soportes sin movimiento: comprobantes del correo con valor que no tienen movimiento candidato en el
  extracto (`CorrelacionPagosService.simular`).
- Discrepancias: las inconsistencias del motor (soporte duplicado, vinculo con diferencia, movimiento
  sobreaplicado, riesgo de doble pago) y las que pide el plan y faltaban:
    CLIENTE_NO_IDENTIFICADO  abono de cobro que ni el extracto ni el correo atribuyen a un cliente;
    PAGO_EXCEDENTE           abono de un cliente identificado mayor que todo su saldo abierto en Cartera;
    POSIBLE_DEVOLUCION       salida de dinero por el mismo valor de un abono reciente de la misma cuenta,
                             o cuya descripcion dice devolucion;
    REFERENCIA_REPETIDA      dos movimientos de la misma cuenta con el mismo documento y valor
                             (posible importacion doble).

Cada fila de movimiento trae su estado de conciliacion bancaria por separado del vinculo con el soporte
(conciliado, aplicado y disponible). Nada de esto escribe: no crea pagos, aplicaciones ni vinculos.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Q, Sum

from apps.bancos.models import MovimientoBancarioAplicacion, SoportePagoCorreo, TransaccionBancaria
from apps.bancos.services.correlacion_pagos_service import (
    CorrelacionExtractoPrimeroService,
    CorrelacionPagosService,
    ReglasCorrelacion,
    es_abono_no_cobro,
)

CERO = Decimal("0.00")
VENTANA_DEVOLUCION = 30
PALABRAS_DEVOLUCION = ("DEVOL", "REINTEGRO")
BANDEJAS = ("movimientos_sin_soporte", "soportes_sin_movimiento", "discrepancias")
SEVERIDAD = {
    "MOVIMIENTO_SOBREAPLICADO": "error",
    "RIESGO_DOBLE_PAGO": "error",
    "PAGO_EXCEDENTE": "error",
}


def _dec(valor) -> Decimal:
    try:
        return Decimal(str(valor))
    except Exception:  # noqa: BLE001 -- un valor ilegible del motor cuenta como cero, no rompe el reporte
        return CERO


def _cliente_de_fila(fila: dict) -> dict | None:
    lectura = fila.get("lectura_con_soporte") or fila.get("lectura_extracto") or {}
    return lectura.get("cliente")


def _conciliacion(tx: TransaccionBancaria, aplicado: Decimal) -> dict:
    disponible = abs(tx.valor) - aplicado
    if tx.conciliado:
        estado = "CONCILIADO"
    elif aplicado > CERO:
        estado = "PARCIAL"
    else:
        estado = "PENDIENTE"
    return {
        "estado_conciliacion": estado,
        "aplicado": f"{aplicado:.2f}",
        "disponible": f"{disponible:.2f}",
    }


class CorrelacionDiscrepanciasService:
    @staticmethod
    def _movimientos(desde, hasta, cuenta_uuid):
        qs = TransaccionBancaria.objects.select_related("extracto__cuenta")
        if desde:
            qs = qs.filter(fecha__gte=desde)
        if hasta:
            qs = qs.filter(fecha__lte=hasta)
        if cuenta_uuid:
            qs = qs.filter(extracto__cuenta__uuid=cuenta_uuid)
        return list(qs.order_by("fecha", "id"))

    @staticmethod
    def _aplicado_por_tx(ids) -> dict[int, Decimal]:
        filas = (
            MovimientoBancarioAplicacion.objects.filter(transaccion_id__in=list(ids))
            .values("transaccion_id")
            .annotate(t=Sum("monto_aplicado"))
        )
        return {f["transaccion_id"]: f["t"] or CERO for f in filas}

    @staticmethod
    def _saldos_por_cliente(uuids) -> dict[str, Decimal]:
        from apps.clientes.models import Cartera

        filas = (
            Cartera.objects.filter(cliente__uuid__in=list(uuids), saldo__gt=0)
            .values("cliente__uuid")
            .annotate(t=Sum("saldo"))
        )
        return {str(f["cliente__uuid"]): f["t"] or CERO for f in filas}

    @staticmethod
    def _tx(tx, aplicado) -> dict:
        return {
            "uuid": str(tx.uuid),
            "fecha": tx.fecha.isoformat(),
            "cuenta": tx.extracto.cuenta.nombre,
            "extracto": f"{tx.extracto.anio}-{tx.extracto.mes:02d}",
            "descripcion": tx.descripcion,
            "documento": tx.dcto or "",
            "valor": f"{tx.valor:.2f}",
            **_conciliacion(tx, aplicado),
        }

    @classmethod
    def bandejas(
        cls,
        desde: date | None = None,
        hasta: date | None = None,
        cuenta_uuid=None,
        cliente_uuid=None,
        estado: str | None = None,
    ) -> dict:
        reglas = ReglasCorrelacion(max_filas_por_lista=100_000)
        extracto = CorrelacionExtractoPrimeroService.simular(desde, hasta, cuenta_uuid, reglas)
        soportes = CorrelacionPagosService.simular(desde, hasta, cuenta_uuid, reglas)
        txs = cls._movimientos(desde, hasta, cuenta_uuid)
        por_uuid = {str(t.uuid): t for t in txs}
        aplicado = cls._aplicado_por_tx(t.id for t in txs)
        cliente_filtro = str(cliente_uuid) if cliente_uuid else None

        # -- 1. movimientos sin soporte
        sin_soporte, sin_cliente, cobros_con_cliente = [], [], []
        for fila in extracto["movimientos"]:
            tx = por_uuid.get(fila["movimiento"]["uuid"])
            if tx is None:
                continue
            cliente = _cliente_de_fila(fila)
            if cliente_filtro and (not cliente or cliente.get("uuid") != cliente_filtro):
                continue
            base = {
                **cls._tx(tx, aplicado.get(tx.id, CERO)),
                "lectura": fila["estado"],
                "cliente": cliente,
                "observacion": fila.get("observacion") or "",
            }
            if fila["estado"] == "EXPLICADO_FUERA_DE_CARTERA":
                pass  # explicado al peso por facturas anteriores al corte: ni excedente ni sin cliente
            elif cliente is None:
                sin_cliente.append(base)
            else:
                cobros_con_cliente.append((base, cliente))
            if fila.get("soporte") is None and (not estado or fila["estado"] == estado.upper()):
                sin_soporte.append(base)

        # Soportes que el motor "extracto primero" ya uso para explicar un abono (aunque el cruce por
        # soporte no les encuentre candidato, p. ej. sin fecha de pago): si tienen movimiento.
        usados_por_el_extracto = {
            f["soporte"]["uuid"] for f in extracto["movimientos"] if f.get("soporte")
        }

        # -- 2. soportes sin movimiento: solo comprobantes de un pago recibido. Un aviso sin sentido que no es
        # comprobante (mora de la ARL, "proximo pago" de la tarjeta) no es plata de un cliente.
        cobros = set(
            str(u)
            for u in SoportePagoCorreo.objects.filter(
                uuid__in=[s["uuid"] for s in soportes["soportes_sin_movimiento"]]
            )
            .filter(
                Q(sentido="ENTRADA")
                | (
                    (Q(sentido="") | Q(sentido__isnull=True))
                    & Q(clase=SoportePagoCorreo.Clase.COMPROBANTE_PAGO)
                )
            )
            .values_list("uuid", flat=True)
        )
        sin_movimiento = [
            s
            for s in soportes["soportes_sin_movimiento"]
            if s.get("valor")
            and s.get("estado") != "IGNORADO"
            and s["uuid"] in cobros
            and s["uuid"] not in usados_por_el_extracto
        ]

        # -- 3. discrepancias
        discrepancias = []
        for inc in soportes["inconsistencias"]:
            tx = por_uuid.get(inc.get("movimiento") or "")
            discrepancias.append(
                {
                    "tipo": inc["tipo"],
                    "severidad": SEVERIDAD.get(inc["tipo"], inc.get("severidad", "aviso")),
                    "detalle": inc["detalle"],
                    "movimiento": cls._tx(tx, aplicado.get(tx.id, CERO)) if tx else None,
                    "soportes": inc.get("soportes", []),
                }
            )
        for base in sin_cliente:
            discrepancias.append(
                {
                    "tipo": "CLIENTE_NO_IDENTIFICADO",
                    "severidad": "aviso",
                    "detalle": "Ni el extracto ni el correo dicen que cliente hizo este abono.",
                    "movimiento": base,
                    "soportes": [],
                }
            )
        saldos = cls._saldos_por_cliente({c["uuid"] for _b, c in cobros_con_cliente})
        for base, cliente in cobros_con_cliente:
            saldo = saldos.get(cliente["uuid"], CERO)
            disponible = _dec(base["disponible"])
            if disponible > saldo:
                discrepancias.append(
                    {
                        "tipo": "PAGO_EXCEDENTE",
                        "severidad": "error",
                        "detalle": (
                            f"El abono por aplicar ({disponible:.2f}) supera todo el saldo abierto de "
                            f"{cliente['nombre']} en Cartera ({saldo:.2f}): sobra "
                            f"{disponible - saldo:.2f} (saldo a favor, otra empresa o facturas sin cargar)."
                        ),
                        "movimiento": base,
                        "soportes": [],
                    }
                )
        discrepancias += cls._devoluciones(txs, aplicado)
        discrepancias += cls._referencias_repetidas(txs, aplicado)
        if cliente_filtro:
            discrepancias = [
                d
                for d in discrepancias
                if d["movimiento"]
                and (d["movimiento"].get("cliente") or {}).get("uuid") == cliente_filtro
            ]

        por_tipo = defaultdict(int)
        for d in discrepancias:
            por_tipo[d["tipo"]] += 1
        return {
            "filtros": {
                "desde": desde.isoformat() if desde else None,
                "hasta": hasta.isoformat() if hasta else None,
                "cuenta": str(cuenta_uuid) if cuenta_uuid else None,
                "cliente": cliente_filtro,
                "estado": estado.upper() if estado else None,
            },
            "reglas_version": reglas.version,
            "resumen": {
                "movimientos_sin_soporte": len(sin_soporte),
                "valor_movimientos_sin_soporte": f"{sum((_dec(m['disponible']) for m in sin_soporte), CERO):.2f}",
                "soportes_sin_movimiento": len(sin_movimiento),
                "discrepancias": len(discrepancias),
                "discrepancias_por_tipo": dict(por_tipo),
                "abonos_no_cobro": extracto["resumen"]["por_estado"].get("NO_ES_COBRO", 0),
            },
            "movimientos_sin_soporte": sin_soporte,
            "soportes_sin_movimiento": sin_movimiento,
            "discrepancias": discrepancias,
        }

    @classmethod
    def _devoluciones(cls, txs, aplicado) -> list[dict]:
        entradas = defaultdict(list)  # (cuenta, valor) -> [tx]
        reglas = ReglasCorrelacion()
        for tx in txs:
            # Un reverso del banco ("REV TRANSFERENCIA VIRTUAL") no es un pago de un cliente: es la misma
            # transferencia de SINTEL que el banco devolvio. Su salida no es una devolucion a un cliente.
            if tx.valor > 0 and not es_abono_no_cobro(tx, reglas):
                entradas[(tx.extracto.cuenta_id, tx.valor)].append(tx)
        salida, usadas = [], set()
        for tx in txs:
            if tx.valor >= 0:
                continue
            texto = (tx.descripcion or "").upper()
            # Uno a uno: un abono explica a lo sumo una salida (la mas cercana posterior).
            previas = [
                e
                for e in entradas.get((tx.extracto.cuenta_id, -tx.valor), [])
                if e.id not in usadas
                and timedelta(0) <= tx.fecha - e.fecha <= timedelta(days=VENTANA_DEVOLUCION)
            ]
            if previas:
                usadas.add(previas[-1].id)
            if previas or any(p in texto for p in PALABRAS_DEVOLUCION):
                detalle = (
                    f"Salida por el mismo valor del abono del {previas[-1].fecha:%d/%m/%Y}: "
                    "puede ser una devolucion del pago."
                    if previas
                    else "La descripcion del banco indica una devolucion."
                )
                salida.append(
                    {
                        "tipo": "POSIBLE_DEVOLUCION",
                        "severidad": "aviso",
                        "detalle": detalle,
                        "movimiento": cls._tx(tx, aplicado.get(tx.id, CERO)),
                        "soportes": [],
                    }
                )
        return salida

    @classmethod
    def _referencias_repetidas(cls, txs, aplicado) -> list[dict]:
        grupos = defaultdict(list)
        for tx in txs:
            ref = (tx.dcto or "").strip()
            if len(ref) >= 4 and ref.strip("0"):
                grupos[(tx.extracto.cuenta_id, ref, tx.valor)].append(tx)
        salida = []
        for (_c, ref, valor), miembros in grupos.items():
            if len(miembros) < 2:
                continue
            fechas = ", ".join(f"{m.fecha:%d/%m/%Y}" for m in miembros)
            for m in miembros:
                salida.append(
                    {
                        "tipo": "REFERENCIA_REPETIDA",
                        "severidad": "aviso",
                        "detalle": (
                            f"El documento {ref} por {valor:.2f} aparece {len(miembros)} veces "
                            f"({fechas}): revise si el extracto se importo dos veces."
                        ),
                        "movimiento": cls._tx(m, aplicado.get(m.id, CERO)),
                        "soportes": [],
                    }
                )
        return salida
