"""
Estado de cuenta ante la DIAN copiado de MUISCA «Consulta Obligacion Financiera» (2026-11-21).

El ERP no se conecta al portal: alguien (o Claude con la extension de Chrome) lee la consulta y la carga con
`ObligacionesDianService.sincronizar`. Lo que se guarda es lo que dice el portal en esa fecha, nunca un calculo del ERP.
Los avisos son informativos con la norma de referencia; las decisiones (pagar, compensar, pedir prescripcion o
devolucion) son del contador.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.empresa.models import Empresa, ObligacionDian, SincronizacionObligacionesDian

E = ObligacionDian.EstadoSaldo
CERO = Decimal("0")


def _valor(texto: Any) -> Decimal:
    """'6.420.000' (formato de MUISCA, punto de miles y sin decimales) o '6420000' -> Decimal.

    Cualquier otro formato (coma, decimales) se rechaza: no se adivina.
    """
    limpio = str(texto).strip().replace("$", "").replace(" ", "")
    if not re.fullmatch(r"\d{1,3}(\.\d{3})*|\d+", limpio):
        raise ValidationError({"valor": f"Valor con formato desconocido: {texto}"})
    return Decimal(limpio.replace(".", ""))


class ObligacionesDianService:
    @staticmethod
    @transaction.atomic
    def sincronizar(
        filas: list[dict[str, Any]],
        *,
        consultado_en: datetime,
        fuente: str,
        nota: str = "",
        perfil=None,
    ) -> SincronizacionObligacionesDian:
        """Carga una lectura completa de la consulta: crea o actualiza cada obligacion por su numero y marca como
        no vigentes las que ya no aparecen. Todo o nada: una fila dudosa rechaza la carga entera."""
        empresa = Empresa.get_solo()
        if empresa is None:
            raise ValidationError({"empresa": "Configura primero los datos de la empresa."})
        if not filas:
            raise ValidationError({"filas": "La consulta no trae obligaciones."})
        estados = set(E.values)
        vistos: set[str] = set()
        limpias = []
        for i, f in enumerate(filas, start=1):
            ob = str(f.get("obligacion") or "").strip()
            if not (ob.isdigit() and 10 <= len(ob) <= 30):
                raise ValidationError(
                    {"filas": f"Fila {i}: numero de obligacion invalido ({ob or 'vacio'})."}
                )
            if ob in vistos:
                raise ValidationError({"filas": f"Fila {i}: la obligacion {ob} esta repetida."})
            vistos.add(ob)
            if f.get("estado_saldo") not in estados:
                raise ValidationError(
                    {"filas": f"Fila {i}: estado desconocido ({f.get('estado_saldo')})."}
                )
            try:
                anio, periodo = int(f["anio"]), int(f["periodo"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValidationError({"filas": f"Fila {i}: año o periodo invalido."}) from exc
            impuesto = str(f.get("impuesto") or "").strip()
            if not impuesto:
                raise ValidationError({"filas": f"Fila {i}: falta el impuesto."})
            valor = _valor(f.get("valor", "0"))
            if valor < CERO:
                raise ValidationError({"filas": f"Fila {i}: valor negativo."})
            limpias.append(
                {
                    "obligacion": ob,
                    "impuesto": impuesto[:150],
                    "anio": anio,
                    "periodo": periodo,
                    "estado_saldo": f["estado_saldo"],
                    "valor": valor,
                }
            )
        for d in limpias:
            ObligacionDian.objects.update_or_create(
                obligacion=d["obligacion"],
                defaults={
                    **{k: v for k, v in d.items() if k != "obligacion"},
                    "empresa": empresa,
                    "vigente": True,
                    "consultado_en": consultado_en,
                    "fuente": fuente[:250],
                },
            )
        ObligacionDian.objects.exclude(obligacion__in=vistos).update(vigente=False)
        return SincronizacionObligacionesDian.objects.create(
            consultado_en=consultado_en,
            fuente=fuente[:250],
            nota=nota,
            resumen=ObligacionesDianService._totales(ObligacionDian.objects.filter(vigente=True)),
            registrado_por=perfil,
        )

    @staticmethod
    def _totales(qs) -> dict[str, Any]:
        tot: dict[str, dict[str, Any]] = {e: {"cantidad": 0, "valor": CERO} for e in E.values}
        for o in qs:
            tot[o.estado_saldo]["cantidad"] += 1
            tot[o.estado_saldo]["valor"] += o.valor
        return {e: {"cantidad": t["cantidad"], "valor": str(t["valor"])} for e, t in tot.items()}

    @staticmethod
    def estado_de_cuenta() -> dict[str, Any]:
        """Lo vigente agrupado por estado, con la ultima consulta y los avisos para el contador."""
        ultima = SincronizacionObligacionesDian.objects.order_by("-consultado_en").first()
        vigentes = list(ObligacionDian.objects.filter(vigente=True).order_by("-anio", "-periodo"))
        por_estado: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for o in vigentes:
            por_estado[o.estado_saldo].append(
                {
                    "uuid": str(o.uuid),
                    "obligacion": o.obligacion,
                    "impuesto": o.impuesto,
                    "anio": o.anio,
                    "periodo": o.periodo,
                    "valor": str(o.valor),
                }
            )
        return {
            "consultado_en": ultima.consultado_en.isoformat() if ultima else None,
            "fuente": ultima.fuente if ultima else None,
            "nota": ultima.nota if ultima else "",
            "totales": ObligacionesDianService._totales(vigentes),
            "estados": {e: por_estado.get(e, []) for e in E.values},
            "avisos": ObligacionesDianService._avisos(vigentes),
        }

    @staticmethod
    def _avisos(vigentes: list[ObligacionDian]) -> list[dict[str, str]]:
        avisos = []
        deudas = [o for o in vigentes if o.estado_saldo == E.DEUDA_VENCIDA]
        favor = [
            o
            for o in vigentes
            if o.estado_saldo in (E.SALDO_A_FAVOR, E.CON_EXCEDENTE) and o.valor > 0
        ]
        for o in deudas:
            avisos.append(
                {
                    "tipo": "deuda",
                    "titulo": f"Deuda vencida: {o.impuesto} {o.anio}-{o.periodo} por $ {o.valor:,.0f}".replace(
                        ",", "."
                    ),
                    "detalle": (
                        "El valor no incluye intereses ni sanciones. Antes de pagar, el contador verifica si la accion de "
                        "cobro de la DIAN prescribio (art. 817 E.T.: 5 años desde el vencimiento para declarar o desde "
                        "la presentacion si fue tardia, salvo interrupcion por mandamiento de pago, art. 818); si "
                        "prescribio, se pide que la declare y la retire. Si no, puede cruzarse con saldos a favor "
                        "mediante solicitud de compensacion (art. 815 E.T.)."
                    ),
                }
            )
        if favor:
            total = sum((o.valor for o in favor), CERO)
            avisos.append(
                {
                    "tipo": "saldo_a_favor",
                    "titulo": f"Saldos a favor y excedentes: $ {total:,.0f}".replace(",", "."),
                    "detalle": (
                        "Se pueden imputar en la declaracion siguiente del mismo impuesto, o pedir su devolucion o "
                        "compensacion contra deudas a mas tardar 2 años despues del vencimiento para declarar el "
                        "periodo que los genero (art. 854 E.T.). En IVA la devolucion o compensacion solo procede "
                        "para los responsables que la ley autoriza (art. 815 par. y 850 par. 1, p. ej. saldos por "
                        "retenciones de IVA practicadas). Los de años antiguos pueden tener el plazo vencido: lo "
                        "confirma el contador."
                    ),
                }
            )
        if deudas and favor:
            avisos.append(
                {
                    "tipo": "cruce",
                    "titulo": "Posible cruce de saldos a favor contra la deuda vencida",
                    "detalle": (
                        "La compensacion no se aplica sola en un recibo: se solicita a la DIAN (Servicio Informatico "
                        "de Devoluciones y Compensaciones), indicando la deuda que se cubre. Si no se indica, la DIAN "
                        "imputa a la deuda mas antigua; y antes de devolver un saldo, compensa de oficio las deudas "
                        "vencidas (art. 861 E.T.)."
                    ),
                }
            )
        return avisos
