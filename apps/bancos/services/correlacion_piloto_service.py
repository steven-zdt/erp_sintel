"""
Plan del Agente de Correlacion, Fase 7: piloto controlado (back-test a ciegas).

Para cada mes pedido se reconstruye, DENTRO DE UNA TRANSACCION QUE SIEMPRE SE DESHACE, el estado que habia al
empezar el mes:
- se quitan las aplicaciones bancarias de los movimientos desde el inicio del mes (y su conciliacion);
- se quitan los pagos de Cartera fechados desde el inicio del mes (la Cartera vuelve a tener ese saldo);
- las facturas emitidas despues del mes quedan sin saldo (todavia no existian);
- los soportes del correo se desvinculan de esos movimientos y los recibidos despues del mes (+ margen) no
  cuentan (todavia no habian llegado).
Sobre ese estado corre el motor extracto-primero (`CorrelacionExtractoPrimeroService.simular`) y su propuesta
de cada abono se compara con lo que la persona aplico de verdad (las aplicaciones a FACTURA_VENTA que se
habian leido ANTES de cegar). Nada de esto queda escrito en la BD.

Resultado por movimiento:
- ACIERTO: el motor propone exactamente las facturas y los valores que se aplicaron.
- ERROR: el motor propone algo distinto de lo aplicado (falso positivo: es lo peligroso).
- OMISION: se aplico, pero el motor no propone nada (falso negativo: queda para revision manual).
- POR_ETIQUETAR: el motor propone y nadie aplico ese abono; lo decide el responsable financiero.
- SIN_PROPUESTA: ni el motor propone ni nadie aplico.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum

from apps.bancos.models import MovimientoBancarioAplicacion, SoportePagoCorreo, TransaccionBancaria

from .correlacion_pagos_service import (
    CLARO_POR_EXTRACTO,
    RESUELTO_CON_SOPORTE,
    CorrelacionExtractoPrimeroService,
    ReglasCorrelacion,
)

CERO = Decimal("0.00")
ACIERTO = "ACIERTO"
ERROR = "ERROR"
OMISION = "OMISION"
POR_ETIQUETAR = "POR_ETIQUETAR"
SIN_PROPUESTA = "SIN_PROPUESTA"
RESULTADOS = (ACIERTO, ERROR, OMISION, POR_ETIQUETAR, SIN_PROPUESTA)
# Un soporte del correo suele llegar unos dias despues del pago: se admite ese margen tras el fin del mes.
MARGEN_SOPORTES_DIAS = 7


class _Deshacer(Exception):
    pass


def _fin_de_mes(anio: int, mes: int) -> date:
    siguiente = date(anio + (mes == 12), mes % 12 + 1, 1)
    return siguiente - timedelta(days=1)


def _q(valor) -> Decimal:
    return Decimal(str(valor)).quantize(CERO)


class CorrelacionPilotoService:
    @staticmethod
    def verdad(desde: date, hasta: date) -> dict[int, dict]:
        """tx_id -> {"facturas": {factura_uuid: monto}, "otros": n} de los abonos aplicados del rango."""
        datos: dict[int, dict] = defaultdict(lambda: {"facturas": {}, "otros": 0})
        for a in MovimientoBancarioAplicacion.objects.filter(
            transaccion__fecha__gte=desde, transaccion__fecha__lte=hasta, transaccion__valor__gt=0
        ).only("transaccion_id", "tipo_referencia", "referencia_uuid", "monto_aplicado"):
            fila = datos[a.transaccion_id]
            if a.tipo_referencia == "FACTURA_VENTA" and a.referencia_uuid:
                clave = str(a.referencia_uuid)
                fila["facturas"][clave] = fila["facturas"].get(clave, CERO) + _q(a.monto_aplicado)
            else:
                fila["otros"] += 1
        return dict(datos)

    @staticmethod
    def _cegar(desde: date, hasta: date) -> None:
        """Deja la BD como estaba al empezar el mes. Solo se llama dentro de una transaccion que se deshace."""
        from apps.clientes.models import Cartera, PagoCliente

        posteriores = TransaccionBancaria.objects.filter(fecha__gte=desde)
        aplicaciones = MovimientoBancarioAplicacion.objects.filter(transaccion__in=posteriores)
        # Lo cobrado por el banco desde el inicio del mes, por factura. Un cobro HISTORICO registrado en Cartera
        # con fecha aproximada (la de emision) puede quedar ANTES del mes aunque el banco lo recibio despues: la
        # fecha que vale es la del movimiento (Bancos es el dueno de la fecha de pago).
        por_factura = dict(
            aplicaciones.filter(tipo_referencia="FACTURA_VENTA", referencia_uuid__isnull=False)
            .values("referencia_uuid")
            .annotate(t=Sum("monto_aplicado"))
            .values_list("referencia_uuid", "t")
        )
        aplicaciones.delete()
        posteriores.update(
            conciliado=False, factura_uuid=None, cliente_uuid=None, proveedor_uuid=None
        )
        SoportePagoCorreo.objects.filter(transaccion__in=posteriores).update(
            transaccion=None, estado=SoportePagoCorreo.Estado.PENDIENTE
        )
        limite = hasta + timedelta(days=MARGEN_SOPORTES_DIAS)
        SoportePagoCorreo.objects.filter(recibido_en__date__gt=limite).update(
            estado=SoportePagoCorreo.Estado.IGNORADO
        )
        pagos = PagoCliente.objects.filter(fecha__gte=desde)
        por_cartera = dict(
            pagos.filter(estado="CONFIRMADO")
            .values("cartera_id")
            .annotate(t=Sum("monto"))
            .values_list("cartera_id", "t")
        )
        pagos.delete()
        for c in Cartera.objects.filter(
            Q(id__in=list(por_cartera)) | Q(factura_uuid__in=list(por_factura))
        ):
            posterior = max(por_cartera.get(c.id) or CERO, por_factura.get(c.factura_uuid) or CERO)
            c.valor_pagado = (c.valor_pagado or CERO) - posterior
            c.save()
        Cartera.objects.filter(fecha_emision__gt=hasta).update(saldo=CERO, estado_pago="PAGADA")

    @staticmethod
    def _propuesta(fila: dict) -> dict[str, Decimal]:
        if fila["estado"] == CLARO_POR_EXTRACTO:
            lectura = fila["lectura_extracto"]
        elif fila["estado"] == RESUELTO_CON_SOPORTE:
            lectura = fila["lectura_con_soporte"]
        else:
            return {}
        propuesta: dict[str, Decimal] = {}
        for a in lectura["asignaciones"]:
            propuesta[a["factura_uuid"]] = propuesta.get(a["factura_uuid"], CERO) + _q(a["monto"])
        return propuesta

    @staticmethod
    def clasificar(propuesta: dict, verdad: dict | None) -> str:
        aplicado = bool(verdad and (verdad["facturas"] or verdad["otros"]))
        if propuesta and aplicado:
            return ACIERTO if not verdad["otros"] and propuesta == verdad["facturas"] else ERROR
        if propuesta:
            return POR_ETIQUETAR
        return OMISION if aplicado else SIN_PROPUESTA

    @classmethod
    def ejecutar_mes(cls, anio: int, mes: int, reglas: ReglasCorrelacion | None = None) -> dict:
        from apps.facturas.models import Factura

        desde, hasta = date(anio, mes, 1), _fin_de_mes(anio, mes)
        reglas = reglas or ReglasCorrelacion(max_filas_por_lista=100_000)
        verdad = cls.verdad(desde, hasta)
        sim = None
        try:
            with transaction.atomic():
                cls._cegar(desde, hasta)
                sim = CorrelacionExtractoPrimeroService.simular(desde, hasta, reglas=reglas)
                raise _Deshacer
        except _Deshacer:
            pass
        numeros = dict(
            Factura.objects.filter(
                uuid__in={u for v in verdad.values() for u in v["facturas"]}
                | {
                    a["factura_uuid"]
                    for f in sim["movimientos"]
                    for lect in (f["lectura_extracto"], f.get("lectura_con_soporte") or {})
                    for a in lect.get("asignaciones", [])
                }
            ).values_list("uuid", "numero")
        )
        numeros = {str(k): v for k, v in numeros.items()}
        ids = dict(
            TransaccionBancaria.objects.filter(
                uuid__in=[f["movimiento"]["uuid"] for f in sim["movimientos"]]
                + [m["uuid"] for m in sim["no_es_cobro"]]
            ).values_list("uuid", "id")
        )
        ids = {str(k): v for k, v in ids.items()}

        def _texto(facturas: dict) -> str:
            return ", ".join(
                f"{numeros.get(u, u[:8])} {v:,.0f}".replace(",", ".")
                for u, v in sorted(facturas.items(), key=lambda p: numeros.get(p[0], p[0]))
            )

        filas = []
        for f in sim["movimientos"]:
            tx_id = ids[f["movimiento"]["uuid"]]
            v = verdad.get(tx_id)
            propuesta = cls._propuesta(f)
            lectura = f.get("lectura_con_soporte") or f["lectura_extracto"]
            filas.append(
                {
                    "movimiento": f["movimiento"],
                    "estado_motor": f["estado"],
                    "cliente_motor": (lectura.get("cliente") or {}).get("nombre"),
                    "propuesta": _texto(propuesta),
                    "aplicado": _texto(v["facturas"]) if v else "",
                    "resultado": cls.clasificar(propuesta, v),
                    "con_soporte": bool(f.get("soporte")),
                    "observacion": f.get("observacion") or "; ".join(lectura.get("razones", [])),
                    "razones": "; ".join(lectura.get("razones", [])),
                }
            )
        for m in sim["no_es_cobro"]:
            v = verdad.get(ids[m["uuid"]])
            filas.append(
                {
                    "movimiento": m,
                    "estado_motor": "NO_ES_COBRO",
                    "cliente_motor": None,
                    "propuesta": "",
                    "aplicado": _texto(v["facturas"]) if v else "",
                    "resultado": cls.clasificar({}, v),
                    "con_soporte": False,
                    "observacion": "Abono que no es cobro (intereses, reversos)",
                    "razones": "",
                }
            )
        filas.sort(key=lambda x: (x["movimiento"]["fecha"], x["movimiento"]["uuid"]))
        return {"anio": anio, "mes": mes, "desde": desde, "hasta": hasta, "filas": filas}

    @staticmethod
    def metricas(filas: list[dict]) -> dict:
        n = defaultdict(int)
        for f in filas:
            n[f["resultado"]] += 1
        propuestas_juzgables = n[ACIERTO] + n[ERROR]
        aplicados = n[ACIERTO] + n[ERROR] + n[OMISION]
        return {
            **{r: n[r] for r in RESULTADOS},
            "abonos": len(filas),
            # De lo que el motor propuso y una persona si aplico: cuanto coincide.
            "precision": round(n[ACIERTO] / propuestas_juzgables, 4)
            if propuestas_juzgables
            else None,
            # De lo que una persona aplico: cuanto habria propuesto bien el motor.
            "cobertura": round(n[ACIERTO] / aplicados, 4) if aplicados else None,
        }

    @classmethod
    def ejecutar(
        cls, meses: list[tuple[int, int]], reglas: ReglasCorrelacion | None = None
    ) -> dict:
        reglas = reglas or ReglasCorrelacion(max_filas_por_lista=100_000)
        resultados = [cls.ejecutar_mes(a, m, reglas) for a, m in meses]
        todas = [f for r in resultados for f in r["filas"]]
        return {
            "modo": "piloto_back_test",
            "reglas_version": reglas.version,
            "combinacion_unica": reglas.proponer_combinacion_unica_sin_soporte,
            "meses": [
                {"anio": r["anio"], "mes": r["mes"], **cls.metricas(r["filas"])} for r in resultados
            ],
            "total": cls.metricas(todas),
            "filas": [
                {"periodo": f"{r['anio']}-{r['mes']:02d}", **f}
                for r in resultados
                for f in r["filas"]
            ],
        }
