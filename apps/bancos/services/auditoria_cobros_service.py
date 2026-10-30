"""
Auditoria de cobros por cliente: que se le facturo, que pago, a que facturas corresponde cada pago y
cuanto descontó en cada una.

Solo LEE. Cruza tres fuentes:
- las facturas de venta del cliente (con sus notas credito y las retenciones registradas),
- los abonos del extracto bancario que son de ese cliente (ya asignados, o identificados por el mismo
  motor del emparejamiento: NIT, nombre en la descripcion, soporte del correo),
- los soportes de pago del correo que respaldan cada abono.

Cada abono queda asociado a sus facturas: la asociacion CONFIRMADA es la ya registrada en Bancos
(`MovimientoBancarioAplicacion`); si no la hay, se PROPONE (facturas citadas, monto exacto,
combinacion de facturas, o una factura con un pago menor). La diferencia entre lo facturado y lo pagado
se intenta explicar con retenciones estandar (retefuente, reteICA, reteIVA); lo que no cuadra con
ninguna queda como descuento sin explicar. Proponer no registra nada: confirmar lo hace el usuario.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from itertools import combinations

from django.db.models import Q, Sum
from django.utils import timezone

from apps.bancos.models import MovimientoBancarioAplicacion, TransaccionBancaria
from apps.bancos.services.emparejamiento_service import (
    EmparejamientoClientesService,
    _clientes_activos,
    _nombre_plano,
    _palabras_cubiertas,
    _resto_de_descripcion,
    _tokens,
)
from services.maildigester.soportes_pago import enmascarar_cuenta

CERO = Decimal("0")
CENTAVOS = Decimal("0.01")
TOLERANCIA_POR_FACTURA = Decimal("2.00")  # redondeo de cada retencion
DESCUENTO_MAXIMO = Decimal("0.20")  # un pago hasta 20 % menor a la factura todavia se le asocia
MAX_FACTURAS_COMBINADAS = 4

# Tarifas habituales en Colombia para explicar la diferencia (retefuente %, reteICA por mil).
RETEFUENTE_PCT = (
    Decimal("0"),
    Decimal("1"),
    Decimal("2"),
    Decimal("2.5"),
    Decimal("3.5"),
    Decimal("4"),
    Decimal("6"),
    Decimal("10"),
    Decimal("11"),
)
RETEICA_POR_MIL = (
    Decimal("0"),
    Decimal("4.14"),
    Decimal("6.9"),
    Decimal("7"),
    Decimal("9.66"),
    Decimal("11.04"),
    Decimal("13.8"),
)
RETEIVA_PCT = (Decimal("0"), Decimal("15"))

CONFIRMADA = "CONFIRMADA"
PROPUESTA = "PROPUESTA"
SIN_ASOCIAR = "SIN_ASOCIAR"


def _q(valor) -> Decimal:
    return Decimal(valor or 0).quantize(CENTAVOS, rounding=ROUND_HALF_UP)


def _solo_digitos(texto) -> str:
    return re.sub(r"\D", "", str(texto or ""))


def explicar_diferencia(subtotal: Decimal, iva: Decimal, diferencia: Decimal) -> dict | None:
    """
    Combinacion de retenciones estandar que da exactamente `diferencia` (+-2 pesos) sobre la base
    `subtotal` y el `iva` de la factura, o None si ninguna cuadra. Entre varias, la mas simple.
    """
    if diferencia <= CERO:
        return None
    mejores = []
    for rf in RETEFUENTE_PCT:
        for ica in RETEICA_POR_MIL:
            for riva in RETEIVA_PCT:
                retefuente = _q(subtotal * rf / 100)
                reteica = _q(subtotal * ica / 1000)
                reteiva = _q(iva * riva / 100)
                total = retefuente + reteica + reteiva
                if total and abs(total - diferencia) <= TOLERANCIA_POR_FACTURA:
                    componentes = sum(1 for x in (rf, ica, riva) if x)
                    mejores.append((componentes, rf, ica, riva, retefuente, reteica, reteiva))
    if not mejores:
        return None
    mejores.sort(key=lambda t: t[0])
    _, rf, ica, riva, retefuente, reteica, reteiva = mejores[0]
    partes = []
    if rf:
        partes.append(f"retefuente {rf.normalize()} %")
    if ica:
        partes.append(f"reteICA {ica.normalize()} por mil")
    if riva:
        partes.append(f"reteIVA {riva.normalize()} % del IVA")
    return {
        "descripcion": " + ".join(partes),
        "retefuente": retefuente,
        "reteica": reteica,
        "reteiva": reteiva,
        "tarifas": (rf, ica, riva),
    }


@dataclass
class _Factura:
    uuid: str
    numero: str
    tipo: str
    estado: str
    fecha: date
    vence: date | None
    subtotal: Decimal
    iva: Decimal
    total: Decimal
    nota_credito: Decimal = CERO
    nota_credito_numero: str = ""
    retenciones_registradas: Decimal = CERO
    aplicado_confirmado: Decimal = CERO
    aplicado_propuesto: Decimal = CERO
    pagos: list = field(default_factory=list)

    @property
    def cobrable(self) -> bool:
        return self.tipo != "NC" and self.estado not in ("ANULADA", "RECHAZADA")

    @property
    def esperado(self) -> Decimal:
        """Lo que el cliente deberia pagar: total menos nota credito y retenciones registradas."""
        if not self.cobrable:
            return CERO
        return max(self.total - self.nota_credito - self.retenciones_registradas, CERO)

    @property
    def abierto(self) -> Decimal:
        return max(self.esperado - self.aplicado_confirmado - self.aplicado_propuesto, CERO)


class AuditoriaCobrosService:
    # ------------------------------------------------------------------ fuentes
    @staticmethod
    def _facturas(cliente, hasta=None) -> list[_Factura]:
        from apps.clientes.services.vencimiento import vencimiento_efectivo
        from apps.contabilidad.models import Retencion
        from apps.facturas.models import Factura, NotaCredito

        nit = _solo_digitos(cliente.numero_documento)
        qs = Factura.objects.filter(naturaleza=Factura.Naturaleza.VENTA).filter(
            Q(cliente_uuid=cliente.uuid) | Q(receptor_nit__startswith=nit)
        )
        if hasta:
            qs = qs.filter(fecha_emision__date__lte=hasta)
        facturas = list(qs.order_by("fecha_emision", "numero"))
        ids = [f.id for f in facturas]
        notas = {
            n.factura_id: n
            for n in NotaCredito.objects.filter(factura_id__in=ids).only(
                "factura_id", "numero", "total"
            )
        }
        retenciones = dict(
            Retencion.objects.filter(
                documento_origen_app="facturas",
                documento_origen_modelo="Factura",
                documento_origen_id__in=ids,
                reversada=False,
            )
            .values_list("documento_origen_id")
            .annotate(total=Sum("monto"))
        )
        aplicado = dict(
            MovimientoBancarioAplicacion.objects.filter(
                tipo_referencia="FACTURA_VENTA",
                referencia_uuid__in=[f.uuid for f in facturas],
            )
            .values_list("referencia_uuid")
            .annotate(total=Sum("monto_aplicado"))
        )
        salida = []
        for f in facturas:
            nc = notas.get(f.id)
            vence, _ = vencimiento_efectivo(
                f.fecha_emision, f.payment_due_date, cliente.dias_credito
            )
            salida.append(
                _Factura(
                    uuid=str(f.uuid),
                    numero=f.numero,
                    tipo=f.tipo,
                    estado=f.estado,
                    fecha=timezone.localtime(f.fecha_emision).date(),
                    vence=vence,
                    subtotal=_q(f.subtotal),
                    iva=_q(f.impuestos),
                    total=_q(f.total),
                    nota_credito=_q(nc.total) if nc else CERO,
                    nota_credito_numero=nc.numero if nc else "",
                    retenciones_registradas=_q(retenciones.get(f.id)),
                    aplicado_confirmado=_q(aplicado.get(f.uuid)),
                )
            )
        return salida

    @staticmethod
    def _movimientos(
        cliente, facturas_uuids, desde=None, hasta=None
    ) -> list[tuple[TransaccionBancaria, str]]:
        """(movimiento, CONFIRMADA|PROPUESTA): abonos ya aplicados al cliente o a alguna de sus facturas
        (aunque la aplicacion no registre al tercero) y los que el motor del emparejamiento identifica
        como suyos (sin aplicar todavia)."""
        base = TransaccionBancaria.objects.filter(valor__gt=0).select_related(
            "extracto", "extracto__cuenta"
        )
        if desde:
            base = base.filter(fecha__gte=desde)
        if hasta:
            base = base.filter(fecha__lte=hasta)
        asignados = list(
            base.filter(
                Q(aplicaciones__tercero_uuid=cliente.uuid)
                | Q(aplicaciones__referencia_uuid__in=facturas_uuids)
                | Q(cliente_uuid=cliente.uuid)
            ).distinct()
        )
        vistos = {t.id for t in asignados}
        salida = [(t, CONFIRMADA) for t in asignados]
        clientes = _clientes_activos()
        pendientes = base.filter(aplicaciones__isnull=True, conciliado=False).exclude(id__in=vistos)
        nit = _solo_digitos(cliente.numero_documento).lstrip("0")
        propios = _tokens(cliente.razon_social) | _tokens(cliente.nombre_comercial or "")
        nombre = _nombre_plano(cliente.razon_social)
        for tx in pendientes:
            # Prefiltro barato: el motor completo solo corre si el movimiento menciona al cliente.
            resto = _resto_de_descripcion(tx.descripcion)
            menciona = (
                (len(nit) >= 7 and nit in _solo_digitos(tx.descripcion))
                or (len(resto) >= 5 and nombre.startswith(resto))
                or _palabras_cubiertas(propios, _tokens(tx.descripcion)) > 0
            )
            soporte = EmparejamientoClientesService._soporte_para(tx)
            if not menciona and not (
                soporte and nit and _solo_digitos(soporte.documento_tercero).lstrip("0") == nit
            ):
                continue
            identificado, _ = EmparejamientoClientesService._identificar_cliente(
                tx, clientes, soporte
            )
            if identificado is not None and identificado.pk == cliente.pk:
                salida.append((tx, PROPUESTA))
        salida.sort(key=lambda par: (par[0].fecha, par[0].id))
        return salida

    # ------------------------------------------------------------------ asociacion
    @staticmethod
    def _citadas(soporte, tx) -> set[str]:
        from datetime import timedelta

        from apps.bancos.models import SoportePagoCorreo
        from apps.facturas.services.duplicados import clave_numero

        textos = [tx.descripcion]
        if soporte:
            textos += [soporte.facturas_referidas, soporte.asunto, soporte.texto_resumen]
        # Otros correos por el mismo valor recibidos cerca del pago (p. ej. la respuesta que cita
        # las facturas pagadas sin traer la fecha del pago).
        cercanos = SoportePagoCorreo.objects.filter(
            monto__gte=tx.valor - CENTAVOS,
            monto__lte=tx.valor + CENTAVOS,
            recibido_en__date__gte=tx.fecha - timedelta(days=5),
            recibido_en__date__lte=tx.fecha + timedelta(days=10),
        ).exclude(estado=SoportePagoCorreo.Estado.IGNORADO)
        for otro in cercanos:
            textos += [otro.facturas_referidas, otro.asunto]
        claves = set()
        for texto in textos:
            for pref, num in re.findall(
                r"\b(FST|FV|FE|FC|SETT)\s?-?\s?(\d{1,7})\b", texto or "", re.I
            ):
                claves.add(clave_numero(f"{pref}{int(num)}"))
        return claves

    @classmethod
    def _proponer(cls, monto: Decimal, fecha: date, abiertas: list[_Factura], citadas: set[str]):
        """(asignaciones [(factura, valor)], razon) para un abono sin asignar, o ([], razon)."""
        from apps.facturas.services.duplicados import clave_numero

        candidatas = [f for f in abiertas if f.abierto > CERO and f.fecha <= fecha]
        if not candidatas:
            return [], "no hay facturas emitidas antes del pago con saldo abierto"

        def _cerca(a, b, n=1):
            return abs(a - b) <= TOLERANCIA_POR_FACTURA * n

        # 1. facturas citadas en el soporte o la descripcion
        citadas_f = [f for f in candidatas if clave_numero(f.numero) in citadas]
        if citadas_f:
            total = sum((f.abierto for f in citadas_f), CERO)
            if total >= monto and (total - monto) <= total * DESCUENTO_MAXIMO:
                return cls._repartir(citadas_f, monto), "facturas citadas en el soporte del pago"
        # 2. una factura con exactamente ese saldo
        exactas = [f for f in candidatas if _cerca(f.abierto, monto)]
        if len(exactas) >= 1:
            return [(exactas[0], monto)], "una factura tiene exactamente ese valor"
        # 3. varias facturas que suman exactamente el abono (de la mas antigua a la mas reciente)
        pool = candidatas[:12]
        for n in range(2, min(MAX_FACTURAS_COMBINADAS, len(pool)) + 1):
            for comb in combinations(pool, n):
                if _cerca(sum((f.abierto for f in comb), CERO), monto, n):
                    return [
                        (f, f.abierto) for f in comb
                    ], f"{n} facturas suman exactamente el abono"
        # 4. facturas que, descontando una retencion estandar, dan el abono
        for n in range(1, min(MAX_FACTURAS_COMBINADAS, len(pool)) + 1):
            for comb in combinations(pool, n):
                total = sum((f.abierto for f in comb), CERO)
                if not (monto < total and total - monto <= total * DESCUENTO_MAXIMO):
                    continue
                subtotal = sum((f.subtotal for f in comb), CERO)
                iva = sum((f.iva for f in comb), CERO)
                explicacion = explicar_diferencia(subtotal, iva, total - monto)
                if explicacion:
                    return (
                        cls._repartir(list(comb), monto),
                        f"{n} factura(s) menos {explicacion['descripcion']}",
                    )
        # 5. la factura mas antigua con un saldo algo mayor (pago con descuento sin explicar)
        mayores = [
            f
            for f in candidatas
            if f.abierto > monto and f.abierto - monto <= f.abierto * DESCUENTO_MAXIMO
        ]
        if mayores:
            f = mayores[0]
            return [(f, monto)], "pago menor al saldo de la factura mas antigua compatible"
        return [], "ninguna factura o combinacion corresponde al valor del pago"

    @staticmethod
    def _repartir(facturas: list[_Factura], monto: Decimal):
        """Reparte el abono entre las facturas en proporcion a su saldo (la ultima toma el residuo)."""
        total = sum((f.abierto for f in facturas), CERO)
        asignaciones, restante = [], monto
        for i, f in enumerate(facturas):
            valor = restante if i == len(facturas) - 1 else _q(monto * f.abierto / total)
            asignaciones.append((f, valor))
            restante -= valor
        return asignaciones

    # ------------------------------------------------------------------ informe
    @classmethod
    def auditar(cls, cliente, desde=None, hasta=None) -> dict:
        from apps.facturas.services.duplicados import clave_numero

        facturas = cls._facturas(cliente, hasta=hasta)
        por_uuid = {f.uuid: f for f in facturas}
        pagos = []
        for tx, estado in cls._movimientos(
            cliente, [f.uuid for f in facturas], desde=desde, hasta=hasta
        ):
            soporte = EmparejamientoClientesService._soporte_para(tx)
            monto = _q(tx.valor)
            asignaciones, razon = [], ""
            if estado == CONFIRMADA:
                for ap in tx.aplicaciones.filter(tipo_referencia="FACTURA_VENTA"):
                    f = por_uuid.get(str(ap.referencia_uuid))
                    if f:
                        asignaciones.append((f, _q(ap.monto_aplicado)))
                razon = "asociacion registrada en Bancos"
            else:
                cobrables = [f for f in facturas if f.cobrable]
                citadas = cls._citadas(soporte, tx)
                asignaciones, razon = cls._proponer(monto, tx.fecha, cobrables, citadas)
                fuera = sorted(citadas - {clave_numero(f.numero) for f in facturas})
                if not asignaciones and fuera:
                    razon = "cita facturas que no estan cargadas en el ERP: " + ", ".join(fuera)
                for f, valor in asignaciones:
                    f.aplicado_propuesto += valor
                if not asignaciones:
                    estado = SIN_ASOCIAR
            for f, valor in asignaciones:
                f.pagos.append({"fecha": tx.fecha, "valor": valor, "estado": estado})
            asociado = sum((v for _, v in asignaciones), CERO)
            pagos.append(
                {
                    "transaccion_uuid": str(tx.uuid),
                    "fecha": tx.fecha,
                    "valor": monto,
                    "descripcion": tx.descripcion,
                    "banco": tx.extracto.cuenta.banco,
                    "cuenta": enmascarar_cuenta(_solo_digitos(tx.extracto.cuenta.numero)),
                    "estado": estado,
                    "razon": razon,
                    "sin_asociar": monto - asociado,
                    "facturas": [
                        {"uuid": f.uuid, "numero": f.numero, "valor": v} for f, v in asignaciones
                    ],
                    "soporte": cls._soporte_dict(soporte),
                }
            )
        return {
            "cliente": {
                "uuid": str(cliente.uuid),
                "nombre": cliente.razon_social,
                "documento": cliente.numero_documento,
                "dias_credito": cliente.dias_credito,
            },
            "desde": desde,
            "hasta": hasta,
            "generado": timezone.localtime(),
            "facturas": [cls._factura_dict(f) for f in facturas],
            "pagos": pagos,
            "resumen": cls._resumen(facturas, pagos),
        }

    @staticmethod
    def _soporte_dict(soporte) -> dict | None:
        if soporte is None:
            return None
        return {
            "uuid": str(soporte.uuid),
            "recibido": soporte.recibido_en,
            "remitente": soporte.remitente,
            "asunto": soporte.asunto,
            "archivo": soporte.nombre_adjunto,
            "pagador": soporte.pagador,
            "documento_pagador": soporte.documento_tercero,
            "referencia": soporte.referencia,
            "cuenta_origen": enmascarar_cuenta(soporte.cuenta_origen),
            "facturas_citadas": soporte.facturas_referidas,
        }

    @staticmethod
    def _factura_dict(f: _Factura) -> dict:
        pagado = f.aplicado_confirmado + f.aplicado_propuesto
        diferencia = f.esperado - pagado if f.cobrable else CERO
        explicacion = None
        if f.cobrable and pagado > CERO and diferencia > TOLERANCIA_POR_FACTURA:
            explicacion = explicar_diferencia(f.subtotal, f.iva, diferencia)
        if not f.cobrable:
            situacion = (
                "Anulada"
                if f.estado == "ANULADA"
                else ("Nota credito" if f.tipo == "NC" else f.estado.title())
            )
        elif pagado <= CERO:
            situacion = "Sin pago"
        elif diferencia <= TOLERANCIA_POR_FACTURA:
            situacion = "Pagada completa"
        elif explicacion:
            situacion = "Pagada con retencion sin certificar"
        elif diferencia <= f.esperado * DESCUENTO_MAXIMO:
            situacion = "Pagada con descuento sin explicar"
        else:
            situacion = "Pago parcial"
        hoy = timezone.localdate()
        return {
            "uuid": f.uuid,
            "numero": f.numero,
            "tipo": f.tipo,
            "estado": f.estado,
            "fecha": f.fecha,
            "vence": f.vence,
            # Solo cuenta como vencido lo que se debe cobrar (no la retencion pendiente de certificado).
            "dias_vencida": (hoy - f.vence).days
            if f.vence
            and f.vence < hoy
            and situacion in ("Sin pago", "Pago parcial", "Pagada con descuento sin explicar")
            else 0,
            "subtotal": f.subtotal,
            "iva": f.iva,
            "total": f.total,
            "nota_credito": f.nota_credito,
            "nota_credito_numero": f.nota_credito_numero,
            "retenciones_registradas": f.retenciones_registradas,
            "esperado": f.esperado,
            "pagado_confirmado": f.aplicado_confirmado,
            "pagado_propuesto": f.aplicado_propuesto,
            "diferencia": diferencia,
            "explicacion": explicacion["descripcion"] if explicacion else "",
            "retencion_probable": (
                explicacion["retefuente"] + explicacion["reteica"] + explicacion["reteiva"]
                if explicacion
                else CERO
            ),
            "situacion": situacion,
            "pagos": f.pagos,
        }

    @staticmethod
    def _resumen(facturas: list[_Factura], pagos: list[dict]) -> dict:
        filas = [AuditoriaCobrosService._factura_dict(f) for f in facturas]
        cobrables = [r for r in filas if r["situacion"] not in ("Anulada", "Nota credito")]
        pagadas = [r for r in cobrables if r["pagado_confirmado"] + r["pagado_propuesto"] > CERO]
        con_retencion = [r for r in pagadas if r["explicacion"]]
        sin_explicar = [r for r in pagadas if r["situacion"] == "Pagada con descuento sin explicar"]
        parciales = [r for r in pagadas if r["situacion"] == "Pago parcial"]
        tarifas = Counter(r["explicacion"] for r in con_retencion)

        def _suma(lista, clave):
            return sum((r[clave] for r in lista), CERO)

        return {
            "facturas_emitidas": len(cobrables),
            "facturado": _suma(cobrables, "total"),
            # Las notas credito que reducen facturas cobrables (la de una anulada ya esta fuera).
            "notas_credito": _suma(cobrables, "nota_credito"),
            "notas_credito_de_anuladas": _suma(
                [r for r in filas if r["situacion"] == "Anulada"], "nota_credito"
            ),
            "anuladas": sum(1 for r in filas if r["situacion"] == "Anulada"),
            "retenciones_registradas": _suma(cobrables, "retenciones_registradas"),
            "esperado": _suma(cobrables, "esperado"),
            "pagos": len(pagos),
            "cobrado": sum((p["valor"] for p in pagos), CERO),
            "cobrado_confirmado": sum(
                (p["valor"] for p in pagos if p["estado"] == CONFIRMADA), CERO
            ),
            "pagos_sin_asociar": sum(1 for p in pagos if p["estado"] == SIN_ASOCIAR),
            "valor_sin_asociar": sum((p["sin_asociar"] for p in pagos), CERO),
            "descontado_retenciones_probables": _suma(con_retencion, "diferencia"),
            "facturas_con_retencion_probable": len(con_retencion),
            "retencion_habitual": tarifas.most_common(1)[0][0] if tarifas else "",
            "descontado_sin_explicar": _suma(sin_explicar, "diferencia"),
            "facturas_con_descuento_sin_explicar": len(sin_explicar),
            "facturas_pago_parcial": len(parciales),
            "saldo_pago_parcial": _suma(parciales, "diferencia"),
            "facturas_sin_pago": sum(1 for r in cobrables if r["situacion"] == "Sin pago"),
            "saldo_sin_pago": _suma(
                [r for r in cobrables if r["situacion"] == "Sin pago"], "esperado"
            ),
            "saldo_pendiente": _suma(cobrables, "diferencia"),
        }

    # ------------------------------------------------------------------ apoyo a la API
    @staticmethod
    def asociaciones_de_soportes(informe: dict, cliente) -> dict[str, dict]:
        """soporte_uuid -> {pago, facturas, estado}: los soportes que respaldan pagos del cliente, mas
        los que traen su NIT aunque no se hayan cruzado con un movimiento."""
        from apps.bancos.models import SoportePagoCorreo

        mapa = {}
        for p in informe["pagos"]:
            if p["soporte"]:
                mapa[p["soporte"]["uuid"]] = {
                    "fecha_pago_extracto": p["fecha"],
                    "valor_extracto": p["valor"],
                    "estado": p["estado"],
                    "facturas": p["facturas"],
                }
        nit = _solo_digitos(cliente.numero_documento)
        if nit:
            for uuid in SoportePagoCorreo.objects.filter(
                documento_tercero__startswith=nit
            ).values_list("uuid", flat=True):
                mapa.setdefault(
                    str(uuid),
                    {
                        "fecha_pago_extracto": None,
                        "valor_extracto": None,
                        "estado": SIN_ASOCIAR,
                        "facturas": [],
                    },
                )
        return mapa

    @staticmethod
    def a_json(valor):
        """Decimal -> texto con 2 decimales, fechas -> ISO (para la API)."""
        from datetime import datetime

        if isinstance(valor, Decimal):
            return str(_q(valor))
        if isinstance(valor, datetime | date):
            return valor.isoformat()
        if isinstance(valor, dict):
            return {k: AuditoriaCobrosService.a_json(v) for k, v in valor.items()}
        if isinstance(valor, list | tuple):
            return [AuditoriaCobrosService.a_json(v) for v in valor]
        return valor
