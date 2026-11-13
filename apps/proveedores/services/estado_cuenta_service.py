"""
Estado de cuenta en PDF de un proveedor (Cuentas por Pagar, Entrega 1; paridad con Cartera).

Usa las MISMAS filas que muestra la pantalla (`CuentasPagarSelector.qs_list_unificado`), de modo
que cifras y saldos no se recalculan aqui. Informe interno de saldos: no es un documento fiscal.
"""

from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

from django.template.loader import render_to_string
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.core.ejercicios import pago_no_gestionado

from .selectors import CuentasPagarSelector

CERO = Decimal("0.00")
TRAMOS = (
    ("Por vencer", None, 0),
    ("1 a 30 días", 1, 30),
    ("31 a 60 días", 31, 60),
    ("61 a 90 días", 61, 90),
    ("Más de 90 días", 91, None),
)
ESTADOS = {"NO_PAGADA": "Sin pago", "PAGO_PARCIAL": "Pago parcial", "PAGADA": "Pagada"}


def _dec(valor) -> Decimal:
    return Decimal(str(valor or "0"))


def _cop(valor) -> str:
    return "$ " + f"{_dec(valor):,.0f}".replace(",", ".")


def _dia(valor) -> date | None:
    if isinstance(valor, datetime):
        return timezone.localtime(valor).date() if timezone.is_aware(valor) else valor.date()
    return valor if isinstance(valor, date) else None


def _fecha(valor) -> str:
    d = _dia(valor)
    return d.strftime("%d/%m/%Y") if d else ""


class EstadoCuentaProveedorService:
    @staticmethod
    def filas(proveedor, *, corte=None, incluir_pagadas: bool = False) -> list[dict]:
        hoy = timezone.localdate()
        filas = []
        for r in CuentasPagarSelector.qs_list_unificado(proveedor_uuid=proveedor.uuid):
            emision = _dia(r.fecha_emision)
            if corte and emision and emision > corte:
                continue
            saldo = _dec(r.saldo)
            if not incluir_pagadas and saldo <= 0:
                continue
            vence = _dia(r.payment_due_date)
            dias = max((hoy - vence).days, 0) if vence and saldo > 0 else 0
            filas.append(
                {
                    "numero": r.numero,
                    "emision": emision,
                    "vence": vence,
                    "dias": dias,
                    "total": _dec(r.total),
                    "pagado": _dec(r.valor_pagado),
                    "saldo": saldo,
                    "estado": ESTADOS.get(r.estado_pago, "Sin pago"),
                    "no_gestionado": bool(pago_no_gestionado(r.fecha_emision)),
                }
            )
        filas.sort(key=lambda f: (f["emision"] or date.min, str(f["numero"])))
        return filas

    @staticmethod
    def resumen(filas: list[dict]) -> dict:
        """Totales y antiguedad. Un periodo historico 'No gestionado' no suma (el XML no dice si se pago)."""
        gestionadas = [f for f in filas if not f["no_gestionado"]]
        tramos = {t[0]: CERO for t in TRAMOS}
        for f in gestionadas:
            if f["saldo"] <= 0:
                continue
            for etiqueta, minimo, maximo in TRAMOS:
                if (minimo is None or f["dias"] >= minimo) and (
                    maximo is None or f["dias"] <= maximo
                ):
                    tramos[etiqueta] += f["saldo"]
                    break
        return {
            "facturado": sum((f["total"] for f in gestionadas), CERO),
            "pagado": sum((f["pagado"] for f in gestionadas), CERO),
            "saldo": sum((f["saldo"] for f in gestionadas), CERO),
            "vencido": sum((v for k, v in tramos.items() if k != "Por vencer"), CERO),
            "tramos": tramos,
            "no_gestionadas": len(filas) - len(gestionadas),
        }

    @staticmethod
    def pdf(*, proveedor, corte=None, incluir_pagadas: bool = False) -> bytes:
        from xhtml2pdf import pisa

        from apps.empresa.models import Empresa

        filas = EstadoCuentaProveedorService.filas(
            proveedor, corte=corte, incluir_pagadas=incluir_pagadas
        )
        r = EstadoCuentaProveedorService.resumen(filas)
        contexto = {
            "empresa": Empresa.objects.first(),
            "proveedor": proveedor,
            "generado": timezone.localtime().strftime("%d/%m/%Y %H:%M"),
            "corte": _fecha(corte),
            "incluir_pagadas": incluir_pagadas,
            "r": {
                "facturado": _cop(r["facturado"]),
                "retenido": _cop(0),
                "pagado": _cop(r["pagado"]),
                "saldo": _cop(r["saldo"]),
                "vencido": _cop(r["vencido"]),
                "no_gestionadas": r["no_gestionadas"],
            },
            "tramos": [{"etiqueta": k, "valor": _cop(v)} for k, v in r["tramos"].items()],
            "filas": [
                {
                    "numero": f["numero"],
                    "emision": _fecha(f["emision"]),
                    "vence": _fecha(f["vence"]) or "—",
                    "dias": f["dias"],
                    "total": _cop(f["total"]),
                    "retenido": "—",
                    "pagado": _cop(f["pagado"]),
                    "saldo": "—" if f["no_gestionado"] else _cop(f["saldo"]),
                    "estado": "No gestionado" if f["no_gestionado"] else f["estado"],
                    "ultimo_pago": "—",
                }
                for f in filas
            ],
        }
        html = render_to_string("proveedores/pdf/estado_cuenta.html", contexto)
        salida = BytesIO()
        estado = pisa.pisaDocument(BytesIO(html.encode("UTF-8")), salida, encoding="UTF-8")
        if estado.err:
            raise ValidationError({"detail": ["No se pudo generar el estado de cuenta."]})
        return salida.getvalue()
