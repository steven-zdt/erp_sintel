"""
Emparejamiento de movimientos del extracto con los pagos de clientes.

Para cada abono (movimiento con valor positivo) todavia sin aplicar identifica QUIEN pago y QUE pago, cruzando:
nombre / razon social, NIT o documento, cuentas bancarias registradas del cliente, banco, fecha, monto, numero
de factura citado y los soportes de pago que llegaron al correo (SoportePagoCorreo).

`proponer` es de solo lectura. `aplicar` reutiliza `asignar_pago_multiple` (la unica puerta que valida saldo y
sincroniza Cartera) y solo toca lo que alcanza la confianza pedida; lo dudoso queda para revision humana.

Confianza:
- EXACTA:     cliente identificado y las facturas suman exactamente el abono.
- PROBABLE:   cliente identificado y el abono es un poco menor que el saldo (retencion o descuento, hasta 7 %).
- REVISAR:    cliente identificado pero no se pudo determinar la factura.
- SIN_CLIENTE: no hay senal suficiente.
"""

from __future__ import annotations

import logging
import re
from decimal import Decimal
from itertools import combinations

from django.db import transaction
from django.db.models import Exists, OuterRef

from apps.bancos.models import (
    MovimientoBancarioAplicacion,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.matching_service import BankTransactionMatchingService, _normalizar

logger = logging.getLogger(__name__)

EXACTA = "EXACTA"
PROBABLE = "PROBABLE"
REVISAR = "REVISAR"
SIN_CLIENTE = "SIN_CLIENTE"
ORDEN_CONFIANZA = {EXACTA: 3, PROBABLE: 2, REVISAR: 1, SIN_CLIENTE: 0}

_CENTAVO = Decimal("0.01")
_RETENCION_MAX = Decimal("0.07")
_VENTANA_DIAS_SOPORTE = 4
_MAX_FACTURAS_COMBINADAS = 4
_PALABRAS_VACIAS = {
    "sas",
    "ltda",
    "s.a.s",
    "sa",
    "de",
    "la",
    "el",
    "los",
    "las",
    "y",
    "e",
    "s",
    "a",
    "cia",
}
_NUMERO_FACTURA = re.compile(r"\b(FST|FV|FE|FC|SETT)\s?-?\s?(\d{1,7})\b", re.IGNORECASE)


def _solo_digitos(texto: str) -> str:
    return re.sub(r"\D", "", texto or "")


def _tokens(nombre: str) -> set[str]:
    return {
        t
        for t in re.findall(r"[a-z0-9]+", _normalizar(nombre))
        if t not in _PALABRAS_VACIAS and len(t) > 2
    }


def _palabras_cubiertas(propios: set[str], descripcion: set[str]) -> int:
    """Cuantas palabras del nombre del cliente aparecen en la descripcion del banco. El banco trunca los
    nombres (FOCUS ELECTRONI), asi que una palabra de 5+ letras que sea el inicio de la del cliente cuenta."""
    n = 0
    for p in propios:
        if p in descripcion or any(len(d) >= 5 and p.startswith(d) for d in descripcion):
            n += 1
    return n


_PREFIJO_DESCRIPCION = re.compile(
    r"^(pago\s+interbanc|pago\s+de\s+prov|pago\s+prov|transferencia|transf|consignacion|abono)\s+"
)


def _nombre_plano(texto: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _normalizar(texto)).strip()


def _resto_de_descripcion(descripcion: str) -> str:
    """Lo que el banco escribio del nombre del pagador, sin la clase de operacion (PAGO INTERBANC ...)."""
    return _PREFIJO_DESCRIPCION.sub("", _nombre_plano(descripcion))


def _clave_factura(numero: str) -> str:
    return re.sub(r"[\s\-]", "", (numero or "").upper())


def _clientes_activos():
    from apps.clientes.models import Cliente

    return list(
        Cliente.objects.filter(activo=True).only(
            "id", "uuid", "numero_documento", "razon_social", "nombre_comercial"
        )
    )


def _cliente_por_documento(clientes, documento: str):
    """Cliente cuyo documento coincide con el NIT leido (con o sin digito de verificacion)."""
    d = _solo_digitos(documento).lstrip("0")
    if len(d) < 6:
        return None
    for c in clientes:
        cd = _solo_digitos(c.numero_documento).lstrip("0")
        if cd and (cd == d or cd[:-1] == d or d[:-1] == cd):
            return c
    return None


def _cliente_por_nombre(clientes, nombre: str):
    """Cliente cuyo nombre comparte la mayoria de las palabras significativas (y es unico)."""
    buscados = _tokens(nombre)
    if len(buscados) < 1:
        return None
    mejores = []
    for c in clientes:
        propios = _tokens(c.razon_social) | _tokens(c.nombre_comercial or "")
        if not propios:
            continue
        comunes = buscados & propios
        cobertura = len(comunes) / min(len(buscados), len(_tokens(c.razon_social)) or len(propios))
        if comunes and cobertura >= 0.6:
            mejores.append((cobertura, len(comunes), c))
    if not mejores:
        return None
    mejores.sort(key=lambda t: (t[0], t[1]), reverse=True)
    if len(mejores) > 1 and mejores[0][:2] == mejores[1][:2]:
        return None  # ambiguo
    return mejores[0][2]


class EmparejamientoClientesService:
    # ------------------------------------------------------------------ lectura
    @staticmethod
    def movimientos_pendientes(desde=None, hasta=None, extracto_uuid=None):
        """Abonos sin ninguna aplicacion: lo que falta emparejar con un cliente."""
        aplicado = MovimientoBancarioAplicacion.objects.filter(transaccion=OuterRef("pk"))
        qs = (
            TransaccionBancaria.objects.filter(valor__gt=0, conciliado=False)
            .annotate(_aplicado=Exists(aplicado))
            .filter(_aplicado=False)
            .select_related("extracto", "extracto__cuenta")
            .order_by("fecha", "id")
        )
        if desde:
            qs = qs.filter(fecha__gte=desde)
        if hasta:
            qs = qs.filter(fecha__lte=hasta)
        if extracto_uuid:
            qs = qs.filter(extracto__uuid=extracto_uuid)
        return qs

    @staticmethod
    def _soporte_para(tx) -> SoportePagoCorreo | None:
        """Soporte del correo con el mismo monto y una fecha cercana (el mas cercano)."""
        from datetime import timedelta

        ventana = timedelta(days=_VENTANA_DIAS_SOPORTE)
        candidatos = SoportePagoCorreo.objects.exclude(
            estado=SoportePagoCorreo.Estado.IGNORADO
        ).filter(
            monto__gte=tx.valor - _CENTAVO,
            monto__lte=tx.valor + _CENTAVO,
            fecha_pago__gte=tx.fecha - ventana,
            fecha_pago__lte=tx.fecha + ventana,
        )
        candidatos = [c for c in candidatos if c.sentido != "SALIDA"]
        if not candidatos:
            return None
        return min(candidatos, key=lambda s: abs((s.fecha_pago - tx.fecha).days))

    @staticmethod
    def _carteras_pendientes(cliente):
        from apps.clientes.models import Cartera

        return list(
            Cartera.objects.filter(
                cliente=cliente, estado_pago__in=["SIN_PAGO", "PARCIAL"], saldo__gt=0
            )
            .only(
                "id",
                "uuid",
                "numero_factura",
                "factura_uuid",
                "saldo",
                "fecha_emision",
                "valor_total",
            )
            .order_by("fecha_emision", "numero_factura")
        )

    @staticmethod
    def _numeros_citados(*textos: str) -> set[str]:
        citados = set()
        for t in textos:
            for pref, num in _NUMERO_FACTURA.findall(t or ""):
                citados.add(f"{pref.upper()}{int(num)}")
        return citados

    @classmethod
    def _resolver_facturas(cls, tx, cliente, citadas: set[str]):
        """(asignaciones, confianza, razones) para el abono de un cliente ya identificado."""
        monto = tx.valor
        carteras = cls._carteras_pendientes(cliente)
        if not carteras:
            return [], REVISAR, ["el cliente no tiene facturas con saldo pendiente"]
        por_clave = {_clave_factura(c.numero_factura): c for c in carteras}

        def _asign(cs, valores=None):
            return [
                {"factura_uuid": str(c.factura_uuid), "monto": str(v), "numero": c.numero_factura}
                for c, v in zip(cs, valores or [c.saldo for c in cs], strict=True)
            ]

        # 1. facturas citadas en el soporte o la descripcion
        citadas_c = [
            por_clave[k] for k in (_clave_factura(n) for n in sorted(citadas)) if k in por_clave
        ]
        if citadas_c:
            total = sum((c.saldo for c in citadas_c), Decimal("0"))
            if abs(total - monto) <= _CENTAVO:
                return _asign(citadas_c), EXACTA, ["las facturas citadas suman el abono"]
            if total > monto and (total - monto) / total <= _RETENCION_MAX:
                return (
                    _asign(citadas_c[:1], [monto])
                    if len(citadas_c) == 1
                    else _asign(citadas_c, cls._repartir(citadas_c, monto)),
                    PROBABLE,
                    [
                        f"abono menor al saldo de la factura citada ({(total - monto) / total:.1%}: retencion o descuento)"
                    ],
                )
            if total < monto:
                return [], REVISAR, ["el abono supera el saldo de las facturas citadas"]
        # 2. una factura con el saldo exacto
        exactas = [c for c in carteras if abs(c.saldo - monto) <= _CENTAVO]
        if len(exactas) == 1:
            return _asign(exactas), EXACTA, ["una factura pendiente tiene exactamente ese saldo"]
        # 3. combinacion de facturas que suma el abono
        for n in range(2, min(_MAX_FACTURAS_COMBINADAS, len(carteras)) + 1):
            comb = [
                cs
                for cs in combinations(carteras, n)
                if abs(sum(c.saldo for c in cs) - monto) <= _CENTAVO
            ]
            if len(comb) == 1:
                return (
                    _asign(list(comb[0])),
                    EXACTA,
                    [f"{n} facturas pendientes suman exactamente el abono"],
                )
            if len(comb) > 1:
                return [], REVISAR, ["varias combinaciones de facturas suman el abono"]
        # 4. unica factura con saldo ligeramente mayor (retencion/descuento)
        cercanas = [
            c for c in carteras if c.saldo > monto and (c.saldo - monto) / c.saldo <= _RETENCION_MAX
        ]
        if len(cercanas) == 1:
            c = cercanas[0]
            return (
                _asign([c], [monto]),
                PROBABLE,
                [
                    f"abono {((c.saldo - monto) / c.saldo):.1%} menor al saldo de {c.numero_factura} (retencion o descuento)"
                ],
            )
        return [], REVISAR, ["no se pudo determinar la factura"]

    @staticmethod
    def _repartir(carteras, monto):
        restante = monto
        valores = []
        for c in carteras:
            v = min(c.saldo, restante)
            valores.append(v)
            restante -= v
        return valores

    @classmethod
    def _identificar_cliente(cls, tx, clientes, soporte):
        """(cliente, senales) con el mejor cliente para el abono, o (None, [])."""
        senales = []
        encontrados = {}  # id -> [cliente, puntos]

        def _sumar(c, puntos, razon):
            if c is None:
                return
            item = encontrados.setdefault(c.id, [c, 0.0])
            item[1] += puntos
            senales.append(razon)

        if soporte:
            _sumar(
                _cliente_por_documento(clientes, soporte.documento_tercero),
                0.9,
                "NIT del soporte de pago en el correo",
            )
            _sumar(
                _cliente_por_nombre(clientes, soporte.pagador),
                0.7,
                f"pagador '{soporte.pagador}' del soporte en el correo",
            )
        # Nombre completo o NIT del cliente dentro de la descripcion del movimiento (senal propia, mas estricta
        # que la palabra suelta del motor de sugerencias).
        descripcion_tokens = _tokens(tx.descripcion)
        descripcion_digitos = _solo_digitos(tx.descripcion)
        for c in clientes:
            documento = _solo_digitos(c.numero_documento).lstrip("0")
            if len(documento) >= 7 and documento in descripcion_digitos:
                _sumar(c, 0.9, f"NIT {c.numero_documento} en la descripcion del movimiento")
                continue
            # El banco trunca el nombre a ~20 letras: lo escrito es el INICIO del nombre del cliente.
            resto = _resto_de_descripcion(tx.descripcion)
            if len(resto) >= 8 and _nombre_plano(c.razon_social).startswith(resto):
                _sumar(c, 0.7, f"el banco escribio el inicio del nombre '{c.razon_social}'")
                continue
            propios = _tokens(c.razon_social)
            cubiertas = _palabras_cubiertas(propios, descripcion_tokens)
            if len(propios) >= 2 and cubiertas == len(propios):
                _sumar(c, 0.6, f"nombre '{c.razon_social}' en la descripcion del movimiento")
            elif len(propios) >= 3 and cubiertas / len(propios) >= 0.6:
                _sumar(
                    c, 0.5, f"nombre parecido a '{c.razon_social}' en la descripcion del movimiento"
                )
        for cand in BankTransactionMatchingService.sugerir(tx):
            if cand["tipo"] != "CLIENTE":
                continue
            for c in clientes:
                if str(c.uuid) == cand["uuid"]:
                    _sumar(c, float(cand["score"]), "; ".join(cand["reason"]))
                    break
        if not encontrados:
            return None, []
        ordenados = sorted(encontrados.values(), key=lambda t: t[1], reverse=True)
        mejor, puntos = ordenados[0]
        if puntos < 0.5 or (len(ordenados) > 1 and puntos - ordenados[1][1] < 0.15):
            return None, ["varios clientes posibles" if len(ordenados) > 1 else "senal debil"]
        return mejor, senales

    @classmethod
    def proponer(cls, movimientos) -> list[dict]:
        clientes = _clientes_activos()
        propuestas = []
        for tx in movimientos:
            soporte = cls._soporte_para(tx)
            cliente, senales = cls._identificar_cliente(tx, clientes, soporte)
            base = {
                "transaccion_uuid": str(tx.uuid),
                "fecha": tx.fecha,
                "valor": tx.valor,
                "descripcion": tx.descripcion,
                "cuenta_bancaria": tx.extracto.cuenta.nombre,
                "soporte_uuid": str(soporte.uuid) if soporte else None,
            }
            if cliente is None:
                propuestas.append(
                    {
                        **base,
                        "confianza": SIN_CLIENTE,
                        "cliente": None,
                        "asignaciones": [],
                        "razones": senales,
                    }
                )
                continue
            citadas = cls._numeros_citados(
                soporte.facturas_referidas if soporte else "",
                soporte.texto_resumen if soporte else "",
                tx.descripcion,
            )
            asignaciones, confianza, razones = cls._resolver_facturas(tx, cliente, citadas)
            propuestas.append(
                {
                    **base,
                    "confianza": confianza,
                    "cliente": {
                        "uuid": str(cliente.uuid),
                        "nombre": cliente.nombre_comercial or cliente.razon_social,
                        "documento": cliente.numero_documento,
                    },
                    "asignaciones": asignaciones,
                    "razones": senales + razones,
                }
            )
        return propuestas

    # ------------------------------------------------------------------ escritura
    @classmethod
    def aplicar(cls, propuestas: list[dict], confianza_minima: str = EXACTA) -> dict:
        """Aplica las propuestas con confianza >= la pedida (solo las que traen facturas). Una falla no
        detiene el resto: cada movimiento va en su propia transaccion."""
        from apps.bancos.services.crud_service import MovimientoBancarioAplicacionCRUDService

        minimo = ORDEN_CONFIANZA[confianza_minima]
        resultado = {"aplicadas": [], "omitidas": 0, "errores": []}
        for p in propuestas:
            if ORDEN_CONFIANZA[p["confianza"]] < minimo or not p["asignaciones"]:
                resultado["omitidas"] += 1
                continue
            try:
                with transaction.atomic():
                    tx = TransaccionBancaria.objects.get(uuid=p["transaccion_uuid"])
                    MovimientoBancarioAplicacionCRUDService.asignar_pago_multiple(
                        tx,
                        [
                            {
                                "factura_uuid": a["factura_uuid"],
                                "monto": a["monto"],
                                "origen_matching": "SUGERIDO",
                            }
                            for a in p["asignaciones"]
                        ],
                        {"tipo": "CLIENTE", "uuid": p["cliente"]["uuid"]},
                    )
                    if p.get("soporte_uuid"):
                        SoportePagoCorreo.objects.filter(uuid=p["soporte_uuid"]).update(
                            estado=SoportePagoCorreo.Estado.VINCULADO, transaccion=tx
                        )
                resultado["aplicadas"].append(p["transaccion_uuid"])
            except Exception as exc:
                logger.warning("[EMPAREJAR] %s no se pudo aplicar: %s", p["transaccion_uuid"], exc)
                resultado["errores"].append(
                    {"transaccion_uuid": p["transaccion_uuid"], "error": str(exc)[:200]}
                )
        return resultado
